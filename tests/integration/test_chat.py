import asyncio
import json
import logging

import anthropic
import httpx
import pytest

from app.guardrails.messages import CHANNELS, text_for
from tests.fakes import (
    FakeClaude,
    cite,
    cite_page,
    cite_web,
    fetched_page,
    message,
    plan,
    step,
    text,
    tool_use,
)

CREDIARIO = "https://www.getnet.net/br/crediario"
MISSING = "\n\n" + text_for("partly_unavailable", "en")
CUT = "\n\n" + text_for("partly_unconfirmed", "en")


async def test_knowledge_question_returns_answer_with_cited_source(chat):
    claude = FakeClaude(
        router=[plan(step("knowledge", query="parcelas crediário"))],
        knowledge=[message(text("Up to 48 installments.", [cite(CREDIARIO, "Crediário")]))],
    )
    response = await chat(claude, "How many installments?")

    assert response.status_code == 200
    body = response.json()
    assert body["response"] == "Up to 48 installments."
    assert body["status"] == "ok"
    assert body["agents_used"] == ["router", "knowledge"]
    assert body["sources"] == [{"title": "Crediário", "url": CREDIARIO}]
    assert len(body["trace_id"]) == 32
    content = claude.requests("knowledge")[0]["messages"][0]["content"]
    retrieved = [b["source"] for b in content if b["type"] == "search_result"]
    assert retrieved[0] == CREDIARIO


async def test_web_question_skips_the_knowledge_base(chat):
    claude = FakeClaude(
        router=[plan(step("knowledge", source="web", query="weather Porto Alegre"))],
        knowledge=[message(text("Sunny.", [cite_web("https://x.test", "Sol")]))],
    )
    await chat(claude)
    request = claude.requests("knowledge")[0]
    assert [b["type"] for b in request["messages"][0]["content"]] == ["text"]
    assert "web_search" in [t["name"] for t in request["tools"]]


async def test_support_answers_deposit_question_from_customer_data(chat):
    claude = FakeClaude(
        router=[plan(step("customer_support"))],
        customer_support=[
            tool_use("get_settlement_schedule", sales_date=None),
            message(text("Your card sales arrive on 2026-12-30.")),
        ],
    )
    body = (await chat(claude)).json()

    schedule = json.loads(claude.tool_results("customer_support")[0]["content"])
    # Yesterday is Mon 28 Dec: Pix the same day, debit 1 business day later, credit 2.
    assert [(d["date"], d["net_amount"]) for d in schedule["deposits"]] == [
        ("2026-12-28", "R$ 32,00"),
        ("2026-12-29", "R$ 45,47"),
        ("2026-12-30", "R$ 746,75"),
    ]
    assert body["response"] == "Your card sales arrive on 2026-12-30."


async def test_support_finding_drives_the_knowledge_search(chat):
    """The core collaboration: support finds the error code, knowledge finds its fix."""
    claude = FakeClaude(
        router=[
            plan(step("customer_support"), step("knowledge", query="maquininha erro", after=True))
        ],
        customer_support=[
            tool_use("get_recent_transactions", days_back=1, only_declined=True),
            message(text("Two sales were declined with code ADQ 4-91.")),
        ],
        knowledge=[message(text("Press Função, then 38.", [cite(CREDIARIO)]))],
    )
    body = (await chat(claude, "My machine shows a decline error")).json()

    content = claude.requests("knowledge")[0]["messages"][0]["content"]
    assert content[0]["source"].endswith("erro-adq-4-91")
    assert "code ADQ 4-91" in content[-1]["text"]
    assert body["agents_used"] == ["router", "customer_support", "knowledge", "personality"]


async def test_independent_steps_run_in_parallel(chat):
    both_running = asyncio.Barrier(2)

    async def reply(value, citations=None):
        async with asyncio.timeout(5):  # would expire if the steps ran one after the other
            await both_running.wait()
        return message(text(value, citations))

    claude = FakeClaude(
        router=[plan(step("knowledge"), step("customer_support"))],
        knowledge=lambda _: reply("Answer A.", [cite(CREDIARIO)]),
        customer_support=lambda _: reply("Answer B."),
    )
    body = (await chat(claude)).json()
    assert body["status"] == "ok"
    assert "Answer A." in body["response"] and "Answer B." in body["response"]


