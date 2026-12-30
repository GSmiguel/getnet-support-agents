import pytest

from app.db.pool import create_pool
from app.tools.handoff import HandoffArgs, HandoffQueue


@pytest.fixture
async def queue(database, sql):
    async with create_pool(database) as pool:
        yield HandoffQueue(pool)


def args(summary, category="payments", priority="normal"):
    return HandoffArgs(category=category, priority=priority, summary=summary)


async def test_second_problem_joins_the_open_ticket(queue, sql):
    first = await queue.create("cliente1988", args("Depósito não caiu."), "t1")
    second = await queue.create("cliente1988", args("Cobrança dupla.", priority="urgent"), "t2")

    assert second.protocol == first.protocol
    assert second.priority == "urgent"
    ((priority, summary, trace_id),) = sql("SELECT priority, summary, trace_id FROM handoffs")
    assert priority == "urgent"
    assert "Depósito não caiu." in summary and "Cobrança dupla." in summary
    assert trace_id == "t1" and "t2" in summary


async def test_repeating_never_lowers_the_priority(queue, sql):
    await queue.create("cliente1988", args("Fraude.", priority="urgent"), "t1")
    again = await queue.create("cliente1988", args("E aí?", priority="normal"), "t2")
    assert again.priority == "urgent"
    assert sql("SELECT priority FROM handoffs") == [("urgent",)]


async def test_other_subject_customer_or_old_ticket_opens_a_new_one(queue, sql):
    protocols = {(await queue.create("cliente1988", args("A"), "t")).protocol}
    protocols.add((await queue.create("cliente1988", args("B", category="fraud"), "t")).protocol)
    protocols.add((await queue.create("cliente2001", args("C"), "t")).protocol)
    sql("UPDATE handoffs SET created_at = now() - interval '61 minutes'")
    protocols.add((await queue.create("cliente1988", args("D"), "t")).protocol)
    assert len(protocols) == 4


async def test_queue_itself_refuses_to_continue_the_ticket_of_another_customer(queue, sql):
    theirs = await queue.create("cliente2001", args("Deles."), "t1")
    mine = await queue.create("cliente1988", args("Meu."), "t2", continues=theirs.protocol)
    assert mine.protocol != theirs.protocol
    ((summary,),) = sql("SELECT summary FROM handoffs WHERE protocol = %s", theirs.protocol)
    assert summary == "Deles."
