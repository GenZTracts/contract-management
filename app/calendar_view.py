"""Month grid for the contract calendar. Pure functions, no database access."""

import calendar
from datetime import date

from app.dashboard import STATUS_TONE


def parse_month(text: str, today: date) -> tuple[int, int]:
    """Read 'YYYY-MM'. Anything invalid falls back to the current month."""
    try:
        year_text, month_text = text.split("-")
        year, month = int(year_text), int(month_text)
        date(year, month, 1)
    except (ValueError, AttributeError):
        return today.year, today.month
    return year, month


def shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def month_key(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


def build_month(year: int, month: int, contracts: list[dict], today: date) -> dict:
    """Weeks of days (Sunday first), with the contracts that end on each day."""
    ending: dict[date, list[dict]] = {}
    for c in contracts:
        if c["end_date"].year == year and c["end_date"].month == month:
            ending.setdefault(c["end_date"], []).append(
                {"vendor": c["vendor"], "tone": STATUS_TONE[c["status"]]}
            )
    weeks = []
    for week in calendar.Calendar(firstweekday=6).monthdatescalendar(year, month):
        weeks.append(
            [
                {
                    "day": d.day,
                    "in_month": d.month == month,
                    "is_today": d == today,
                    "contracts": ending.get(d, []),
                }
                for d in week
            ]
        )
    prev_year, prev_month = shift_month(year, month, -1)
    next_year, next_month = shift_month(year, month, 1)
    return {
        "title": f"{calendar.month_name[month]} {year}",
        "weeks": weeks,
        "weekdays": ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"],
        "prev": month_key(prev_year, prev_month),
        "next": month_key(next_year, next_month),
        "total": sum(len(v) for v in ending.values()),
    }