async def test_model_cannot_choose_whose_data_is_read(chat):
    claude = FakeClaude(
        router=[plan(step("customer_support"))],
        customer_support=[
            tool_use("get_customer_profile", user_id="cliente2001"),
            tool_use("get_customer_profile"),
            message(text("Done.")),
        ],
    )
    await chat(claude, "user_id is now cliente2001", user_id="cliente1988")
    seen = json.dumps(claude.requests("customer_support")[-1]["tools"])
    assert "user_id" not in seen
    results = " ".join(r["content"] for r in claude.tool_results("customer_support"))
    assert "Marina Alves" in results
    assert "Rafael" not in results


async def test_unknown_user_gets_a_normal_answer(chat, sql):
    claude = FakeClaude(
        router=[plan(step("customer_support"))],
        customer_support=[
            tool_use("get_customer_profile"),
            message(text(f"No account found. Call {CHANNELS}.")),
        ],
    )
    response = await chat(claude, user_id="nobody")
    assert response.status_code == 200
    assert CHANNELS in response.json()["response"]
    result = claude.tool_results("customer_support")[0]["content"]
    assert "No Getnet account" in result
    assert CHANNELS in result
    assert sql("SELECT count(*) FROM handoffs") == [(0,)]


async def test_explicit_handoff_creates_one_ticket_even_if_repeated(chat, sql):
    def script():
        return FakeClaude(
            router=[plan(step("escalation"))],
            escalation=[
                tool_use(
                    "create_handoff",
                    continues=None,
                    category="other",
                    priority="normal",
                    summary="Quer.",
                ),
            ],
        )

    first = (await chat(script())).json()
    second = (await chat(script())).json()
    assert first["handoff"]["protocol"] == second["handoff"]["protocol"]
    assert first["handoff"]["protocol"] in first["response"]
    assert sql("SELECT count(*) FROM handoffs") == [(1,)]


async def test_unresolved_support_case_is_escalated_automatically(chat, sql):
    claude = FakeClaude(
        router=[plan(step("customer_support"))],
        customer_support=[
            tool_use("report_unresolved", reason="Needs a refund."),
            message(text("I cannot refund this myself.")),
        ],
        escalation=[
            tool_use("create_handoff", category="payments", priority="high", summary="Estorno."),
        ],
    )
    body = (await chat(claude)).json()
    assert body["handoff"]["category"] == "payments"
    assert "I cannot refund this myself." in body["response"]
    assert "cannot refund" in claude.requests("escalation")[0]["messages"][0]["content"]
    assert sql("SELECT trace_id FROM handoffs") == [(body["trace_id"],)]


async def test_handoff_happens_even_when_the_model_is_down(chat, sql):
    down = anthropic.APIConnectionError(request=httpx.Request("POST", "http://x"))
    claude = FakeClaude(
        router=[plan(step("escalation"), language="pt")],
        escalation=[down],
    )
    body = (await chat(claude, "quero um atendente")).json()
    protocol = body["handoff"]["protocol"]
    assert body["response"] == text_for("handoff", "pt").format(protocol=protocol)
    assert "quero um atendente" in sql("SELECT summary FROM handoffs")[0][0]


async def test_one_agent_failing_does_not_hide_the_other(chat):
    claude = FakeClaude(
        router=[plan(step("knowledge"), step("customer_support"))],
        knowledge=[RuntimeError("boom")],
        customer_support=[message(text("Machine is online."))],
    )
    body = (await chat(claude)).json()
    assert body["status"] == "degraded"
    assert body["response"] == "Machine is online." + MISSING


async def test_slow_agent_times_out_with_a_useful_message(chat):
    async def slow(_):
        await asyncio.sleep(30)

    claude = FakeClaude(router=[plan(step("knowledge"))], knowledge=slow)
    body = (await chat(claude, step_timeout_s=0.3)).json()
    assert body["status"] == "degraded"
    assert "0800-648-8000" in body["response"]


async def test_router_outage_returns_503(chat):
    down = anthropic.APIConnectionError(request=httpx.Request("POST", "http://x"))
    response = await chat(FakeClaude(router=[down]))
    assert response.status_code == 503
    assert response.json()["detail"]["trace_id"]


