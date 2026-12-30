"""Facts about Getnet come from its site, with a source. The prompt asks; this code makes sure."""

from datetime import datetime

import anthropic
import httpx
import pytest

from app.agents.base import ONLY_YOUR_PART
from app.guardrails.messages import text_for
from app.rag.retriever import Passage, Retriever
from tests.fakes import FakeClaude, cite, cite_web, message, plan, step, text, tool_use

PAGE = "https://www.getnet.net/br/crediario"
WEB = "https://x.test"
UNCITED = message(text("Up to 48 installments."))
CITED = message(text("Up to 48 installments.", [cite(PAGE)]))
NO_FIGURE = message(text("You can sell in installments.", [cite(PAGE)]))
UNCONFIRMED = f"{text_for('unconfirmed', 'en')}\n\n{text_for('offer_human', 'en')}"
DOWN = anthropic.APIConnectionError(request=httpx.Request("POST", "http://x"))


def knowledge(*replies, source="getnet") -> FakeClaude:
    route = plan(step("knowledge", source=source, query="crediário"))
    return FakeClaude(router=[route], knowledge=list(replies))


def tools(request: dict) -> set[str]:
    return {t["name"] for t in request.get("tools", [])}


async def test_web_search_is_only_offered_for_web_questions(chat):
    getnet = knowledge(CITED)
    web = knowledge(message(text("Sunny.", [cite_web(WEB, "Sol")])), source="web")
    await chat(getnet)
    await chat(web)
    assert "web_search" not in tools(getnet.requests("knowledge")[0])
    assert "web_search" in tools(web.requests("knowledge")[0])


async def test_answer_without_a_source_is_written_again_from_the_pages(chat):
    claude = knowledge(UNCITED, CITED)
    body = (await chat(claude)).json()
    assert body["response"] == "Up to 48 installments."
    assert [s["url"] for s in body["sources"]] == [PAGE]
    *pages, instruction = claude.requests("knowledge")[1]["messages"][0]["content"]
    assert PAGE in [p["source"] for p in pages]
    assert "Up to 48 installments." in instruction["text"]


async def test_the_second_attempt_has_the_pages_found_by_the_model_too(chat):
    search = tool_use("search_knowledge_base", query="chargeback contesta compra")
    claude = knowledge(search, UNCITED, CITED)
    await chat(claude)
    *pages, _ = claude.requests("knowledge")[2]["messages"][0]["content"]
    assert any(p["source"].endswith("/chargeback") for p in pages)
    texts = [p["content"][0]["text"] for p in pages]
    assert len(texts) == len(set(texts))  # a page found twice is sent once


@pytest.mark.parametrize("second", [UNCITED, DOWN], ids=["still no source", "no second answer"])
async def test_answer_that_never_had_a_source_is_not_sent(chat, second):
    body = (await chat(knowledge(UNCITED, second))).json()
    assert (body["response"], body["sources"]) == (UNCONFIRMED, [])


async def test_saying_that_the_site_has_no_answer_needs_no_source(chat):
    report = tool_use("report_unresolved", reason="Not on the site.")
    search = tool_use("search_knowledge_base", query="chargeback contesta compra")
    claude = knowledge(search, report, message(text("I did not find it.")))
    body = (await chat(claude)).json()
    assert body["response"].startswith("I did not find it.")
    assert len(claude.requests("knowledge")) == 3


def last_result(request: dict) -> str:
    return str(request["messages"][-1]["content"][0]["content"])


async def test_one_search_is_not_enough_to_give_up(chat):
    """The right page was the 7th result of the only search, and the reply said there was none."""
    report = tool_use("report_unresolved", reason="Not on the site.")
    claude = knowledge(report, report, message(text("I did not find it.")))
    body = (await chat(claude)).json()
    _, refused, accepted = claude.requests("knowledge")
    assert "only one search was made" in last_result(refused)
    assert last_result(accepted).startswith("Recorded")  # asked once: it never becomes a loop
    assert body["response"].startswith("I did not find it.")


