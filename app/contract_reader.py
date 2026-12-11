"""Read the vendor, start date, end date and value out of a contract PDF.

Only text PDFs are read here; a scanned page has no text until OCR is set up. A field
that is not clearly stated is left empty for the person to type: it is never guessed.
"""

import calendar
import io
import re
from datetime import date, timedelta
from decimal import Decimal

import pdfplumber

MAX_PAGES = 50

_MONTHS = {name.lower(): n for n, name in enumerate(calendar.month_name) if name}
_MONTHS.update({name.lower(): n for n, name in enumerate(calendar.month_abbr) if name})
_MONTHS["sept"] = 9
_MONTH = "(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?"
_DATE = (
    rf"(?:{_MONTH} \d{{1,2}}, ?\d{{4}}|\d{{1,2}} {_MONTH},? \d{{4}}"
    r"|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})"
)

_START = (
    r"(?:effective date|commencement date|start date) ?[:\-]? ?",
    r"(?:begins|beginning|commences|commencing|starting|starts) on ",
    r"(?:term runs from|term: from) ",
    r"(?:made|entered into|dated) as of ",
    r"\beffective ",
    r"\bstarting ",
)
_END = (
    r"(?:expiration date|end date|termination date) ?[:\-]? ?",
    r"(?:expires|ends|terminates) on ",
    r"(?:through and including|in force until|in effect until) ",
)

_WORDS = ("one two three four five six seven eight nine ten").split()
_COUNT = r"(\d{1,3}|" + "|".join(_WORDS) + r")(?: \(\d{1,3}\))?"
# Only phrases that describe the first term; renewal periods are worded differently.
_DURATION = (
    r"(?:initial term ?(?:is|of|:)|term of this agreement is|has a term of"
    r"|agreement shall continue for|agreement shall last) "
    rf"{_COUNT}[ -](month|year)s?"
)

# A total, never a monthly or yearly fee.
_VALUE = (
    r"(?:total|totals|aggregate|contract value)\b[^$0-9.]{0,60}?"
    r"(?:\$|USD ?) ?(\d[\d,]*(?:\.\d{1,2})?)"
)


# How a contract names the other party. Letter case matters: names are capitalised.
_VENDOR = (
    r"\bDear (.{2,100}?) team:",
    r"\bContractor (?!will )(.{2,100}?) Address ",
    r"\bWHEREAS ((?:(?!WHEREAS).){2,100}?), \d",
    r"(?i:between) [^.]{0,80}?Hospital(?: \([^)]{0,30}\))? and "
    r"(.{2,100}?)(?=,? \(|, \d|, of )",
)


def pdf_text(data: bytes) -> str:
    """All the text of a PDF as one line. Raises if the file cannot be opened."""
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        pages = [page.extract_text() or "" for page in pdf.pages[:MAX_PAGES]]
    return " ".join(" ".join(pages).split())


def _parse_date(text: str) -> date | None:
    parts = re.findall(r"[A-Za-z]+|\d+", text)
    try:
        if "/" in text:
            month, day, year = map(int, parts)
        elif "-" in text:
            year, month, day = map(int, parts)
        elif parts[0].isdigit():
            day, month, year = int(parts[0]), _MONTHS[parts[1].lower()], int(parts[2])
        else:
            month, day, year = _MONTHS[parts[0].lower()], int(parts[1]), int(parts[2])
        return date(year, month, day)
    except (ValueError, KeyError, IndexError):
        return None


def _first_date(text: str, lead_ins: tuple[str, ...]) -> date | None:
    for lead_in in lead_ins:
        match = re.search(rf"{lead_in}({_DATE})", text, re.IGNORECASE)
        if match and (found := _parse_date(match.group(1))):
            return found
    return None


def _end_from_length(text: str, start: date) -> date | None:
    """The end date when the contract states a length instead of a date."""
    match = re.search(_DURATION, text, re.IGNORECASE)
    if match:
        count, unit = match.group(1).lower(), match.group(2).lower()
        number = int(count) if count.isdigit() else _WORDS.index(count) + 1
        months = start.month - 1 + number * (12 if unit == "year" else 1)
        year, month = start.year + months // 12, months % 12 + 1
        if not 1 <= year <= 9999:
            return None
        day = min(start.day, calendar.monthrange(year, month)[1])
        return date(year, month, day) - timedelta(days=1)
    if re.search(r"fiscal year.{0,80}?june 30", text, re.IGNORECASE):
        return date(start.year + (start.month > 6), 6, 30)
    return None


def read_fields(text: str) -> dict:
    """The vendor (str), start_date, end_date (date) and value (Decimal) found in
    the text. Each one is None when the contract does not clearly state it."""
    vendor = None
    for pattern in _VENDOR:
        if found := re.search(pattern, text):
            vendor = found.group(1).strip()
            break
    start = _first_date(text, _START)
    end = _first_date(text, _END)
    if end is None and start is not None:
        end = _end_from_length(text, start)
    match = re.search(_VALUE, text, re.IGNORECASE)
    value = Decimal(match.group(1).replace(",", "")) if match else None
    if value is not None:
        value = value.quantize(Decimal("0.01"))
    return {"vendor": vendor, "start_date": start, "end_date": end, "value": value}