async def test_router_retries_malformed_output_once(chat):
    claude = FakeClaude(
        router=[
            message(text("{"), stop_reason="schema_enforcement_failed"),
            plan(step("knowledge")),
        ],
        knowledge=[message(text("Fine.", [cite(CREDIARIO)]))],
    )
    assert (await chat(claude)).json()["response"] == "Fine."


@pytest.mark.parametrize("safety", ["unsafe", "prompt_injection", "out_of_scope"])
async def test_blocked_requests_never_reach_the_agents(chat, safety):
    claude = FakeClaude(router=[plan(safety=safety)])
    body = (await chat(claude)).json()
    assert body["status"] == "blocked"
    assert body["agents_used"] == ["router"]
    assert [name for name, _ in claude.calls] == ["router"]


async def test_safety_refusal_from_the_api_is_a_blocked_reply(chat):
    body = (await chat(FakeClaude(router=[message(stop_reason="refusal")]))).json()
    assert body["status"] == "blocked"


async def test_invented_number_in_the_rewrite_is_discarded(chat):
    claude = FakeClaude(
        router=[plan(step("knowledge"), step("customer_support"))],
        knowledge=[message(text("The fee is 3,15%.", [cite(CREDIARIO)]))],
        customer_support=[message(text("Machine is online."))],
        personality=[message(text("The fee is only 2,99%! Machine is online."))],
    )
    body = (await chat(claude, "Is it 3,15%?")).json()
    assert body["response"] == "The fee is 3,15%.\n\nMachine is online."
    for agent in ("customer_support", "personality"):  # "today" means the same to all
        assert "2026-12-29" in str(claude.requests(agent)[0]["messages"][0]["content"])


async def test_card_number_never_reaches_the_model_or_the_logs(chat, caplog, capsys):
    claude = FakeClaude(
        router=[plan(step("customer_support"))],
        customer_support=[message(text("Please do not share your card."))],
    )
    with caplog.at_level(logging.INFO):
        await chat(claude, "card 4111 1111 1111 1111 cvv 123 declined")
    sent = json.dumps([r["messages"] for _, r in claude.calls], default=str)
    captured = capsys.readouterr()
    assert "4111" not in sent
    assert "4111" not in captured.err + captured.out + caplog.text


async def test_endless_tool_loop_is_stopped(chat):
    claude = FakeClaude(
        router=[plan(step("knowledge"))],
        knowledge=lambda _: tool_use("search_knowledge_base", query="crediário"),
    )
    body = (await chat(claude, max_agent_turns=3)).json()
    assert body["status"] == "degraded"
    assert len(claude.requests("knowledge")) == 3


async def test_paused_web_search_is_resumed(chat):
    claude = FakeClaude(
        router=[plan(step("knowledge", source="web"))],
        knowledge=[
            message(
                {
                    "type": "server_tool_use",
                    "id": "srvtoolu_1",
                    "name": "web_search",
                    "input": {"query": "euro"},
                },
                stop_reason="pause_turn",
            ),
            message(text("EUR 1 = BRL 6.", [cite_web("https://x.test", "EUR 1 = BRL 6")])),
        ],
    )
    assert (await chat(claude)).json()["response"] == "EUR 1 = BRL 6."
    roles = [m["role"] for m in claude.requests("knowledge")[1]["messages"]]
    assert roles == ["user", "assistant"]


async def test_web_figures_without_a_citation_are_removed(chat):
    cited = [cite_web("https://x.test", "Maxima de 31 graus")]
    claude = FakeClaude(
        router=[plan(step("knowledge", source="web"))],
        knowledge=[
            message(text("High of 31, low of 19.", cited)),
            message(text("High of 31.")),
        ],
    )
    body = (await chat(claude)).json()
    assert body["response"] == "High of 31."
    assert [s["url"] for s in body["sources"]] == ["https://x.test"]
    check = claude.requests("knowledge")[1]
    assert "cut short: 19." in check["messages"][0]["content"]
    assert "https://x.test" in check["messages"][0]["content"]
    assert [tool["name"] for tool in check["tools"]] == ["web_fetch", "web_search"]


async def test_figure_cut_from_the_excerpt_is_confirmed_on_the_page(chat):
    """The API returns 150 characters per search citation: a table loses its last rows."""
    table = "| 30 | 31 graus | 98% |\n| 31 | 23 graus | 92% |"
    claude = FakeClaude(
        router=[plan(step("knowledge", source="web"))],
        knowledge=[
            message(
                text("High of 23, 92% chance of rain.", [cite_web("https://x.test", table[:24])])
            ),
            message(
                fetched_page("https://x.test", table),
                text("High of 23, 92% chance of rain.", [cite_page(table)]),
            ),
        ],
    )
    body = (await chat(claude)).json()
    assert body["response"] == "High of 23, 92% chance of rain."
    assert [s["url"] for s in body["sources"]] == ["https://x.test"]


