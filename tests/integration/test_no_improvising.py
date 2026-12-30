"""No agent may state a figure that its sources do not have, whatever its prompt says."""

import anthropic
import httpx
import pytest

from app.agents.prompts import PROMPTS, load
from app.guardrails.messages import text_for
from tests.fakes import FakeClaude, cite, message, plan, step, text, tool_use

SALES = tool_use("get_recent_transactions", days_back=30, only_declined=False)
SCHEDULE = tool_use("get_settlement_schedule", sales_date=None)
CUT = text_for("partly_unconfirmed", "en")
SHARED = ("guidelines", "voice")
PAGE = "https://www.getnet.net/br/crediario"
DOWN = anthropic.APIConnectionError(request=httpx.Request("POST", "http://x"))


def support(*replies, escalation=None) -> FakeClaude:
    scripts = {"escalation": escalation} if escalation else {}
    return FakeClaude(
        router=[plan(step("customer_support"))], customer_support=list(replies), **scripts
    )


def ticket(summary: str) -> list:
    return [tool_use("create_handoff", category="payments", priority="normal", summary=summary)]


@pytest.mark.parametrize("name", [p.stem for p in PROMPTS.glob("*.md") if p.stem not in SHARED])
def test_every_agent_starts_from_the_same_rules(name):
    rules = (PROMPTS / "guidelines.md").read_text().strip()
    assert "Never improvise" in rules
    assert load(name).startswith(rules)
    voice = (PROMPTS / "voice.md").read_text().strip()
    assert (voice in load(name)) is (name in ("knowledge", "support", "personality"))


async def test_fee_read_from_the_sale_is_accepted(chat):
    claude = support(SALES, message(text("You paid 3,15% on credit 1x and 6,05% on 3x.")))
    body = (await chat(claude)).json()
    assert body["response"] == "You paid 3,15% on credit 1x and 6,05% on 3x."
    assert len(claude.requests("customer_support")) == 2


async def test_fee_worked_out_from_deposits_is_sent_back(chat):
    """What run 9 did: gross minus net, then an average of two different sales."""
    claude = support(
        SCHEDULE,
        message(text("From R$ 789,00 you received R$ 746,75, a discount of 5,35%.")),
        message(text("I could not confirm your fee.")),
    )
    body = (await chat(claude)).json()
    assert body["response"] == "I could not confirm your fee."
    correction = claude.requests("customer_support")[-1]["messages"][0]["content"]
    assert "not in the data below: 5.35, 789." in correction
    assert "R$ 746,75" in correction.split("<data>")[1]


@pytest.mark.parametrize("second", [message(text("Net R$ 746,75. Fee 5,35%.")), DOWN])
async def test_figure_that_survives_the_correction_is_cut_and_announced(chat, second):
    claude = support(SCHEDULE, message(text("Net R$ 746,75. Fee 5,35%.")), second)
    assert (await chat(claude)).json()["response"] == f"Net R$ 746,75.\n\n{CUT}"


async def test_nothing_confirmed_is_said_and_goes_to_a_human(chat, sql):
    guess = message(text("Your fee is about 5,35%."))
    claude = support(SCHEDULE, guess, guess, escalation=ticket("Quer saber a taxa."))
    body = (await chat(claude)).json()
    assert text_for("unconfirmed", "en") in body["response"]
    assert "5,35" not in body["response"]
    assert sql("SELECT count(*) FROM handoffs") == [(1,)]


async def test_getnet_answer_needs_the_figure_on_the_page(chat):
    claude = FakeClaude(
        router=[plan(step("knowledge", query="parcelas crediário"))],
        knowledge=[
            message(text("Up to 48 installments. Usually 77 for companies.", [cite(PAGE)])),
            message(text("Up to 48 installments.")),
        ],
    )
    assert (await chat(claude)).json()["response"] == "Up to 48 installments."


async def test_text_the_model_wrote_in_a_tool_call_is_not_a_source(chat):
    claude = FakeClaude(
        router=[plan(step("knowledge", query="crediário"))],
        knowledge=[
            tool_use("search_knowledge_base", query="crediário 77 parcelas"),
            message(text("Up to 77 installments.", [cite(PAGE)])),
            message(text("Up to 77 installments.", [cite(PAGE)])),
        ],
    )
    expected = f"{text_for('unconfirmed', 'en')}\n\n{text_for('offer_human', 'en')}"
    assert (await chat(claude)).json()["response"] == expected


async def test_rejected_tool_call_is_not_a_source(chat):
    """The error repeats what the model sent, so it must not confirm it."""
    guess = message(text("Your fee is 77%. It is an estimate."))
    claude = support(tool_use("get_settlement_schedule", sales_date="77%"), guess, guess)
    body = (await chat(claude)).json()
    assert "77%" in claude.requests("customer_support")[1]["messages"][-1]["content"][0]["content"]
    assert "77" not in body["response"]


async def test_operator_never_receives_an_invented_figure(chat, sql):
    claude = FakeClaude(
        router=[plan(step("escalation"))],
        escalation=ticket("Cliente quer rever a taxa. Prejuízo de R$ 777,00."),
    )
    await chat(claude, "I want a person")
    assert sql("SELECT summary FROM handoffs") == [("Cliente quer rever a taxa.",)]
