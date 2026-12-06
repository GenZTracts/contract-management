from datetime import date
from decimal import Decimal

import pytest

from app.extraction.parsing import (
    DATE_RE,
    add_months,
    next_month_day,
    parse_date,
    parse_money,
    parse_number,
    term_end,
)


@pytest.mark.parametrize(
    "text",
    [
        "December 1, 2024",
        "December 1 2024",
        "December 1,2024",
        "Dec 1, 2024",
        "Dec. 1, 2024",
        "1 December 2024",
        "1st December 2024",
        "1st day of December, 2024",
        "2024-12-01",
        "12/01/2024",
        "Sept 1, 2024".replace("Sept 1", "Dec 1"),
    ],
)
def test_every_date_style_parses_to_the_same_date(text):
    match = DATE_RE.search(f"effective {text} and more")

    assert match is not None
    assert parse_date(match.group(0)) == date(2024, 12, 1)


def test_september_abbreviation_sept():
    assert parse_date("Sept 30, 2025") == date(2025, 9, 30)


@pytest.mark.parametrize("text", ["February 30, 2025", "2025-13-01", "13/45/2025", "June 1, 1066"])
def test_impossible_dates_are_none(text):
    assert parse_date(text) is None


@pytest.mark.parametrize(
    "text, expected",
    [
        ("$81,600.00", Decimal("81600.00")),
        ("USD 1,250,000", Decimal("1250000")),
        ("$72,000", Decimal("72000")),
        ("$950", Decimal("950")),
        ("US$ 12.50", Decimal("12.50")),
    ],
)
def test_money(text, expected):
    assert parse_money(text) == expected


@pytest.mark.parametrize("text, n", [("24", 24), ("two", 2), ("Three", 3), ("twelve", 12), ("lots", None)])
def test_numbers_in_digits_and_words(text, n):
    assert parse_number(text) == n


def test_term_end_is_the_day_before_the_anniversary():
    assert term_end(date(2024, 12, 1), 24) == date(2026, 11, 30)
    assert term_end(date(2023, 3, 1), 36) == date(2026, 2, 28)


def test_add_months_clamps_to_short_months():
    assert add_months(date(2025, 1, 31), 1) == date(2025, 2, 28)
    assert add_months(date(2028, 1, 31), 1) == date(2028, 2, 29)  # leap year


def test_fiscal_year_end_is_the_next_june_30_on_or_after_the_start():
    assert next_month_day(date(2026, 7, 1), 6, 30) == date(2027, 6, 30)
    assert next_month_day(date(2026, 3, 1), 6, 30) == date(2026, 6, 30)
    assert next_month_day(date(2026, 6, 30), 6, 30) == date(2026, 6, 30)
