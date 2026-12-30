"""A human takes the conversation, answers the customer and gives it back to the assistant."""

import asyncio
import json

import pytest

from app.db.pool import create_pool
from evals.run import earlier_ticket
from tests.conftest import bearer, http_client
from tests.fakes import FakeClaude, cite, message, plan, step, text, tool_use

ANA, BIA = bearer("ana", role="operator"), bearer("bia", role="operator")


def asks_for_a_person(category="payments", priority="normal", summary="Quer um atendente."):
    ticket = {"category": category, "priority": priority, "summary": summary}
    return FakeClaude(
        router=[plan(step("escalation"), language="pt")],
        # `continues` is only in the schema when the customer already has a ticket.
        escalation=[tool_use("create_handoff", continues=None, **ticket)],
    )


@pytest.fixture
def desk(database):
    """Call an endpoint as an operator."""

    async def call(method, path="", headers=ANA, **options):
        async with http_client(database) as client:
            url = f"/operator/tickets{path}"
            return await client.request(method, url, headers=headers, **options)

    return call


async def test_a_human_answers_and_the_assistant_continues_with_what_was_said(chat, desk, database):
    opened = (await chat(asks_for_a_person(), "quero falar com uma pessoa")).json()
    protocol, conversation_id = opened["handoff"]["protocol"], opened["conversation_id"]

    (waiting,) = (await desk("GET")).json()
    assert (waiting["protocol"], waiting["status"]) == (protocol, "open")
    ticket = (await desk("GET", f"/{protocol}")).json()
    assert ticket["messages"][0]["text"] == "quero falar com uma pessoa"
    assert ticket["trace_id"] == opened["trace_id"]

    assert (await desk("POST", f"/{protocol}/claim")).json()["operator"] == "ana"
    silent = FakeClaude()
    held = (await chat(silent, "alguém aí?", conversation_id=conversation_id)).json()
    assert held["status"] == "with_human" and protocol in held["response"]
    assert silent.calls == []  # the assistant does not talk over a person

    sent = await desk("POST", f"/{protocol}/reply", json={"message": "Estorno feito hoje."})
    assert sent.status_code == 201
    async with http_client(database) as client:
        url = f"/conversations/{conversation_id}/messages"
        inbox = (await client.get(url, headers=bearer("cliente1988"))).json()
    assert [m["author"] for m in inbox][-2:] == ["customer", "operator"]
    assert inbox[-1]["text"] == "Estorno feito hoje."

    closed = await desk("POST", f"/{protocol}/close", json={"resolution": "Estornado."})
    assert closed.json()["status"] == "closed"
    page = "https://www.getnet.net/br/crediario"
    resumed = FakeClaude(
        router=[plan(step("knowledge", query="crediário"))],
        knowledge=[message(text("O crediário permite parcelar em até 48x.", [cite(page)]))],
    )
    after = await chat(resumed, "e o crediário?", conversation_id=conversation_id)
    assert after.json()["status"] == "ok"
    prompt = resumed.requests("router")[0]["messages"][0]["content"]
    assert '{"author": "operator", "text": "Estorno feito hoje."}' in prompt
    assert "Estornado." not in prompt  # the resolution is a note between operators


async def test_the_assistant_still_answers_while_nobody_has_taken_the_ticket(chat):
    opened = (await chat(asks_for_a_person())).json()
    claude = FakeClaude(router=[plan(safety="out_of_scope")])
    reply = await chat(claude, conversation_id=opened["conversation_id"])
    assert reply.json()["status"] == "blocked"


@pytest.mark.parametrize(
    ("headers", "code"), [({}, 401), (bearer("cliente1988"), 403)], ids=["nobody", "customer"]
)
async def test_only_operators_reach_the_tickets(chat, desk, sql, headers, code):
    protocol = (await chat(asks_for_a_person())).json()["handoff"]["protocol"]
    body = {"message": "x", "resolution": "x"}
    calls = [
        desk("GET", headers=headers),
        desk("GET", f"/{protocol}", headers=headers),
        *(
            desk("POST", f"/{protocol}/{a}", headers, json=body)
            for a in ("claim", "reply", "close")
        ),
    ]
    assert {(await call).status_code for call in calls} == {code}
    assert sql("SELECT status FROM handoffs") == [("open",)]


async def test_a_ticket_has_one_operator(chat, desk):
    protocol = (await chat(asks_for_a_person())).json()["handoff"]["protocol"]
    claims = await asyncio.gather(
        *(desk("POST", f"/{protocol}/claim", headers) for headers in (ANA, BIA))
    )
    assert sorted(c.status_code for c in claims) == [200, 409]
    loser = BIA if claims[0].status_code == 200 else ANA
    body = {"message": "x", "resolution": "x"}
    for action in ("claim", "reply", "close"):
        assert (await desk("POST", f"/{protocol}/{action}", loser, json=body)).status_code == 409


