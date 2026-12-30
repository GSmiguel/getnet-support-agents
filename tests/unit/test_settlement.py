from datetime import date, datetime

import pytest

from app.tools.settlement import is_business_day, settlement_dates, settlement_rule


def dates(when: str, method="credit", installments=1, plan="two_business_days"):
    return settlement_dates(datetime.fromisoformat(when), method, installments, plan)


def test_two_business_days_skips_weekend_and_holiday():
    # Wed 30 Dec 2026 -> Thu 31 Dec, (Fri 1 Jan holiday, weekend), Mon 4 Jan
    assert dates("2026-12-30T10:00") == [date(2027, 1, 4)]


@pytest.mark.parametrize("day", ["2027-02-09", "2027-05-27", "2026-12-25", "2027-01-02"])
def test_carnival_corpus_christi_christmas_and_saturday_are_not_business_days(day):
    assert not is_business_day(date.fromisoformat(day))


def test_same_day_cutoff_is_21h_and_weekends_count():
    assert dates("2026-12-26T21:00", plan="same_day") == [date(2026, 12, 26)]
    assert dates("2026-12-26T21:01", plan="same_day") == [date(2026, 12, 27)]


def test_pix_is_immediate_on_every_plan():
    for plan in ("same_day", "two_business_days", "thirty_days", "standard"):
        assert dates("2026-12-27T23:00", method="pix", plan=plan) == [date(2026, 12, 27)]


def test_only_standard_plan_pays_installments_separately():
    assert len(dates("2026-12-28T10:00", installments=3, plan="standard")) == 3
    assert len(dates("2026-12-28T10:00", installments=3, plan="thirty_days")) == 1


@pytest.mark.parametrize(
    ("plan", "expected"),
    [
        ("same_day", "2026-12-28"),
        ("two_business_days", "2026-12-29"),
        ("thirty_days", "2026-12-29"),
        ("standard", "2026-12-29"),
    ],
)
def test_debit_is_never_slower_on_a_reduced_plan(plan, expected):
    assert dates("2026-12-28T10:00", method="debit", plan=plan) == [date.fromisoformat(expected)]


def test_credit_terms_of_each_plan():
    sale = "2026-12-28T10:00"
    assert dates(sale, plan="two_business_days") == [date(2026, 12, 30)]
    assert dates(sale, plan="thirty_days") == [date(2027, 1, 27)]
    # 31, 62 and 93 days later; 28 Feb is a Sunday.
    assert dates(sale, installments=3, plan="standard") == [
        date(2027, 1, 28),
        date(2027, 3, 1),
        date(2027, 3, 31),
    ]


@pytest.mark.parametrize(
    ("method", "plan", "words"),
    [
        ("pix", "standard", "day of the sale"),
        ("debit", "two_business_days", "1 business day"),
        ("credit", "two_business_days", "2 business days"),
        ("voucher", "thirty_days", "15 days"),
        ("credit", "thirty_days", "30 days"),
        ("credit", "standard", "31 days"),
    ],
)
def test_rule_matches_the_date(method, plan, words):
    assert words in settlement_rule(datetime(2026, 12, 28, 10), method, plan)


def test_voucher_takes_15_days():
    assert dates("2026-12-28T10:00", method="voucher", plan="thirty_days") == [date(2027, 1, 12)]


def test_rule_explains_the_21h_cutoff():
    late = settlement_rule(datetime.fromisoformat("2026-12-28T21:40"), "credit", "same_day")
    on_time = settlement_rule(datetime.fromisoformat("2026-12-28T20:59"), "credit", "same_day")
    assert "after the 21h cutoff" in late
    assert "until 21h" in on_time