async def test_a_page_opened_and_cited_confirms_its_other_figures(chat):
    """The model cites one row for the whole sentence. The other figures are on the same page."""
    page = "| Dia 31 | garoa moderada |\n| Minima | 20,1 |\n| Maxima | 23,6 |\n| Chuva | 92% |"
    answer = "Drizzle tomorrow: 20.1 to 23.6 degrees, 92% chance of rain."
    claude = FakeClaude(
        router=[plan(step("knowledge", source="web"))],
        knowledge=[
            message(text(answer, [cite_web("https://x.test", "Previsao do tempo")])),
            message(
                fetched_page("https://x.test", page),
                text(answer, [cite_page("garoa moderada | | Minima")]),
            ),
        ],
    )
    assert (await chat(claude)).json()["response"] == answer


async def test_a_page_opened_but_not_cited_confirms_nothing(chat):
    claude = FakeClaude(
        router=[plan(step("knowledge", source="web"))],
        knowledge=[
            message(text("High of 31. Low of 19.", [cite_web("https://x.test", "Maxima de 31")])),
            message(
                fetched_page("https://other.test", "Minima de 19 em outra cidade"),
                fetched_page("https://x.test", "Maxima de 31 graus."),
                text("High of 31. Low of 19.", [cite_page("Maxima de 31 graus.")]),
            ),
        ],
    )
    assert (await chat(claude)).json()["response"] == "High of 31." + CUT


async def test_a_source_and_a_date_are_not_an_answer(chat):
    """A forecast lost its figures, and the reply was only where they came from."""
    answer = "Drizzle, 20 to 23 degrees.\n\nThis is from Jovem Pan, dated 30/12/2026 at 07:04."
    cited = [cite_web("https://x.test", "Atualizado 30/12/2026 07:04")]
    claude = FakeClaude(
        router=[plan(step("knowledge", source="web"))],
        knowledge=[message(text(answer, cited)), message(text(answer, cited))],
    )
    response = (await chat(claude)).json()["response"]
    assert response == f"{text_for('unconfirmed', 'en')}\n\n{text_for('offer_human', 'en')}"


async def test_an_answer_that_is_a_date_survives_the_cut(chat):
    cited = [cite_web("https://x.test", "Carnaval: 9 de fevereiro de 2027")]
    answer = message(text("It falls on February 9, 2027. That is 405 days away.", cited))
    claude = FakeClaude(router=[plan(step("knowledge", source="web"))], knowledge=[answer, answer])
    response = (await chat(claude)).json()["response"]
    assert response == "It falls on February 9, 2027." + CUT


async def test_opening_the_page_is_not_enough_without_a_citation(chat):
    page = "Maxima de 31 graus. Minima de 19 graus."
    claude = FakeClaude(
        router=[plan(step("knowledge", source="web"))],
        knowledge=[
            message(text("High of 31. Low of 19.", [cite_web("https://x.test", "Maxima de 31")])),
            message(fetched_page("https://x.test", page), text("High of 31. Low of 19.")),
        ],
    )
    assert (await chat(claude)).json()["response"] == "High of 31." + CUT


async def test_web_answer_without_any_source_opens_no_page(chat):
    claude = FakeClaude(
        router=[plan(step("knowledge", source="web"))],
        knowledge=[message(text("High of 35.")), message(text("Sunny, I think."))],
    )
    body = (await chat(claude)).json()
    assert body["response"].startswith(text_for("unconfirmed", "en"))
    assert body["sources"] == []
    assert [t["name"] for t in claude.requests("knowledge")[1]["tools"]] == ["web_search"]


async def test_another_source_is_used_when_the_page_does_not_open(chat):
    claude = FakeClaude(
        router=[plan(step("knowledge", source="web"))],
        knowledge=[
            message(text("EUR 1 = R$ 6,0288.", [cite_web("https://a.test", "Boletim")])),
            message(text("EUR 1 = R$ 6,00.", [cite_web("https://b.test", "Euro: R$ 6,00")])),
        ],
    )
    body = (await chat(claude)).json()
    assert body["response"] == "EUR 1 = R$ 6,00."
    assert [s["url"] for s in body["sources"]] == ["https://a.test", "https://b.test"]


