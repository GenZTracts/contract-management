"""Find the contract fields in a contract's text.

Each rule returns a Finding: the value, how sure the rule is, and the words it was
read from (the evidence a reviewer sees). Rules try the clearest wordings first and
fall back to looser ones; a fallback is marked "medium" so the reviewer checks it.
A field no rule can find is left empty and marked "not found": the reviewer types it.

Only the contract body is read for fields. An internal approval page (which lists
approvers and sometimes several departments) is cut off first and used for warnings.
"""

import difflib
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.extraction.parsing import (
    DATE_PATTERN,
    DATE_RE,
    MONEY_PATTERN,
    MONEY_RE,
    MONTH_NUMBERS,
    NUMBER_PATTERN,
    next_month_day,
    parse_date,
    parse_money,
    parse_number,
    term_end,
)

HIGH, MEDIUM, NOT_FOUND = "high", "medium", "not found"

CONTRACT_TYPES = (
    "equipment lease",
    "staffing agency",
    "software license",
    "maintenance",
    "supplies",
    "consulting",
    "other",
)

# Words that mark the hospital's own name, so it is never taken as the counterparty.
HOSPITAL_WORDS = re.compile(r"\b(hospital|medical center|health ?care|clinic)\b", re.I)
DEFAULT_FISCAL_YEAR_END = (6, 30)  # June 30, when the contract does not say


@dataclass
class Finding:
    value: object = None
    confidence: str = NOT_FOUND
    evidence: str = ""


@dataclass
class Fields:
    findings: dict[str, Finding] = field(default_factory=dict)
    department: Finding = field(default_factory=Finding)  # a department name
    warnings: list[str] = field(default_factory=list)


# --- Text preparation -----------------------------------------------------------

_REPLACEMENTS = {
    "“": '"', "”": '"', "‘": "'", "’": "'", "–": "-",
    "—": "-", "ﬁ": "fi", "ﬂ": "fl", " ": " ",
}
APPROVAL_PAGE_RE = re.compile(
    r"(internal\s+)?contract\s+approval\s+record|approval\s+routing\s+(sheet|slip)", re.I
)


def normalize(text: str) -> str:
    """One line of text: quotes and dashes made plain, all whitespace collapsed."""
    for old, new in _REPLACEMENTS.items():
        text = text.replace(old, new)
    return re.sub(r"\s+", " ", text).strip()


def split_body(pages: list[str]) -> tuple[str, str]:
    """(contract body, approval page text). Both normalized."""
    full = normalize(" ".join(pages))
    match = APPROVAL_PAGE_RE.search(full)
    if match is None:
        return full, ""
    return full[: match.start()].strip(), full[match.start():]


def _evidence(text: str, start: int, end: int, pad: int = 40) -> str:
    a, b = max(0, start - pad), min(len(text), end + pad)
    return ("..." if a else "") + text[a:b].strip() + ("..." if b < len(text) else "")


def _sentence(text: str, start: int, end: int) -> str:
    """The sentence (or ;-clause) holding text[start:end]."""
    a = max(text.rfind(". ", 0, start), text.rfind("; ", 0, start))
    a = 0 if a < 0 else a + 2
    ends = [i for i in (text.find(". ", end), text.find("; ", end)) if i >= 0]
    return text[a: min(ends) + 1 if ends else len(text)]


def _first(patterns, text: str):
    """The first match of the first pattern that matches, or None."""
    for pattern in patterns:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            return m
    return None


# --- Counterparty ---------------------------------------------------------------

