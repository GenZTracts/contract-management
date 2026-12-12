"""Read the fields of a contract out of its PDF.

Reads the vendor, contract type, services, department, start and end dates, whether it
renews automatically, the notice period and the value. A text PDF is read directly; a
scanned one is read with OCR (app/ocr.py) and then goes through the same code. A field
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


# The kinds of contract the hospital keeps. The title line of a contract names one.
CONTRACT_TYPES = (
    "equipment lease",
    "staffing agency",
    "software license",
    "maintenance",
    "supplies",
    "consulting",
)
_TYPE_IN_TITLE = re.compile("|".join(CONTRACT_TYPES), re.IGNORECASE)
_TITLE_LENGTH = 70  # the type is named in the first words of the document

# "...will provide the following to the <department> department: <services>."
_SERVICES = re.compile(
    r"following to the (.{2,80}?) department: (.{5,500}?)\.(?= |$)", re.IGNORECASE
)

# Automatic renewal. A "no" is tested first: "no automatic renewal" also contains the
# words "automatic renewal".
_RENEW_NO = re.compile(
    r"no automatic renewal|does not renew automatically|not renew automatically"
    r"|automatic renewal: ?no",
    re.IGNORECASE,
)
_RENEW_YES = re.compile(
    r"automatic renewal: ?yes|automatically extended|renews automatically",
    re.IGNORECASE,
)
# The notice period only counts when it is about stopping a renewal.
_NOTICE = (
    r"give (\d{1,3}) days'? written notice",
    r"notice of termination not less than (\d{1,3}) days",
    r"notice of non-renewal at least (\d{1,3}) days",
    r"(?:not less than|at least) (\d{1,3}) days (?:prior|before)",
)


# A lease between the hospital and another party, as a lawyer writes it:
#   "by and between <A>, a ... (hereinafter called Landlord), and <B>, a ... (hereinafter
#   called Tenant)". The party that is not the hospital is the vendor. A scanned page
#   carries margin line numbers, so a number may sit between words.
OWN_NAMES = ("gifford", "synthetic valley rural hospital")
_N = r"(?:\d{1,3} )?"  # a margin line number
_PARTIES = re.compile(
    rf"by and between {_N}(.{{2,100}}?), (?:a|an) .{{0,300}}?"
    rf"\(hereinafter {_N}called[^)]*\),? and {_N}(.{{2,100}}?), (?:a|an) ",
    re.IGNORECASE,
)
_LEASE_TITLE = re.compile(r"\bthis lease\b", re.IGNORECASE)


def _loose(phrase: str) -> str:
    """A pattern for the words of a phrase, letting a margin line number sit between any
    two of them: "annual rent of" also matches "annual 66 rent of"."""
    return r" (?:\d{1,3} )?".join(re.escape(word) for word in phrase.split())


_PREMISES = re.compile(
    _loose("leases to tenant")
    + r".{0,200}?("
    + _loose("a portion of the real estate located at")
    + r" .{5,300}?)(?:,? \d{1,3})?,? "
    + _loose("as more particularly"),
    re.IGNORECASE,
)
_TERMINATE_NOTICE = re.compile(
    _loose("terminate this lease upon") + r" [^()]{0,40}\((\d{1,3})\) days",
    re.IGNORECASE,
)
# A lease states its rent per year; the total is the rent times the length of the term.
_ANNUAL_RENT = re.compile(
    _loose("annual rent of") + r" .{0,160}?\$ ?(\d[\d,]*(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_LEASE_TERM = re.compile(
    _loose("term of this lease is for a period of")
    + r" (?:\d{1,3} )?\w+ \((\d{1,2})\) (year|month)s?",
    re.IGNORECASE,
)


def read_pdf(data: bytes) -> tuple[str, bool]:
    """(all the text of a PDF as one line, whether it was a scan). A scanned PDF has no
    text layer, so it is read with OCR. Raises if the file cannot be opened."""
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        pages = [page.extract_text() or "" for page in pdf.pages[:MAX_PAGES]]
    text = " ".join(" ".join(pages).split())
    scanned = len(text) < SCANNED_BELOW
    if scanned:
        from app import ocr  # only scanned files need it

        text = ocr.ocr_text(data)
    return text, scanned


def pdf_text(data: bytes) -> str:
    """All the text of a PDF as one line, read with OCR if it is a scan."""
    return read_pdf(data)[0]


SCANNED_BELOW = 30  # fewer characters than this means the PDF is a picture of a page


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


def _sentence(text: str) -> str:
    """The text with a capital first letter, the way it is shown in the form."""
    text = text.strip()
    return text[:1].upper() + text[1:]


def _contract_type(text: str) -> str | None:
    found = _TYPE_IN_TITLE.search(text[:_TITLE_LENGTH])
    return found.group(0).lower() if found else None


def _auto_renew(text: str) -> bool | None:
    if _RENEW_NO.search(text):
        return False
    if _RENEW_YES.search(text):
        return True
    return None


def _notice_days(text: str, auto_renew: bool | None) -> int | None:
    """Days of notice. For a contract that renews, the notice to stop the renewal; for
    any contract, a stated right to end it on so many days' notice."""
    if auto_renew:
        for pattern in _NOTICE:
            if found := re.search(pattern, text, re.IGNORECASE):
                return int(found.group(1))
    if found := _TERMINATE_NOTICE.search(text):
        return int(found.group(1))
    return None