async def test_closed_ticket_stays_closed_and_a_new_problem_opens_another(chat, desk):
    opened = (await chat(asks_for_a_person())).json()
    protocol = opened["handoff"]["protocol"]
    await desk("POST", f"/{protocol}/close", json={"resolution": "ok"})
    for action in ("claim", "reply", "close"):
        body = {"message": "x", "resolution": "x"}
        assert (await desk("POST", f"/{protocol}/{action}", json=body)).status_code == 409
    again = await chat(asks_for_a_person(), conversation_id=opened["conversation_id"])
    assert again.json()["handoff"]["protocol"] != protocol


async def test_most_urgent_then_oldest_comes_first(desk, sql):
    for protocol, priority, minutes in (
        ("GN-new", "normal", 1),
        ("GN-old", "normal", 9),
        ("GN-high", "high", 5),
        ("GN-fraud", "urgent", 1),
    ):
        sql(
            "INSERT INTO handoffs (protocol, user_id, category, priority, summary, created_at)"
            " VALUES (%s, 'cliente1988', 'other', %s, 'x', now() - make_interval(mins => %s))",
            protocol,
            priority,
            minutes,
        )
    tickets = (await desk("GET")).json()
    assert [t["protocol"] for t in tickets] == ["GN-fraud", "GN-high", "GN-old", "GN-new"]


async def test_ticket_follows_the_customer_to_a_new_conversation(chat, desk, sql):
    """Someone who comes back without the conversation id must still get the human's answer."""
    first = (await chat(asks_for_a_person(summary="Primeiro."))).json()
    protocol = first["handoff"]["protocol"]
    await desk("POST", f"/{protocol}/claim")
    sql("UPDATE handoffs SET created_at = now() - interval '3 hours'")

    second = (await chat(asks_for_a_person(summary="Voltei."))).json()
    assert second["handoff"]["protocol"] == protocol
    ticket = (await desk("GET", f"/{protocol}")).json()
    assert ticket["summary"].startswith("Primeiro.") and "Voltei." in ticket["summary"]
    held = await chat(FakeClaude(), conversation_id=second["conversation_id"])
    assert held.json()["status"] == "with_human"


async def test_what_the_operator_writes_is_masked_except_contacts(chat, desk):
    protocol = (await chat(asks_for_a_person())).json()["handoff"]["protocol"]
    said = "Vi o cartão 4111 1111 1111 1111. Ligue para (11) 3003-4000."
    reply = (await desk("POST", f"/{protocol}/reply", json={"message": said})).json()
    assert reply["text"] == "Vi o cartão [card number removed]. Ligue para (11) 3003-4000."


async def test_what_the_customer_said_earlier_reaches_the_ticket(chat, desk):
    """The figure is only in an earlier message, and the operator needs it."""
    blocked = FakeClaude(router=[plan(safety="out_of_scope")])
    opened = (await chat(blocked, "me cobraram R$ 512,34 a mais")).json()
    claude = asks_for_a_person(summary="O cliente diz que cobraram R$ 512,34 a mais.")
    asked = await chat(claude, "quero uma pessoa", conversation_id=opened["conversation_id"])
    ticket = await desk("GET", f"/{asked.json()['handoff']['protocol']}")
    assert "R$ 512,34" in ticket.json()["summary"]


async def test_ticket_that_does_not_exist_or_has_no_conversation(desk, sql):
    assert (await desk("GET", "/GN-none")).status_code == 404
    assert (await desk("POST", "/GN-none/claim")).status_code == 404
    sql(
        "INSERT INTO handoffs (protocol, user_id, category, priority, summary)"
        " VALUES ('GN-before', 'cliente1988', 'other', 'normal', 'from before conversations')"
    )
    assert (await desk("GET", "/GN-before")).json()["messages"] == []
    assert (await desk("POST", "/GN-before/reply", json={"message": "oi"})).status_code == 409


def looks_up_tickets():
    """Support, in a new conversation, asked about something a person promised."""
    return FakeClaude(
        router=[plan(step("customer_support"), language="pt")],
        customer_support=[tool_use("get_support_tickets"), message(text("Vi o seu chamado."))],
    )


async def tickets_seen(chat, user_id="cliente1988") -> list[dict]:
    claude = looks_up_tickets()
    assert (await chat(claude, "o que a atendente disse?", user_id)).json()["status"] == "ok"
    (result,) = claude.tool_results("customer_support")
    return json.loads(result["content"])