_PARTY_ROLE = r"(?:Contractor|Vendor|Supplier|Provider|Consultant|Lessor|Licensor|Company|Seller)"
COUNTERPARTY_PATTERNS = [
    # ... and Pinegrove Meridian Corp., of 109 Example Way
    r"\band\s+(?P<n>[A-Z][^()\"]{2,80}?),?\s+of\s+\d",
    # Dear Pinegrove Meridian Corp. team:
    r"\bDear\s+(?P<n>[A-Z][^:]{2,80}?)\s+team\b",
    # header table: Contractor Pinegrove Meridian Corp. Address 109 ...
    rf"\b{_PARTY_ROLE}\s*:?\s+(?P<n>[A-Z][^:]{{2,80}}?)\s+Address\b",
    # and WHEREAS Pinegrove Meridian Corp., 109 Example Way
    r"\bWHEREAS\s+(?P<n>[A-Z][^,;]{2,80}?),\s+\d",
    # Pinegrove Meridian Corp. (the "Contractor")
    rf"(?P<n>[A-Z][\w.,&' -]{{2,80}}?)\s*\(\s*(?:the\s+)?\"?{_PARTY_ROLE}\"?\s*\)",
]
BETWEEN_RE = re.compile(r"\bBetween\s+(?P<a>[^()]{2,80}?)\s+and\s+(?P<b>[A-Z][^()]{2,80}?)\s*\(")
COMPANY_RE = re.compile(
    r"\b([A-Z][\w&'-]+(?:\s+[A-Z][\w&'-]+){0,4}\s+"
    r"(?:Inc\.|Incorporated|LLC|L\.L\.C\.|Corp\.|Corporation|Ltd\.|Limited|LLP|Co\.|Company))"
)


def _clean_name(name: str) -> str:
    return name.strip().strip(",;:").strip()


def _is_hospital(name: str) -> bool:
    return bool(HOSPITAL_WORDS.search(name))


def _after_hospital(name: str) -> str | None:
    """A company name with any leading hospital name cut off, or None if nothing is left.

    Signature blocks put both parties on one line ("... Rural Hospital Acme Labs Inc."),
    so a company-name match can start inside the hospital's name.
    """
    hits = list(HOSPITAL_WORDS.finditer(name))
    rest = name[hits[-1].end():].strip() if hits else name
    return rest if len(rest.split()) >= 2 else None


def find_counterparty(body: str, approval: str) -> Finding:
    for pattern in COUNTERPARTY_PATTERNS:
        for m in re.finditer(pattern, body):
            name = _clean_name(m.group("n"))
            if name and not _is_hospital(name):
                return Finding(name, HIGH, _evidence(body, m.start(), m.end()))
    for m in BETWEEN_RE.finditer(body):
        for key in ("b", "a"):
            name = _clean_name(m.group(key))
            if not _is_hospital(name):
                return Finding(name, HIGH, _evidence(body, m.start(), m.end()))
    m = re.search(r"\bContract:\s*(?P<n>[A-Z].{2,80}?)(?=\s+(?:Role|Name|Initiator)\b|$)", approval)
    if m and not _is_hospital(m.group("n")):
        return Finding(_clean_name(m.group("n")), MEDIUM, _evidence(approval, m.start(), m.end()))
    names = [n for n in (_after_hospital(n) for n in COMPANY_RE.findall(body)) if n]
    if names:
        best = max(set(names), key=names.count)
        i = body.find(best)
        return Finding(best, MEDIUM, _evidence(body, i, i + len(best)))
    return Finding()


# --- Contract type and services ---------------------------------------------------

_TYPE_KEYWORDS = [
    ("software license", r"\bsoftware\b|\blicen[cs]e\b|\bsubscription\b"),
    ("equipment lease", r"\blease\b|\blessor\b|\brental\b"),
    ("staffing agency", r"\bstaffing\b|\bnurses?\b|\blocum\b|\btemporary\b|\bplacement\b"),
    ("maintenance", r"\bmaintenance\b|\brepair\b|\bservicing\b|\binspection\b|\bservice plan\b"),
    ("supplies", r"\bsuppl(?:y|ies)\b|\bconsumables?\b|\bdisposable\b"),
    ("consulting", r"\bconsult\w*\b|\badvisory\b|\bassessment\b"),
]


def find_contract_type(body: str, services: str | None) -> Finding:
    heading = body[:160]
    for name in CONTRACT_TYPES[:-1]:
        i = heading.lower().find(name)
        if i >= 0:
            return Finding(name, HIGH, _evidence(heading, i, i + len(name)))
    for source, confidence in ((heading, MEDIUM), (services or "", MEDIUM)):
        for name, pattern in _TYPE_KEYWORDS:
            m = re.search(pattern, source, re.IGNORECASE)
            if m:
                return Finding(name, confidence, _evidence(source, m.start(), m.end()))
    return Finding("other", MEDIUM, "No contract type named in the document.")