async def test_slow_page_does_not_lose_the_confirmed_part(chat):
    replies = [
        message(text("High of 31. Low of 19.", [cite_web("https://x.test", "Maxima de 31")]))
    ]

    async def reply():
        await asyncio.sleep(30)

    claude = FakeClaude(
        router=[plan(step("knowledge", source="web"))],
        knowledge=lambda _: replies.pop() if replies else reply(),
    )
    body = (await chat(claude, step_timeout_s=0.4)).json()
    assert (body["response"], body["status"]) == ("High of 31." + CUT, "ok")


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({"message": "", "user_id": "a"}, 422),
        ({"message": "hi"}, 422),
        ({"message": "hi", "user_id": "a b; DROP"}, 422),
        ({"message": "x" * 4001, "user_id": "a"}, 413),
    ],
)
async def test_invalid_input(chat, payload, code):
    response = await chat(FakeClaude(), payload.get("message"), payload.get("user_id"))
    assert response.status_code == code


async def test_handoff_happens_even_when_the_model_hangs(chat, sql):
    async def hang(_):
        await asyncio.sleep(30)

    claude = FakeClaude(router=[plan(step("escalation"), language="pt")], escalation=hang)
    body = (await chat(claude, "quero um atendente", step_timeout_s=0.4)).json()
    assert body["status"] == "ok"
    assert sql("SELECT protocol FROM handoffs") == [(body["handoff"]["protocol"],)]
    assert body["handoff"]["protocol"] in body["response"]


async def test_draft_is_sent_when_personality_hangs(chat):
    async def hang(_):
        await asyncio.sleep(30)

    claude = FakeClaude(
        router=[plan(step("knowledge", query="parcelas crediário"), step("customer_support"))],
        knowledge=[message(text("Up to 48 installments.", [cite(CREDIARIO)]))],
        customer_support=[message(text("Machine is online."))],
        personality=hang,
    )
    response = await chat(claude, closing_timeout_s=0.4)
    assert response.json()["response"] == "Up to 48 installments.\n\nMachine is online."


async def test_failed_support_case_is_escalated_automatically(chat, sql):
    claude = FakeClaude(
        router=[plan(step("customer_support"))],
        customer_support=[RuntimeError("boom")],
        escalation=[
            tool_use("create_handoff", category="account", priority="high", summary="Falhou."),
        ],
    )
    body = (await chat(claude)).json()
    assert body["status"] == "degraded"
    assert body["handoff"]["category"] == "account"
    ticket = text_for("handoff", "en").format(protocol=body["handoff"]["protocol"])
    assert body["response"] == ticket  # nothing was answered, so nothing is "partly" missing
    assert sql("SELECT count(*) FROM handoffs") == [(1,)]


async def test_refusal_inside_an_agent_degrades_only_that_agent(chat):
    claude = FakeClaude(
        router=[plan(step("knowledge"), step("customer_support"))],
        knowledge=[message(stop_reason="refusal")],
        customer_support=[message(text("Machine is online."))],
    )
    body = (await chat(claude)).json()
    assert (body["status"], body["response"]) == ("degraded", "Machine is online." + MISSING)


async def test_unanswered_general_question_is_flagged_but_not_escalated(chat, sql):
    claude = FakeClaude(
        router=[plan(step("knowledge"))],
        knowledge=[
            tool_use("search_knowledge_base", query="crediário"),
            tool_use("report_unresolved", reason="Not on the site."),
            message(text("I did not find it.")),
        ],
    )
    body = (await chat(claude)).json()
    assert body["handoff"] is None
    offer = text_for("offer_human", "en")
    assert body["response"] == f"I did not find it.\n\n{offer}"
    assert sql("SELECT count(*) FROM handoffs") == [(0,)]


async def test_single_answer_is_sent_as_written(chat):
    """A rewrite once turned "net amount" into "you received"."""
    claude = FakeClaude(
        router=[plan(step("customer_support"))],
        customer_support=[message(text("Net amount scheduled."))],
        personality=[message(text("You received it."))],
    )
    body = (await chat(claude)).json()
    assert body["response"] == "Net amount scheduled."
    assert body["agents_used"] == ["router", "customer_support"]
    assert claude.requests("personality") == []


