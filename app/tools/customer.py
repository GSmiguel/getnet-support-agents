"""Customer Support tools.

user_id is bound by the application when the tools are created. It is not a tool argument, so
no prompt can make the model read another customer's data.
"""

import json
from collections import defaultdict
from datetime import date, datetime, timedelta

from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field

from app.guardrails.messages import CHANNELS
from app.llm.client import Tool
from app.tools.settlement import settlement_dates, settlement_rule

PLAN_NAMES = {
    "same_day": "same day (sales until 21h)",
    "two_business_days": "2 business days (credit and voucher)",
    "thirty_days": "30 days",
    "standard": "standard terms (each credit instalment about 31 days apart)",
}
NOT_FOUND = json.dumps(
    {"error": "No Getnet account was found for this user.", "official_channels": CHANNELS}
)


TICKET_STATUS = {
    "open": "waiting for a person to take it",
    "in_progress": "with a person now",
    "closed": "closed by the person who handled it",
}
MAX_TICKETS = 5
MAX_OPERATOR_MESSAGES = 20
NO_BANK_ACCOUNT = "none registered: deposits cannot be made until one is added"


class NoArgs(BaseModel):
    pass


class SettlementArgs(BaseModel):
    sales_date: date | None = Field(
        description="Day the sales were made, YYYY-MM-DD. Null means yesterday."
    )


class TransactionsArgs(BaseModel):
    days_back: int = Field(description="How many days to look back, 0 (today only) to 30.")
    only_declined: bool = Field(description="True to list only declined sales.")


def brl(cents: int) -> str:
    whole, fraction = divmod(cents, 100)
    return f"R$ {whole:,}".replace(",", ".") + f",{fraction:02d}"


def fee(sale: dict) -> dict:
    """What this sale cost. A declined sale has no fee, which is not the same as a 0% fee."""
    if sale["status"] != "approved":
        return {"fee": None, "fee_percent": None}
    percent = 100 * sale["fee_cents"] / sale["amount_cents"]
    return {"fee": brl(sale["fee_cents"]), "fee_percent": f"{percent:.2f}%".replace(".", ",")}


def receiving_account(customer: dict) -> str:
    account = customer["settlement_account"]
    return f"{customer['settlement_bank']} {account}" if account else NO_BANK_ACCOUNT