SERVICES_PATTERNS = [
    r"will\s+provide\s+the\s+following\s+to\s+the\s+.{3,60}?\s+department\s*:\s*(?P<s>.+?)\.(?:\s|$)",
    r"\b(?:Scope\s+of\s+(?:Work|Services)|Description\s+of\s+Services)\s*[:.]?\s*(?P<s>[^.]{10,500})\.",
    r"\bwill\s+provide\s+(?P<s>[^.]{10,500})\.",
]


def find_services(body: str) -> Finding:
    m = _first(SERVICES_PATTERNS[:1], body)
    confidence = HIGH
    if m is None:
        m, confidence = _first(SERVICES_PATTERNS[1:], body), MEDIUM
    if m is None:
        return Finding()
    text = m.group("s").strip(" :;")
    text = text[0].upper() + text[1:]
    return Finding(text[:500], confidence, _evidence(body, m.start(), m.end(), pad=0))


# --- Department -------------------------------------------------------------------

DEPARTMENT_PATTERNS = [
    r"to\s+the\s+(?P<d>.{3,60}?)\s+department\b",
    r"\bfor\s+its\s+(?P<d>.{3,60}?)\s+department\b",
    r"\bDepartment\s*:?\s+(?P<d>[A-Z][\w&' -]{2,60}?)(?=\s+(?:Effective|Address|Contractor|Hospital)\b)",
]


def _match_department(candidate: str, known: list[str]) -> str | None:
    lowered = {k.lower(): k for k in known}
    hit = difflib.get_close_matches(candidate.lower().strip(), lowered, n=1, cutoff=0.8)
    return lowered[hit[0]] if hit else None


def find_department(body: str, known: list[str]) -> Finding:
    for pattern in DEPARTMENT_PATTERNS:
        for m in re.finditer(pattern, body, re.IGNORECASE):
            name = _match_department(m.group("d"), known)
            if name:
                return Finding(name, HIGH, _evidence(body, m.start(), m.end()))
    counts = {k: body.lower().count(k.lower()) for k in known}
    counts = {k: n for k, n in counts.items() if n}
    if counts:
        best = max(counts, key=counts.get)
        i = body.lower().find(best.lower())
        return Finding(best, MEDIUM, _evidence(body, i, i + len(best)))
    return Finding()


# --- Dates and term ---------------------------------------------------------------

D = rf"(?P<date>{DATE_PATTERN})"
START_PATTERNS = [
    rf"\bmade\s+(?:and\s+entered\s+into\s+)?as\s+of\s+{D}",
    rf"\beffective\s+date\s*(?:is|of|:|-)?\s*{D}",
    rf"\beffective\s+(?:as\s+of\s+|on\s+)?{D}",
    rf"\b(?:starting|beginning|commencing)\s+(?:on\s+)?{D}",
    rf"\bbegins\s+on\s+{D}",
    rf"\b(?:runs\s+)?from\s+{D}",
    rf"\bstart\s+date\s*:?\s*{D}",
]
END_PATTERNS = [
    rf"\bexpires?\s+on\s+{D}",
    rf"\bthrough\s+(?:and\s+including\s+)?{D}",
    rf"\buntil\s+{D}",
    rf"\b(?:ends|terminates)\s+on\s+{D}",
    rf"\b(?:end|expiration|termination)\s+date\s*:?\s*{D}",
]
TERM_RE = re.compile(
    rf"\b(?:term|continue|last|duration)\b[^.$]{{0,60}}?\b(?P<n>{NUMBER_PATTERN})"
    r"(?:\s*\((?P<digits>\d{1,3})\))?\s+(?P<unit>month|year)s?\b",
    re.IGNORECASE,
)
_RENEWAL_WORDS = re.compile(r"renew|extend|extension|successive", re.IGNORECASE)


def _dates_from(patterns, body: str) -> list[tuple[date, re.Match]]:
    out = []
    for pattern in patterns:
        for m in re.finditer(pattern, body, re.IGNORECASE):
            d = parse_date(m.group("date"))
            if d:
                out.append((d, m))
    return out


