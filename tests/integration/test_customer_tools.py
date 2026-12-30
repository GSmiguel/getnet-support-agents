"""The account tools against the demo data, without any model."""

import json
from datetime import date, datetime

import pytest

from app.db.pool import create_pool
from app.tools.customer import CustomerTools, NoArgs, SettlementArgs, TransactionsArgs
from tests.conftest import NOW


@pytest.fixture
async def tools(database):
    async with create_pool(database) as pool:
        yield lambda user_id, now=NOW: CustomerTools(pool, user_id, now)


async def deposits(tools: CustomerTools, day: date | None = None) -> dict:
    return json.loads(await tools.settlement(SettlementArgs(sales_date=day)))


async def test_each_customer_sees_only_their_own_data(tools):
    owned = {
        "cliente1988": ({"T-88101", "T-88102"}, "TX-10"),
        "cliente2001": ({"T-20011"}, "TX-20"),
        "cliente3050": ({"T-30501"}, "TX-30"),
        "cliente4400": (set(), "TX-40"),
    }
    for user_id, (terminal_ids, prefix) in owned.items():
        mine = tools(user_id)
        assert {t["id"] for t in json.loads(await mine.terminals(NoArgs()))} == terminal_ids
        sales = json.loads(
            await mine.transactions(TransactionsArgs(days_back=30, only_declined=False))
        )
        assert sales and all(s["id"].startswith(prefix) for s in sales)


async def test_unknown_user_gets_not_found_from_every_tool(tools):
    nobody = tools("nobody")
    replies = [
        await nobody.profile(NoArgs()),
        await nobody.terminals(NoArgs()),
        await nobody.settlement(SettlementArgs(sales_date=None)),
        await nobody.transactions(TransactionsArgs(days_back=1, only_declined=False)),
    ]
    assert all("No Getnet account" in r for r in replies)


async def test_declined_sales_are_never_deposited(tools):
    schedule = await deposits(tools("cliente1988"), NOW.date())
    assert schedule["deposits"] == []
    assert "No approved sales" in schedule["note"]


async def test_only_declined_filter(tools):
    async def ids(only_declined):
        args = TransactionsArgs(days_back=1, only_declined=only_declined)
        return [s["id"] for s in json.loads(await tools("cliente1988").transactions(args))]

    assert await ids(True) == ["TX-1005", "TX-1006"]
    assert len(await ids(False)) == 6


async def test_each_sale_shows_the_fee_it_was_charged(tools):
    args = TransactionsArgs(days_back=30, only_declined=False)
    sales = json.loads(await tools("cliente1988").transactions(args))
    assert {s["id"]: (s["fee"], s["fee_percent"]) for s in sales} == {
        "TX-1001": ("R$ 0,43", "0,94%"),
        "TX-1002": ("R$ 5,95", "3,15%"),
        "TX-1003": ("R$ 36,30", "6,05%"),
        "TX-1004": ("R$ 0,00", "0,00%"),
        "TX-1005": (None, None),  # declined: no fee, not a 0% fee
        "TX-1006": (None, None),
        "TX-1007": ("R$ 2,46", "3,15%"),
    }


async def test_standard_plan_deposits_each_instalment(tools):
    schedule = await deposits(tools("cliente2001"))
    assert [(d["date"], d["net_amount"]) for d in schedule["deposits"]] == [
        ("2026-12-29", "R$ 49,30"),  # debit
        ("2027-01-28", "R$ 138,03"),
        ("2027-03-01", "R$ 138,03"),  # 62 days later is Sunday 28 Feb
    ]


async def test_cents_that_do_not_divide_are_not_lost(tools, sql):
    sql(
        "INSERT INTO demo_transactions VALUES"
        " ('TX-T', 'cliente2001', 9, '10:00', 10000, 0, 'credit', 3, 'approved', NULL, NULL)"
    )
    try:
        schedule = await deposits(tools("cliente2001"), date(2026, 12, 20))
    finally:
        sql("DELETE FROM demo_transactions WHERE id = 'TX-T'")
    assert [d["net_amount"] for d in schedule["deposits"]] == ["R$ 33,34", "R$ 33,33", "R$ 33,33"]


async def test_account_problems_are_reported(tools):
    review = await deposits(tools("cliente3050"), date(2026, 12, 27))
    assert review["account_status"] == "under_review"
    assert [d["date"] for d in review["deposits"]] == ["2027-01-26"]

    no_bank = tools("cliente4400")
    assert "none registered" in json.loads(await no_bank.profile(NoArgs()))["receiving_account"]
    schedule = await deposits(no_bank)
    assert "cannot be made" in schedule["receiving_account"]
    assert [d["state"] for d in schedule["deposits"]] == [
        "cannot be made: no receiving account registered"
    ]
    states = [d["state"] for d in (await deposits(tools("cliente1988")))["deposits"]]
    assert states == ["date reached", "date reached", "scheduled"]


async def test_no_demo_sale_is_in_the_future(tools):
    early = datetime(2026, 12, 29, 6, 0, tzinfo=NOW.tzinfo)
    args = TransactionsArgs(days_back=1, only_declined=True)
    sales = json.loads(await tools("cliente1988", early).transactions(args))
    assert [s["when"] for s in sales] == ["2026-12-28 08:47", "2026-12-28 08:51"]