def _dump(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


class CustomerTools:
    def __init__(self, pool: AsyncConnectionPool, user_id: str, now: datetime):
        self._pool = pool
        self._user_id = user_id
        self._today = now.date()
        self._time = now.time()
        self._zone = now.tzinfo

    async def _fetch(self, sql: str, **params) -> list[dict]:
        async with self._pool.connection() as conn:
            cursor = await conn.execute(sql, {"user_id": self._user_id, **params})
            return await cursor.fetchall()

    async def _customer(self) -> dict | None:
        rows = await self._fetch("SELECT * FROM customers WHERE user_id = %(user_id)s")
        return rows[0] if rows else None

    async def _sales(self, oldest: int, newest: int) -> list[dict]:
        # Demo sales of "today" whose time has not come yet count as yesterday's.
        rows = await self._fetch(
            "SELECT * FROM (SELECT id, at_time, amount_cents, fee_cents, method, installments,"
            " status, error_code, decline_reason,"
            " days_ago + (days_ago = 0 AND at_time > %(time)s)::int AS days_ago"
            " FROM demo_transactions WHERE user_id = %(user_id)s) AS sales"
            " WHERE days_ago BETWEEN %(newest)s AND %(oldest)s ORDER BY days_ago, at_time",
            oldest=oldest,
            newest=newest,
            time=self._time,
        )
        for row in rows:
            day = self._today - timedelta(days=row["days_ago"])
            row["sold_at"] = datetime.combine(day, row["at_time"])
        return rows

    async def profile(self, _: NoArgs) -> str:
        customer = await self._customer()
        if not customer:
            return NOT_FOUND
        return _dump(
            {
                "name": customer["name"],
                "business": customer["business_name"],
                "account_status": customer["status"],
                "settlement_plan": PLAN_NAMES[customer["settlement_plan"]],
                "receiving_account": receiving_account(customer),
            }
        )

    async def settlement(self, args: SettlementArgs) -> str:
        customer = await self._customer()
        if not customer:
            return NOT_FOUND
        day = args.sales_date or self._today - timedelta(days=1)
        days_ago = (self._today - day).days
        sales = [s for s in await self._sales(days_ago, days_ago) if s["status"] == "approved"]

        def state(when: date) -> str:
            if not customer["settlement_account"]:
                return "cannot be made: no receiving account registered"
            return "date reached" if when <= self._today else "scheduled"

        totals: dict[date, dict] = defaultdict(lambda: {"net": 0, "sales": [], "rules": set()})
        for sale in sales:
            dates = settlement_dates(
                sale["sold_at"], sale["method"], sale["installments"], customer["settlement_plan"]
            )
            net = sale["amount_cents"] - sale["fee_cents"]
            share, remainder = divmod(net, len(dates))
            for i, when in enumerate(dates):
                totals[when]["net"] += share + (remainder if i == 0 else 0)
                label = f"{sale['method']} {brl(sale['amount_cents'])} at {sale['at_time']:%H:%M}"
                if len(dates) > 1:
                    label += f" (instalment {i + 1} of {len(dates)})"
                totals[when]["sales"].append(label)
                totals[when]["rules"].add(
                    settlement_rule(sale["sold_at"], sale["method"], customer["settlement_plan"])
                )
        return _dump(
            {
                "sales_date": day,
                "settlement_plan": PLAN_NAMES[customer["settlement_plan"]],
                "account_status": customer["status"],
                "receiving_account": receiving_account(customer),
                "deposits": [
                    {
                        "date": when,
                        "weekday": f"{when:%A}",
                        "state": state(when),
                        "net_amount": brl(entry["net"]),
                        "sales": entry["sales"],
                        "why_this_date": sorted(entry["rules"]),
                    }
                    for when, entry in sorted(totals.items())
                ],
                "note": None if sales else "No approved sales on this date.",
            }
        )

    async def transactions(self, args: TransactionsArgs) -> str:
        if not await self._customer():
            return NOT_FOUND
        rows = await self._sales(max(0, min(args.days_back, 30)), 0)
        if args.only_declined:
            rows = [r for r in rows if r["status"] == "declined"]
        return _dump(
            [
                {
                    "id": r["id"],
                    "when": f"{r['sold_at']:%Y-%m-%d %H:%M}",
                    "amount": brl(r["amount_cents"]),
                    "method": r["method"],
                    "installments": r["installments"],
                    "status": r["status"],
                    **fee(r),
                    "terminal_error_code": r["error_code"],
                    "decline_reason": r["decline_reason"],
                }
                for r in rows
            ]
        )

    async def terminals(self, _: NoArgs) -> str:
        if not await self._customer():
            return NOT_FOUND
        rows = await self._fetch("SELECT * FROM terminals WHERE user_id = %(user_id)s ORDER BY id")
        return _dump([{k: v for k, v in row.items() if k != "user_id"} for row in rows])

    async def tickets(self, _: NoArgs) -> str:
        """From every conversation of the customer. The summary and the resolution stay out: they
        are notes between operators."""
        tickets = await self._fetch(
            "SELECT protocol, category, status, created_at, closed_at FROM handoffs"
            " WHERE user_id = %(user_id)s ORDER BY created_at DESC LIMIT %(limit)s",
            limit=MAX_TICKETS,
        )
        messages = await self._fetch(
            "SELECT m.protocol, m.created_at, m.text FROM messages m JOIN handoffs h"
            " USING (protocol) WHERE h.user_id = %(user_id)s AND m.author = 'operator'"
            " ORDER BY m.id DESC LIMIT %(limit)s",
            limit=MAX_OPERATOR_MESSAGES,
        )

        def local(when: datetime | None) -> str | None:
            return f"{when.astimezone(self._zone):%A, %Y-%m-%d %H:%M}" if when else None

        return _dump(
            [
                {
                    "protocol": t["protocol"],
                    "subject": t["category"],
                    "status": TICKET_STATUS[t["status"]],
                    "opened_at": local(t["created_at"]),
                    "closed_at": local(t["closed_at"]),
                    "what_the_person_wrote": [
                        {"sent_at": local(m["created_at"]), "text": m["text"]}
                        for m in reversed(messages)
                        if m["protocol"] == t["protocol"]
                    ],
                }
                for t in tickets
            ]
        )

    def tools(self) -> list[Tool]:
        return [
            Tool(
                "get_customer_profile",
                "Account status, settlement plan and (masked) receiving bank account of the "
                "customer who is writing.",
                NoArgs,
                self.profile,
            ),
            Tool(
                "get_settlement_schedule",
                "Exact deposit dates and net amounts for the customer's approved sales of one "
                "day, already counting business days and holidays. Use it for any question about "
                "when money arrives; never calculate dates yourself.",
                SettlementArgs,
                self.settlement,
            ),
            Tool(
                "get_recent_transactions",
                "The customer's recent sales with status, fee charged, decline reason and error "
                "code shown on the terminal. Use it when a sale failed, or when the customer asks "
                "about a sale or about their own fee.",
                TransactionsArgs,
                self.transactions,
            ),
            Tool(
                "get_terminal_status",
                "The customer's card machines: model, online or offline, connection, signal, "
                "battery, last error code and minutes since last contact.",
                NoArgs,
                self.terminals,
            ),
            Tool(
                "get_support_tickets",
                "The customer's latest tickets with human agents, from this and earlier "
                "conversations: protocol, status and what the person wrote to the customer.",
                NoArgs,
                self.tickets,
            ),
        ]
