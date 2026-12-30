"""Whatever hangs, the customer gets an answer in time, and work already done is not lost."""

import asyncio
import time

import pytest

from app.guardrails.messages import text_for
from tests.fakes import FakeClaude, cite, message, plan, step, text, tool_use

PAGE = "https://www.getnet.net/br/crediario"
CUT = text_for("partly_unconfirmed", "en")
LIMITS = {
    "router_timeout_s": 0.5,
    "step_timeout_s": 1,
    "closing_timeout_s": 0.9,
    "request_timeout_s": 2.5,
}


async def hang(_=None):
    await asyncio.sleep(30)


async def after(seconds: float, reply):
    await asyncio.sleep(seconds)
    return reply


async def timed(chat, claude, **limits):
    started = time.perf_counter()
    response = await chat(claude, "minha maquininha não vende", **LIMITS | limits)
    return response, time.perf_counter() - started


@pytest.mark.parametrize("escalation", [hang, None], ids=["model hangs too", "model works"])
async def test_steps_that_hang_in_sequence_still_end_in_a_ticket(chat, sql, escalation):
    """Each step respects its own limit, but together they would use up the whole request."""
    summary = {"category": "terminal", "priority": "high", "summary": "Não vende."}
    claude = FakeClaude(
        router=[plan(step("customer_support"), step("knowledge", after=True))],
        customer_support=hang,
        knowledge=hang,
        escalation=escalation or [tool_use("create_handoff", **summary)],
    )
    response, seconds = await timed(chat, claude)
    assert (response.status_code, response.json()["status"]) == (200, "degraded")
    protocol = response.json()["handoff"]["protocol"]
    assert protocol in response.json()["response"]
    assert sql("SELECT protocol FROM handoffs") == [(protocol,)]
    assert seconds < LIMITS["request_timeout_s"]


async def test_router_that_hangs_fails_early_with_the_official_channels(chat, sql):
    response, seconds = await timed(chat, FakeClaude(router=hang))
    assert response.status_code == 503
    assert "0800-648-8000" in response.json()["detail"]["message"]
    assert seconds < 1.5
    assert sql("SELECT count(*) FROM handoffs") == [(0,)]


async def test_late_answer_is_sent_even_if_its_correction_hangs(chat):
    """The draft is ready after most of the step's time, and the correction never comes back."""
    draft = message(text("Up to 48 installments. The fee is 7,77%.", [cite(PAGE)]))
    replies = [lambda: after(0.6, draft), hang]
    claude = FakeClaude(
        router=[plan(step("knowledge", query="parcelas crediário"))],
        knowledge=lambda _: replies.pop(0)(),
    )
    response, _ = await timed(chat, claude)
    body = response.json()
    assert (body["response"], body["status"]) == (f"Up to 48 installments.\n\n{CUT}", "ok")


async def test_drafts_are_sent_when_no_time_is_left_to_merge_them(chat):
    claude = FakeClaude(
        router=[plan(step("knowledge", query="crediário"), step("customer_support"))],
        knowledge=lambda _: after(0.5, message(text("Up to 48 installments.", [cite(PAGE)]))),
        customer_support=[message(text("Machine is online."))],
        personality=hang,
    )
    response, seconds = await timed(chat, claude)
    assert response.json()["response"] == "Up to 48 installments.\n\nMachine is online."
    assert seconds < LIMITS["request_timeout_s"]