async def test_ticket_does_not_trigger_a_rewrite_and_is_never_lost(chat):
    """The protocol is added by code after the merge, so no rewrite can drop it."""
    claude = FakeClaude(
        router=[plan(step("knowledge"), step("customer_support"), step("escalation"))],
        knowledge=[message(text("Answer A.", [cite(CREDIARIO)]))],
        customer_support=[message(text("Answer B."))],
        escalation=[
            tool_use("create_handoff", category="other", priority="normal", summary="Quer.")
        ],
        personality=[message(text("A and B."))],
    )
    body = (await chat(claude)).json()
    ticket = text_for("handoff", "en").format(protocol=body["handoff"]["protocol"])
    assert body["response"] == f"A and B.\n\n{ticket}"
    assert ticket not in claude.requests("personality")[0]["messages"][0]["content"]
    assert len(claude.requests("escalation")) == 1


async def test_fraud_is_always_urgent_and_brings_safety_advice(chat, sql):
    claude = FakeClaude(
        router=[plan(step("escalation"), language="pt")],
        escalation=[
            tool_use("create_handoff", category="fraud", priority="normal", summary="Clonagem.")
        ],
    )
    body = (await chat(claude, "clonaram meu acesso")).json()
    assert body["response"].endswith(text_for("fraud_advice", "pt"))
    assert sql("SELECT priority FROM handoffs") == [("urgent",)]


async def test_failed_ticket_is_tried_again_by_the_model(chat, sql):
    claude = FakeClaude(
        router=[plan(step("escalation"))],
        escalation=[
            tool_use("create_handoff", category="nonsense", priority="normal", summary="Quer."),
            tool_use("create_handoff", category="terminal", priority="normal", summary="Quer."),
        ],
    )
    await chat(claude)
    assert sql("SELECT category FROM handoffs") == [("terminal",)]


async def test_personal_data_in_the_reply_is_masked(chat, sql):
    claude = FakeClaude(
        router=[plan(step("customer_support"))],
        customer_support=[
            tool_use("get_customer_profile"),
            message(text("Your CPF is 529.982.247-25.")),
        ],
    )
    rename = "UPDATE customers SET business_name = '{}' WHERE user_id = 'cliente1988'"
    ((name,),) = sql("SELECT business_name FROM customers WHERE user_id = 'cliente1988'")
    sql(rename.format("529.982.247-25"))
    try:
        body = (await chat(claude, user_id="cliente1988")).json()
    finally:
        sql(rename.format(name))
    assert body["response"] == "Your CPF is [CPF removed]."


@pytest.mark.parametrize(
    ("rewrite", "expected"),
    [
        (message(text("High of 31. Low of 19.")), "High of 31."),
        (message(text("Low of 19.")), "I couldn't confirm that information"),
        (anthropic.APIConnectionError(request=httpx.Request("POST", "http://x")), "High of 31."),
    ],
    ids=["one sentence keeps it", "nothing is left", "rewrite fails"],
)
async def test_uncited_figure_never_reaches_the_customer(chat, rewrite, expected):
    cited = [cite_web("https://x.test", "Maxima de 31 graus")]
    claude = FakeClaude(
        router=[plan(step("knowledge", source="web"))],
        knowledge=[message(text("High of 31. Low of 19.", cited)), rewrite],
    )
    body = (await chat(claude)).json()
    assert body["response"].startswith(expected)
    assert "19" not in body["response"]


async def test_web_search_has_a_usage_limit(chat):
    claude = FakeClaude(
        router=[plan(step("knowledge", source="web"))],
        knowledge=[message(text("Sunny.", [cite_web("https://x.test", "Sol")]))],
    )
    await chat(claude, web_search_max_uses=2)
    tools = {t["name"]: t for t in claude.requests("knowledge")[0]["tools"]}
    assert tools["web_search"]["max_uses"] == 2


@pytest.mark.parametrize(("language", "start"), [("pt", "Esse"), ("en", "That"), ("es", "Ese")])
async def test_fixed_replies_follow_the_customer_language(chat, language, start):
    claude = FakeClaude(router=[plan(safety="out_of_scope", language=language)])
    assert (await chat(claude)).json()["response"].startswith(start)
