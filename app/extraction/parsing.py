"""Small parsers shared by the field rules: dates, money, numbers and month arithmetic.

Everything here is pure Python with no I/O, so it is easy to test.
"""

import calendar
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

MONTH_NUMBERS = {
    name.lower(): number
    for number in range(1, 13)
    for name in (calendar.month_name[number], calendar.month_abbr[number])
}
MONTH_NUMBERS["sept"] = 9

# Longest names first, so "June" wins over "Jun".
_MONTH = (
    r"(?:"
    + "|".join(sorted((re.escape(m) for m in MONTH_NUMBERS), key=len, reverse=True))
    + r")\.?"
)

# One pattern for every date style the contracts use. It has no named groups so it
# can be embedded in other patterns; parse_date() reads the matched text.
DATE_PATTERN = (
    rf"(?:{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s*\d{{4}}"  # December 1, 2024 / Dec. 1 2024
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:day\s+of\s+)?{_MONTH},?\s+\d{{4}}"  # 1 December 2024
    r"|\d{4}-\d{1,2}-\d{1,2}"  # 2024-12-01
    r"|\d{1,2}/\d{1,2}/\d{4})"  # 12/01/2024 (US order)
)
DATE_RE = re.compile(DATE_PATTERN, re.IGNORECASE)


def parse_date(text: str) -> date | None:
    """A date from one matched date string, or None if it is not a real date."""
    t = text.strip().lower().replace(",", " ").replace(".", " ")
    t = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", t)
    t = t.replace(" day of ", " ")
    parts = t.split()
    try:
        if re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", parts[0]):
            y, m, d = (int(p) for p in parts[0].split("-"))
        elif re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", parts[0]):
            m, d, y = (int(p) for p in parts[0].split("/"))
        elif parts[0] in MONTH_NUMBERS:
            m, d, y = MONTH_NUMBERS[parts[0]], int(parts[1]), int(parts[2])
        else:
            d, m, y = int(parts[0]), MONTH_NUMBERS[parts[1]], int(parts[2])
        if not 1900 <= y <= 2200:
            return None
        return date(y, m, d)
    except (ValueError, KeyError, IndexError):
        return None


MONEY_PATTERN = r"(?:US\$|\$|USD)\s?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{2})?"
MONEY_RE = re.compile(MONEY_PATTERN)


def parse_money(text: str) -> Decimal | None:
    digits = re.sub(r"[^\d.]", "", text.replace("US$", ""))
    try:
        value = Decimal(digits)
    except InvalidOperation:
        return None
    return value if value >= 0 else None


NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "eighteen": 18,
    "twenty-four": 24, "thirty-six": 36, "forty-eight": 48, "sixty": 60,
}
NUMBER_PATTERN = r"(?:\d{1,3}|" + "|".join(sorted(NUMBER_WORDS, key=len, reverse=True)) + r")"


def parse_number(text: str) -> int | None:
    t = text.strip().lower()
    if t.isdigit():
        return int(t)
    return NUMBER_WORDS.get(t)


def add_months(d: date, months: int) -> date:
    """d plus a whole number of months, clamped to the end of a shorter month."""
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def term_end(start: date, months: int) -> date:
    """The last day of a term of `months` months starting on `start`."""
    return add_months(start, months) - timedelta(days=1)


def next_month_day(start: date, month: int, day: int) -> date:
    """The first date on or after `start` that falls on month/day (e.g. June 30)."""
    candidate = date(start.year, month, min(day, calendar.monthrange(start.year, month)[1]))
    if candidate < start:
        y = start.year + 1
        candidate = date(y, month, min(day, calendar.monthrange(y, month)[1]))
    return candidate
