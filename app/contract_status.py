"""Expiry status for a contract, based only on its end date.

Expired: ended before today. Coming Due: ends from today through one month
ahead. Active: ends later than that. A contract is in exactly one status.
"""

import calendar
from datetime import date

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
