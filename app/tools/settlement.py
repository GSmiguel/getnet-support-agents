"""When does the money arrive? Pure date arithmetic, never left to the LLM.

Reduced plans follow Getnet's published rules (get-ajuda/receba-ja/plano-de-recebimento-reduzido):
same day for sales until 21h, 2 business days, or 30 days. ASSUMPTIONS for this demo, not published
there: debit under the "standard" and "thirty_days" plans settles in 1 business day; a same-day sale
after 21h settles the next day; standard credit settles 31 days after the sale per instalment.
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
    if plan == "two_business_days":
        return [add_business_days(day, 2)]
    if method == "debit":
        return [add_business_days(day, 1)]
    if method == "voucher":
        return [next_business_day(day + timedelta(days=VOUCHER_DAYS))]
    if plan == "thirty_days":
        return [next_business_day(day + timedelta(days=30))]
    return [next_business_day(day + timedelta(days=31 * n)) for n in range(1, installments + 1)]