def find_start_date(body: str) -> tuple[Finding, list[str]]:
    found = _dates_from(START_PATTERNS, body)
    warnings = []
    if found:
        d, m = found[0]
        if len({x for x, _ in found}) > 1:
            others = ", ".join(sorted({x.isoformat() for x, _ in found} - {d.isoformat()}))
            warnings.append(f"The document also mentions other possible start dates: {others}.")
        return Finding(d, HIGH, _evidence(body, m.start(), m.end())), warnings
    for m in DATE_RE.finditer(body):  # first date not in a signature line
        if re.search(r"signed|dated|date:\s*$", body[max(0, m.start() - 12): m.start()], re.I):
            continue
        d = parse_date(m.group(0))
        if d:
            return Finding(d, MEDIUM, _evidence(body, m.start(), m.end())), warnings
    return Finding(), warnings


def _term_months(body: str) -> tuple[int, re.Match] | None:
    for m in TERM_RE.finditer(body):
        if _RENEWAL_WORDS.search(_sentence(body, m.start(), m.end())):
            continue
        n = int(m.group("digits")) if m.group("digits") else parse_number(m.group("n"))
        if not n:
            continue
        return (n * 12 if m.group("unit").lower() == "year" else n), m
    return None


def _fiscal_year_end(body: str) -> tuple[int, int] | None:
    m = re.search(r"fiscal\s+years?\b(?P<rest>.{0,80})", body, re.IGNORECASE)
    if m is None:
        return None
    md = re.search(r"(?P<month>[A-Za-z]{3,9})\.?\s+(?P<day>\d{1,2})\b", m.group("rest"))
    if md and md.group("month").lower() in MONTH_NUMBERS:
        return MONTH_NUMBERS[md.group("month").lower()], int(md.group("day"))
    return DEFAULT_FISCAL_YEAR_END


def find_end_date(body: str, start: date | None) -> tuple[Finding, list[str]]:
    found = [(d, m) for d, m in _dates_from(END_PATTERNS, body) if start is None or d > start]
    if found:
        d, m = found[0]
        return Finding(d, HIGH, _evidence(body, m.start(), m.end())), []
    if start is None:
        return Finding(), ["The end date could not be worked out because the start date is missing."]
    term = _term_months(body)
    if term:
        months, m = term
        end = term_end(start, months)
        why = f"Calculated: {months} months from {start.isoformat()}. "
        return Finding(end, HIGH, why + _evidence(body, m.start(), m.end())), []
    fye = _fiscal_year_end(body)
    if fye:
        end = next_month_day(start, *fye)
        m = re.search(r"fiscal\s+year", body, re.IGNORECASE)
        why = f"Calculated: end of the fiscal year ending {end.isoformat()}. "
        return Finding(end, MEDIUM, why + _evidence(body, m.start(), m.end())), []
    return Finding(), []


# --- Renewal and notice ------------------------------------------------------------

NO_RENEWAL = re.compile(
    r"does\s+not\s+(?:automatically\s+)?renew|no\s+automatic\s+renewal|automatic\s+renewal\s*:\s*no"
    r"|will\s+not\s+(?:be\s+)?(?:automatically\s+)?renew|shall\s+not\s+(?:automatically\s+)?renew",
    re.IGNORECASE,
)
YES_RENEWAL = re.compile(
    r"renews?\s+automatically|automatically\s+(?:renew|renewed|extended)|automatic\s+renewal\s*:\s*yes"
    r"|auto-?renew",
    re.IGNORECASE,
)
# 60 days / 60-day / sixty (60) days
NOTICE_DAYS_RE = re.compile(r"\(?\b(?P<n>\d{1,3})\)?[\s-]*days?\b", re.IGNORECASE)


def find_auto_renew(body: str) -> Finding:
    m = NO_RENEWAL.search(body)
    if m:
        return Finding(False, HIGH, _evidence(body, m.start(), m.end()))
    m = YES_RENEWAL.search(body)
    if m:
        return Finding(True, HIGH, _evidence(body, m.start(), m.end()))
    return Finding()


def find_notice_days(body: str, auto_renew: bool | None) -> Finding:
    if auto_renew is False:
        return Finding(None, HIGH, "Not needed: the contract does not renew automatically.")
    for m in NOTICE_DAYS_RE.finditer(body):
        context = _sentence(body, m.start(), m.end())
        if re.search(r"notice", context, re.I) and re.search(
            r"renew|terminat|expir|extend", context, re.I
        ):
            return Finding(int(m.group("n")), HIGH, _evidence(body, m.start(), m.end()))
    return Finding()


