"""When does the money arrive? Pure date arithmetic, never left to the LLM.

Reduced plans follow Getnet's published rules (get-ajuda/receba-ja/plano-de-recebimento-reduzido):
same day for sales until 21h, 2 business days, or 30 days, for credit and voucher. The rules do not
mention debit there; the Get Tap page gives 1 business day for prepaid debit next to 2 for credit.
ASSUMPTIONS for this demo: debit settles in 1 business day on every plan except same-day, which pays
it like the other sales; a same-day sale after 21h settles the next day; standard credit settles 31
days after the sale per instalment.
"""

from datetime import date, datetime, time, timedelta
from functools import lru_cache

import holidays
from dateutil.easter import easter

SAME_DAY_CUTOFF = time(21, 0)
VOUCHER_DAYS = 15


@lru_cache
def _bank_holidays(year: int) -> frozenset[date]:
    sunday = easter(year)
    movable = {sunday + timedelta(days=d) for d in (-48, -47, -2, 60)}
    return frozenset(movable | set(holidays.Brazil(years=year)))


def is_business_day(day: date) -> bool:
    return day.weekday() < 5 and day not in _bank_holidays(day.year)


def next_business_day(day: date) -> date:
    while not is_business_day(day):
        day += timedelta(days=1)
    return day


def add_business_days(day: date, count: int) -> date:
    for _ in range(count):
        day = next_business_day(day + timedelta(days=1))
    return day


def settlement_dates(sold_at: datetime, method: str, installments: int, plan: str) -> list[date]:
    """One date per deposit. Only the standard plan pays instalments separately."""
    day = sold_at.date()
    if method == "pix":
        return [day]
    if plan == "same_day":
        return [day if sold_at.time() <= SAME_DAY_CUTOFF else day + timedelta(days=1)]
    if method == "debit":  # a reduced plan never makes debit slower
        return [add_business_days(day, 1)]
    if plan == "two_business_days":
        return [add_business_days(day, 2)]
    if method == "voucher":
        return [next_business_day(day + timedelta(days=VOUCHER_DAYS))]
    if plan == "thirty_days":
        return [next_business_day(day + timedelta(days=30))]
    return [next_business_day(day + timedelta(days=31 * n)) for n in range(1, installments + 1)]


def settlement_rule(sold_at: datetime, method: str, plan: str) -> str:
    """Why the dates above are what they are, in words the agent can pass on."""
    if method == "pix":
        return "Pix is paid on the day of the sale"
    if plan == "same_day":
        if sold_at.time() <= SAME_DAY_CUTOFF:
            return "same-day plan: sale made until 21h, paid the same day"
        return "same-day plan: sale made after the 21h cutoff, paid the next day"
    if method == "debit":
        return "debit is paid 1 business day after the sale"
    if plan == "two_business_days":
        return "paid 2 business days after the sale, skipping weekends and bank holidays"
    if method == "voucher":
        return f"voucher is paid {VOUCHER_DAYS} days after the sale, moved to a business day"
    if plan == "thirty_days":
        return "paid 30 days after the sale, moved to a business day"
    return "one deposit per instalment, 31 days apart, each moved to a business day"