async def test_web_questions_can_be_given_up_at_once(chat):
    report = tool_use("report_unresolved", reason="No forecast.")
    claude = knowledge(report, message(text("I did not find it.")), source="web")
    await chat(claude)
    assert last_result(claude.requests("knowledge")[1]).startswith("Recorded")


async def test_searching_again_brings_other_passages(chat):
    again = tool_use("search_knowledge_base", query="crediário")
    claude = knowledge(again, NO_FIGURE)
    await chat(claude, retrieval_top_k=1)
    first, second = claude.requests("knowledge")
    (seen, _), (result,) = first["messages"][0]["content"], second["messages"][-1]["content"]
    texts = [r["content"][0]["text"] for r in [seen, *result["content"]]]
    assert len(texts) > 1
    assert len(texts) == len(set(texts))


async def test_a_page_that_just_missed_the_first_search_comes_with_the_second(chat, monkeypatch):
    """The right page was 7th of 6. With other words it was 34th, so searching again lost it."""
    ranking = {"crediário": ["a", "b", "c"], "chargeback": ["d", "e", "a", "b"]}

    async def ranked(self, query, top_k):
        now = datetime(2026, 12, 30)
        return [Passage(f"{WEB}/{n}", n, n, n, now, 1.0) for n in ranking[query][:top_k]]

    monkeypatch.setattr(Retriever, "search", ranked)
    claude = knowledge(tool_use("search_knowledge_base", query="chargeback"), NO_FIGURE)
    await chat(claude, retrieval_top_k=1)
    first, second = claude.requests("knowledge")
    assert [r["title"] for r in first["messages"][0]["content"][:-1]] == ["a"]
    (result,) = second["messages"][-1]["content"]
    assert [r["title"] for r in result["content"]] == ["d", "b", "c"]


async def test_only_agents_that_share_a_message_are_told_to_keep_to_their_part(chat):
    """One gave the dollar rate, the other said it could not confirm it, and the reply had both."""

    def told(claude, agent):
        return [ONLY_YOUR_PART in str(r["messages"][0]["content"]) for r in claude.requests(agent)]

    alone = knowledge(NO_FIGURE)
    await chat(alone)
    assert told(alone, "knowledge") == [False]

    claude = FakeClaude(
        router=[plan(step("customer_support"), step("knowledge"), step("escalation"))],
        customer_support=[message(text("The terminal is offline."))],
        knowledge=[NO_FIGURE],
        escalation=lambda _: message(text("done")),
    )
    await chat(claude)
    assert told(claude, "customer_support") == told(claude, "knowledge") == [True]
    assert not any(told(claude, "escalation"))  # the person must read about the whole message


@pytest.mark.parametrize("after", [True, False])
async def test_account_data_never_reaches_a_step_that_searches_the_web(chat, after):
    secret = "Your deposit was R$ 746,75."
    claude = FakeClaude(
        router=[plan(step("customer_support"), step("knowledge", source="web", after=after))],
        customer_support=[
            tool_use("get_settlement_schedule", sales_date=None),
            message(text(secret)),
        ],
        knowledge=[message(text("Sunny.", [cite_web(WEB, "Sol")]))] * 2,
    )
    opened = (await chat(claude)).json()
    assert secret in opened["response"]
    later = knowledge(message(text("Sunny.", [cite_web(WEB, "Sol")])), source="web")
    await chat(later, "and tomorrow?", conversation_id=opened["conversation_id"])

    for request in (*claude.requests("knowledge"), *later.requests("knowledge")):
        assert "746,75" not in str(request["messages"])


async def test_findings_reach_only_the_step_that_needs_them(chat):
    def run(after):
        return FakeClaude(
            router=[
                plan(
                    step("customer_support"),
                    step("knowledge", query="erro", after=True),
                    step("knowledge", query="crediário", after=after),
                )
            ],
            customer_support=[message(text("The terminal is offline."))],
            knowledge=lambda _: message(text("Restart it.", [cite(PAGE)])),
        )

    for after, expected in ((True, 2), (False, 1)):
        claude = run(after)
        await chat(claude)
        informed = [
            r for r in claude.requests("knowledge") if "terminal is offline" in str(r["messages"])
        ]
        assert len(informed) == expected