# --- Value -------------------------------------------------------------------------

TOTAL_KEYWORDS = re.compile(r"\btotals?\b|\baggregate\b|\bcontract\s+value\b", re.IGNORECASE)
PERIODIC_RE = re.compile(
    rf"(?P<m>{MONEY_PATTERN})\s*(?:per\s+|each\s+|a\s+)(?P<unit>month|year|annum)"
    rf"|(?P<unit2>monthly|annual|yearly)\s+(?:fee|charge|rent|payment)\s*(?:of|:|is)?\s*(?P<m2>{MONEY_PATTERN})",
    re.IGNORECASE,
)


def find_value(body: str, start: date | None, end: date | None) -> tuple[Finding, list[str]]:
    totals = []
    for k in TOTAL_KEYWORDS.finditer(body):
        m = MONEY_RE.search(body, k.end(), k.end() + 120)
        if m:
            totals.append((parse_money(m.group(0)), k, m))
    if totals:
        value, k, m = totals[0]
        warnings = []
        if len({t[0] for t in totals}) > 1:
            warnings.append("The document mentions more than one total amount. Check the value.")
        return Finding(value, HIGH, _evidence(body, k.start(), m.end())), warnings
    p = PERIODIC_RE.search(body)
    if p and start and end:
        amount = parse_money(p.group("m") or p.group("m2"))
        unit = (p.group("unit") or p.group("unit2")).lower()
        months = (end.year - start.year) * 12 + end.month - start.month + 1
        total = amount * months if unit in ("month", "monthly") else amount * Decimal(months) / 12
        total = total.quantize(Decimal("0.01"))
        why = f"Calculated: {amount} per {unit.rstrip('ly') or unit} over {months} months. "
        return Finding(total, MEDIUM, why + _evidence(body, p.start(), p.end())), [
            "No total value is stated; it was calculated from a periodic fee. Check it."
        ]
    amounts = [(parse_money(m.group(0)), m) for m in MONEY_RE.finditer(body)]
    if amounts:
        value, m = max(amounts, key=lambda a: a[0])
        return Finding(value, MEDIUM, _evidence(body, m.start(), m.end())), [
            "The value is the largest amount in the document. Check it."
        ]
    return Finding(), []


# --- All fields --------------------------------------------------------------------


def extract_fields(pages: list[str], departments: list[str]) -> Fields:
    """Every field from the pages of one contract. `departments` are the known names."""
    body, approval = split_body(pages)
    out = Fields()
    f = out.findings

    f["counterparty"] = find_counterparty(body, approval)
    f["services"] = find_services(body)
    f["contract_type"] = find_contract_type(body, f["services"].value)
    f["start_date"], w_start = find_start_date(body)
    f["end_date"], w_end = find_end_date(body, f["start_date"].value)
    f["auto_renew"] = find_auto_renew(body)
    f["notice_period_days"] = find_notice_days(body, f["auto_renew"].value)
    f["value"], w_value = find_value(body, f["start_date"].value, f["end_date"].value)
    out.department = find_department(body, departments)
    out.warnings += w_start + w_end + w_value

    if f["counterparty"].value and f["contract_type"].value:
        f["title"] = Finding(
            f"{f['counterparty'].value}, {f['contract_type'].value}",
            f["counterparty"].confidence,
            "Made from the counterparty and contract type.",
        )
    else:
        f["title"] = Finding()

    start, end = f["start_date"].value, f["end_date"].value
    if start and end and end < start:
        out.warnings.append("The end date is before the start date.")
    covered = re.search(r"Departments\s+covered\s*:\s*(?P<d>[^.]{3,200}?)(?:\s+Status\b|$)", approval)
    if covered and "," in covered.group("d"):
        out.warnings.append(
            f"The approval page lists several departments ({covered.group('d').strip()}). "
            "The department was taken from the contract itself."
        )
    core = ("counterparty", "services", "start_date", "end_date", "auto_renew", "value")
    missing = sum(1 for name in core if f[name].value is None)
    if len(body) < 200 or missing >= 4:
        out.warnings.append(
            "Most fields could not be read. The PDF may be handwritten or a poor scan; "
            "fill in the fields from the PDF."
        )
    return out