def _other_party(text: str) -> str | None:
    """The vendor of a lease: whichever of the two named parties is not the hospital.
    None if both or neither look like the hospital, so nothing is guessed."""
    found = _PARTIES.search(text)
    if not found:
        return None
    others = [
        name.strip()
        for name in found.groups()
        if not any(own in name.lower() for own in OWN_NAMES)
    ]
    return others[0] if len(others) == 1 else None


def _lease_type(text: str) -> str | None:
    """"lease" when the document opens with "THIS LEASE" (after any fax header)."""
    return "lease" if _LEASE_TITLE.search(text[:600]) else None


def _lease_value(text: str) -> tuple[Decimal | None, str | None]:
    """The total rent (annual rent x length of the term) and how it was worked out."""
    rent, term = _ANNUAL_RENT.search(text), _LEASE_TERM.search(text)
    if not (rent and term):
        return None, None
    annual = Decimal(rent.group(1).replace(",", ""))
    count, unit = int(term.group(1)), term.group(2).lower()
    total = annual * count if unit == "year" else annual * count / 12
    note = f"Worked out as the annual rent of ${annual:,.2f} for {count} {unit}{'s' if count != 1 else ''}."
    return total.quantize(Decimal("0.01")), note


def _premises(text: str) -> str | None:
    found = _PREMISES.search(text)
    if not found:
        return None
    # Drop a margin line number that fell inside the sentence: "of the 22 real estate".
    words = re.sub(r" \d{1,3}(?= [a-z])", "", found.group(1))
    return _sentence("lease of " + words)


def read_fields(text: str) -> dict:
    """What the contract states, each None when it does not clearly say so:
    vendor, contract_type, services, department (the name as written), title (built
    from the vendor and type), start_date, end_date (date), auto_renew (bool),
    notice_period_days (int), value (Decimal) and value_note (how a value that is not
    stated outright was worked out)."""
    vendor = None
    for pattern in _VENDOR:
        if found := re.search(pattern, text):
            vendor = found.group(1).strip()
            break
    vendor = vendor or _other_party(text)
    start = _first_date(text, _START)
    end = _first_date(text, _END)
    if end is None and start is not None:
        end = _end_from_length(text, start)
    match = re.search(_VALUE, text, re.IGNORECASE)
    value, value_note = None, None
    if match:
        value = Decimal(match.group(1).replace(",", "")).quantize(Decimal("0.01"))
    else:
        value, value_note = _lease_value(text)
    contract_type = _contract_type(text) or _lease_type(text)
    covered = _SERVICES.search(text)
    auto_renew = _auto_renew(text)
    return {
        "vendor": vendor,
        "contract_type": contract_type,
        "title": f"{vendor}, {contract_type}" if vendor and contract_type else None,
        "services": _sentence(covered.group(2)) if covered else _premises(text),
        "department": covered.group(1).strip() if covered else None,
        "start_date": start,
        "end_date": end,
        "auto_renew": auto_renew,
        "notice_period_days": _notice_days(text, auto_renew),
        "value": value,
        "value_note": value_note,
    }