async def test_what_a_human_answered_is_known_in_every_conversation(chat, desk):
    opened = await chat(asks_for_a_person(summary="Nota interna."))
    protocol = opened.json()["handoff"]["protocol"]
    await desk("POST", f"/{protocol}/reply", json={"message": "Envio a proposta até sexta."})
    (ticket,) = await tickets_seen(chat)
    assert (ticket["protocol"], ticket["status"]) == (protocol, "with a person now")

    # The customer comes back, so the ticket moves to a newer conversation. Nothing is lost.
    await chat(asks_for_a_person(summary="Voltou."))
    await desk("POST", f"/{protocol}/reply", json={"message": "Proposta enviada."})
    await desk("POST", f"/{protocol}/close", json={"resolution": "Desconto máximo de 10%."})
    (ticket,) = await tickets_seen(chat)
    assert ticket["status"] == "closed by the person who handled it" and ticket["closed_at"]
    wrote = [m["text"] for m in ticket["what_the_person_wrote"]]
    assert wrote == ["Envio a proposta até sexta.", "Proposta enviada."]

    internal = json.dumps(ticket, ensure_ascii=False)
    for note in ("Desconto máximo", "Nota interna", "Voltou", "ana"):  # ana: the operator's login
        assert note not in internal
    assert await tickets_seen(chat, "cliente2001") == []


def continues(protocol, category="other", summary="Pediu de novo, sem novidade."):
    ticket = {"category": category, "priority": "normal", "summary": summary}
    return FakeClaude(
        router=[plan(step("escalation"), language="pt")],
        escalation=[tool_use("create_handoff", continues=protocol, **ticket)],
    )


async def test_asking_again_adds_only_what_is_new_to_the_ticket_that_exists(chat, desk, sql):
    """Even the next day, and even if the model now calls the same matter something else."""
    first = (await chat(asks_for_a_person(summary="Quer negociar a taxa."))).json()
    protocol = first["handoff"]["protocol"]
    sql("UPDATE handoffs SET created_at = now() - interval '1 day'")

    claude = continues(protocol)
    again = (await chat(claude, "e aí, alguém?")).json()
    prompt = claude.requests("escalation")[0]["messages"][0]["content"]
    assert "Quer negociar a taxa." in prompt.split("<open_tickets>")[1]
    assert again["handoff"] == first["handoff"]
    (ticket,) = (await desk("GET")).json()
    assert ticket["summary"].startswith("Quer negociar a taxa.\n\nNovo contato")
    assert ticket["summary"].endswith("Pediu de novo, sem novidade.")


async def test_only_a_ticket_of_this_customer_can_be_continued(chat, desk):
    theirs = await chat(asks_for_a_person(), user_id="cliente2001")
    theirs = theirs.json()["handoff"]["protocol"]
    mine = (await chat(asks_for_a_person())).json()["handoff"]["protocol"]
    for protocol in (theirs, "GN-invented"):
        claude = continues(protocol, category="account", summary="Assunto novo.")
        reply = (await chat(claude)).json()
        assert theirs not in str(claude.calls)
        assert reply["handoff"]["protocol"] != theirs
    other = (await desk("GET", f"/{theirs}")).json()
    assert "Assunto novo." not in other["summary"]
    new = [t for t in (await desk("GET")).json() if t["protocol"] not in (theirs, mine)]
    assert [t["summary"].startswith("Assunto novo.") for t in new] == [True]


async def test_fraud_is_never_added_to_a_ticket_about_something_else(chat):
    first = (await chat(asks_for_a_person())).json()["handoff"]["protocol"]
    claude = continues(first, category="fraud", summary="Vendas que não reconhece.")
    fraud = (await chat(claude, "clonaram meu acesso")).json()["handoff"]
    assert fraud["protocol"] != first
    assert (fraud["category"], fraud["priority"]) == ("fraud", "urgent")


async def test_ticket_closed_while_the_summary_was_written_is_mentioned_in_the_new_one(
    chat, desk, sql
):
    first = (await chat(asks_for_a_person())).json()["handoff"]["protocol"]
    script = continues(first).scripts["escalation"][0]

    def closes_meanwhile(request):
        sql("UPDATE handoffs SET status = 'closed'")
        return script

    claude = FakeClaude(router=[plan(step("escalation"))], escalation=closes_meanwhile)
    new = (await chat(claude)).json()["handoff"]["protocol"]
    assert new != first
    summary = (await desk("GET", f"/{new}")).json()["summary"]
    assert summary == f"Continua o chamado {first}, já encerrado. Pediu de novo, sem novidade."


async def test_evaluation_case_can_start_with_a_ticket_and_leaves_nothing_behind(
    chat, database, sql
):
    said = {"category": "payments", "summary": "x", "operator_said": "Até sexta.", "closed": True}
    async with create_pool(database) as pool:
        async with earlier_ticket(pool, {"user_id": "cliente1988", "ticket": said}):
            (ticket,) = await tickets_seen(chat)
            assert ticket["what_the_person_wrote"][0]["text"] == "Até sexta."
    assert sql("SELECT count(*) FROM handoffs") == [(0,)]
