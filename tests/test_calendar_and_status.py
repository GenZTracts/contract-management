from datetime import date

import pytest

from app.calendar_view import build_month, month_key, parse_month, shift_month
from app.contract_status import notice_info, term_progress

TODAY = date(2026, 12, 4)


def test_parse_month_valid_and_invalid():
    assert parse_month("2027-03", TODAY) == (2027, 3)
    for bad in ("", "garbage", "2027-13", "2027-00", "2027", "x-y", "2027-3-1"):
        assert parse_month(bad, TODAY) == (2026, 12)


def test_shift_month_wraps_years():
    assert shift_month(2026, 12, 1) == (2027, 1)
    assert shift_month(2026, 1, -1) == (2025, 12)
    assert month_key(2027, 3) == "2027-03"


def test_build_month_places_contracts_and_marks_today():
    contracts = [
        {"vendor": "A", "end_date": date(2026, 12, 4), "status": "Coming Due"},
        {"vendor": "B", "end_date": date(2026, 12, 4), "status": "Coming Due"},
        {"vendor": "C", "end_date": date(2027, 1, 9), "status": "Active"},
    ]
    month = build_month(2026, 12, contracts, TODAY)
    days = [d for week in month["weeks"] for d in week]
    today_cell = next(d for d in days if d["is_today"])
    assert [c["vendor"] for c in today_cell["contracts"]] == ["A", "B"]
    assert month["total"] == 2
    assert month["title"] == "December 2026"
    assert (month["prev"], month["next"]) == ("2026-11", "2027-01")
    assert all(len(week) == 7 for week in month["weeks"])
    assert len([d for d in days if d["in_month"]]) == 31


@pytest.mark.parametrize(
    ("start", "end", "today", "expected"),
    [
        (date(2026, 1, 1), date(2026, 12, 31), date(2026, 1, 1), 0),
        (date(2026, 1, 1), date(2027, 1, 1), date(2026, 7, 2), 50),
        (date(2026, 1, 1), date(2026, 12, 31), date(2027, 6, 1), 100),
        (date(2026, 6, 1), date(2026, 12, 31), date(2026, 1, 1), 0),
        (date(2026, 1, 1), date(2026, 1, 1), date(2026, 1, 1), 100),
    ],
)
def test_term_progress_is_clamped(start, end, today, expected):
    assert term_progress(start, end, today) == expected


def test_notice_none_unless_auto_renew_with_notice_and_still_live():
    end = date(2027, 1, 31)
    assert notice_info(end, False, 30, TODAY) is None
    assert notice_info(end, True, None, TODAY) is None
    assert notice_info(date(2026, 11, 1), True, 30, TODAY) is None  # already expired


def test_notice_due_soon_today_and_passed():
    # End Jan 3 with 30 days notice: deadline Dec 4, today.
    assert notice_info(date(2027, 1, 3), True, 30, TODAY) == {
        "label": "Notice due today",
        "tone": "due",
    }
    # Deadline Dec 14: ten days away.
    assert notice_info(date(2027, 1, 13), True, 30, TODAY) == {
        "label": "Notice due in 10 days",
        "tone": "due",
    }
    # Deadline was Dec 1.
    assert notice_info(date(2026, 12, 31), True, 30, TODAY) == {
        "label": "Notice window passed",
        "tone": "expired",
    }
    # Deadline is more than 30 days away: no warning yet.
    assert notice_info(date(2027, 6, 30), True, 30, TODAY) is None
