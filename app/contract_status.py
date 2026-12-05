"""Expiry status for a contract, based only on its end date.

Expired: ended before today. Coming Due: ends from today through one month
ahead. Active: ends later than that. A contract is in exactly one status.
"""

import calendar
from datetime import date, timedelta

EXPIRED = "Expired"
COMING_DUE = "Coming Due"
ACTIVE = "Active"


def one_month_after(day: date) -> date:
    month = day.month % 12 + 1
    year = day.year + (1 if day.month == 12 else 0)
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last_day))


def classify(end_date: date, today: date) -> str:
    if end_date < today:
        return EXPIRED
    if end_date <= one_month_after(today):
        return COMING_DUE
    return ACTIVE


def _days(n: int) -> str:
    return f"{n:,} day" + ("" if n == 1 else "s")


def days_label(end_date: date, today: date) -> str:
    """How long until the contract ends, or how long ago it ended."""
    delta = (end_date - today).days
    if delta < 0:
        return f"Expired {_days(-delta)} ago"
    if delta == 0:
        return "Ends today"
    return f"Expires in {_days(delta)}"


NOTICE_WARNING_DAYS = 30


def term_progress(start_date: date, end_date: date, today: date) -> int:
    """Percent of the contract term that has passed, from 0 to 100."""
    total = (end_date - start_date).days
    if total <= 0:
        return 100
    elapsed = (today - start_date).days
    return max(0, min(100, round(elapsed / total * 100)))


def notice_info(
    end_date: date, auto_renew: bool, notice_days: int | None, today: date
) -> dict | None:
    """Warn about the notice deadline of an auto-renewing contract that is still live.

    The deadline is the end date minus the notice period. Returns None when there
    is nothing to warn about.
    """
    if not auto_renew or notice_days is None or end_date < today:
        return None
    left = (end_date - timedelta(days=notice_days) - today).days
    if left < 0:
        return {"label": "Notice window passed", "tone": "expired"}
    if left == 0:
        return {"label": "Notice due today", "tone": "due"}
    if left <= NOTICE_WARNING_DAYS:
        return {"label": f"Notice due in {_days(left)}", "tone": "due"}
    return None
