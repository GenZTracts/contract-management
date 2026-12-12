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
_DAY = r"\d{1,2}(?:st|nd|rd|th)?"
_YEAR = r"(?:\d{1,3} )?\d{4}"  # a scanned page may have a margin line number before the year
_DATE = (
    rf"(?:{_MONTH} {_DAY},? ?{_YEAR}"  # March 5, 2024   March 5th, 2024
    rf"|(?:the )?{_DAY}(?: day)?(?: of)? {_MONTH},? ?{_YEAR}"  # 5 March 2024   the 5th day of March, 2024
    r"|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})"
)

# What comes just before the date that begins the contract.
_START = (
    r"(?:effective date|commencement date|start date|(?:lease )?commencement) ?(?:is |shall be )?(?:as of )?[:\-]? ?",
    r"(?:begins|beginning|commences|commencing|starting|starts|commence|begin) on ",
    r"(?:term runs from|term: from) ",
    r"(?:made|entered into|made and entered into|dated|executed) (?:as of|on|this) ",
    r"\bdated:? ",
    r"\beffective:? (?:as of |on )?",
    r"\bstarting ",
    r"\bfrom ",  # last: "TERM 24 months from January 1, 2026"
)
# What comes just before the date that ends it.
_END = (
    r"(?:expiration|expiry|end|termination) ?(?:date)? ?[:\-]? ?",
    r"(?:expires|ends|terminates|expiring|terminating|ending):? (?:on )?",
    r"(?:completed|complete|finished|concluded) by ",
    r"(?:extended|renewed) (?:through|until|to) ",
    r"(?:shall |will )?(?:expire|end|terminate) on ",
    r"(?:through and including|in force until|in effect until) ",
    r"(?:remains|remain|continues|continue|is|shall remain|shall continue) in (?:effect|force) (?:through|until|to) ",
)

_UNITS = (
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen"
).split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_WORDS = _UNITS + _TENS  # kept for the patterns that list the words
_NUMBER_WORD = rf"(?:(?:{'|'.join(_TENS)})(?:[- ](?:{'|'.join(_UNITS[:9])}))?|{'|'.join(reversed(_UNITS))})"
_COUNT = rf"(\d{{1,3}}|{_NUMBER_WORD})(?: \(\d{{1,3}}\))?"
# How long the first term is. Renewal periods are worded differently.
_DURATION = (
    r"(?:initial term|term of this (?:agreement|lease|contract)|lease term|(?<!renewal )(?<!extended )(?<!additional )\bterm|runs|has a term of"
    r"|agreement shall (?:continue|last)|(?:for|over) a (?:term|period) of"
    rf")(?: is| shall be| will be| of| for|:)? (?:a (?:period|term) of )?{_COUNT}[ -](month|year)s?"
)

# An amount of money: $81,600.00   USD 81,600   81,600 dollars
_AMOUNT = (
    r"(?:(?:\$ ?|USD ?)(?P<amount1>\d[\d,]*(?:\.\d{1,2})?)"
    r"|(?P<amount2>\d[\d,]*(?:\.\d{1,2})?) (?:dollars|USD)\b)"
)
# A total, never a monthly or yearly fee.
_VALUE_RE = re.compile(
    r"(?:total|totals|aggregate|contract value|contract price|purchase price|not to exceed"
    rf"|grand total)\b[^$0-9.]{{0,60}}?{_AMOUNT}",
    re.IGNORECASE,
)
_FOR = (
    r"[^.$]{0,40}?\b(?:for|over)(?: each of| the next)? "
    rf"(?P<count>\d{{1,3}}|{_NUMBER_WORD})(?: \(\d{{1,3}}\))?"
)
# A price per month or per year, and for how long: "$2,500 per month for 24 months".
_RATE_RE = re.compile(
    rf"{_AMOUNT} (?:per|a|each|every) (?P<unit>month|year)\b{_FOR} (?:month|year)s",
    re.IGNORECASE,
)
# "The annual fee is $9,000 for each of 3 years."
_ANNUAL_FEE_RE = re.compile(
    rf"(?:annual|yearly) (?:fee|rent|price|payment|charge) (?:is|of) {_AMOUNT}{_FOR} (?P<unit>year)s",
    re.IGNORECASE,
)


# How a contract names the other party. Letter case matters: names are capitalised.
_VENDOR = (
    r"\bDear (.{2,100}?) team:",
    r"\bContractor (?!will )(.{2,100}?) Address ",
    r"\bWHEREAS ((?:(?!WHEREAS).){2,100}?), \d",
    r"(?i:between) [^.]{0,80}?Hospital(?: \([^)]{0,30}\))? and "
    r"(.{2,100}?)(?=,? \(|, \d|, of )",
)


# The kinds of contract the hospital keeps, and the words a title uses for each.
CONTRACT_TYPES = (
    "equipment lease",
    "staffing agency",
    "software license",
    "maintenance",
    "supplies",
    "consulting",
)
_TYPE_WORDS = (
    ("equipment lease", r"equipment lease"),
    ("staffing agency", r"staffing"),
    ("software license", r"software licen[sc]e"),
    ("maintenance", r"maintenance"),
    ("supplies", r"suppl(?:ies|y)"),
    ("consulting", r"consult\w*"),
)
_TITLE_LENGTH = 70  # the type is named in the first words of the document

# "...will provide the following to the <department> department: <services>."
_SERVICES = re.compile(
    r"following to the (.{2,80}?) department: (.{5,500}?)\.(?= |$)", re.IGNORECASE
)

# Automatic renewal. A "no" is tested first: "no automatic renewal" also contains the
# words "automatic renewal". Renewal only by amendment, or only if the other side chooses
# (an option to extend), is not automatic.
_RENEW_NO = re.compile(
    r"no automatic renewal|(?:does|do|shall|will) not (?:renew )?automatically(?: renew)?"
    r"|not (?:be )?(?:renew|extend)(?:ed)? automatically|automatic renewal: ?no|no auto-?renew"
    r"|auto(?:matic)?(?:ally)?[- ]?renew(?:al|s)?:? ?(?:no|none)\b"
    r"|(?:any )?renewal (?:requires|must be|is by|only by) (?:a )?(?:written )?(?:amendment|agreement|mutual)"
    r"|(?:may|can) be renewed only"
    r"|(?:no|not) (?:subject to )?(?:renewal|auto-?renewal)(?: clause)?\b"
    r"|may be renewed only (?:by|with)",
    re.IGNORECASE,
)
_RENEW_YES = re.compile(
    r"automatic renewal: ?yes|automatically (?:be )?extended|renews? automatically"
    r"|automatically (?:renews?|continues?)|(?:shall|will) automatically (?:renew|continue)"
    r"|auto(?:matic)?[- ]?renew(?:al|s)?(?::? ?yes)?\b|evergreen"
    r"|(?:will|shall|may)? ?renews? for (?:successive |additional |consecutive )?[^.]{0,50}?(?:year|month|term|period)s?\b[^.]{0,80}?unless"
    r"|successive [^.]{0,40}?(?:year|month|term|period)s?\b[^.]{0,80}?unless",
    re.IGNORECASE,
)
_RENEW_OPTION = re.compile(
    r"(?:tenant|lessee|hospital|customer|licensee)\s+(?:may|shall have the (?:right|option) to)\s+"
    r"(?:extend|renew)|option to (?:extend|renew)|(?:extended|renewal) terms? at (?:the )?"
    r"(?:option|election) of",
    re.IGNORECASE,
)
# A number of days: "60", "sixty (60)" or "60 (sixty)".
_DAYS = r"(?:[a-z-]+ )?\(?(\d{1,3})\)?"
# The notice period only counts when it is about stopping a renewal.
_NOTICE = (
    r"give (\d{1,3}) days'? written notice",
    rf"gives? {_DAYS} days'? (?:prior )?(?:written )?notice",
    r"notice of termination not less than (\d{1,3}) days",
    r"notice of non-renewal at least (\d{1,3}) days",
    rf"notice of non-?renewal[^.]{{0,40}}?{_DAYS} days",
    rf"(?:not less than|at least|no later than|no fewer than) {_DAYS} days'? (?:prior|before|in advance)",
    rf"{_DAYS} days'? (?:prior |advance )?(?:written )?notice of non-?renewal",
    rf"notice[^.]{{0,60}}?(?:not less than|at least) {_DAYS} days",
    rf"(?:terminated|cancell?ed|cancel) (?:by [^.]{{0,40}}?)?(?:with|on|upon|by giving) {_DAYS} days'? (?:written |prior )?notice",
    rf"(?:terminated|cancell?ed) {_DAYS} days (?:prior|before)",
    rf"{_DAYS} days'? (?:written )?notice\b",  # last: "renews automatically - 45 days notice"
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
    text = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", text)  # 5th -> 5
    text = re.sub(r"(?i)\b(?:the|day|of)\b", " ", text)
    text = re.sub(r"(?<=\D) \d{1,3} (?=\d{4}\b)", " ", text)  # a margin number before the year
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


_RANGE = re.compile(
    rf"({_DATE}) ?(?:through(?: and including)?|to|until|and ending on|\u2013|\u2014|-) ?({_DATE})",
    re.IGNORECASE,
)


def _first_date(text: str, lead_ins: tuple[str, ...]) -> date | None:
    for lead_in in lead_ins:
        match = re.search(rf"{lead_in}({_DATE})", text, re.IGNORECASE)
        if match and (found := _parse_date(match.group(1))):
            return found
    return None


# --- Naming the other party in any style of agreement -----------------------------------
# A company name is capitalised words that end at a company suffix ("Inc.", "LLC"); a
# name with no suffix is taken as up to five capitalised words.
_WORD = r"[A-Z][A-Za-z0-9&'\u2019.\-]*"
_SUFFIX = r"(?:Inc|INC|LLC|L\.L\.C|Corp|Corporation|Co|Company|Ltd|LLP|PLLC|P\.C|LP)"
_NAME = rf"(?:(?:{_WORD}(?: &)?,? ){{0,6}}?{_SUFFIX}\.?(?![A-Za-z])|{_WORD}(?: {_WORD}){{0,4}})"
_ROLES = (
    "Vendor|Supplier|Contractor|Licensor|Lessor|Landlord|Consultant|Provider|Seller|Company"
    "|Service Provider|Agency|Manufacturer"
)
_QUOTE = "[\"\u201c\u201d']"
_PARTY_PATTERNS = (
    # "Vendor: Brightwater Systems LLC."
    re.compile(rf"\b(?:{_ROLES})\s*:\s*({_NAME})"),
    # 'Brightwater Systems LLC, a Texas corporation ("Vendor")'  /  '... ("Contractor")'
    re.compile(
        rf"({_NAME})(?:,? (?:a|an) [^()]{{0,100}}?)? \((?:hereinafter )?(?:called |referred to as )?"
        rf"(?:the )?{_QUOTE}?(?:{_ROLES}){_QUOTE}?\)"
    ),
    # "its supplier, Brightwater Systems LLC"
    re.compile(rf"(?i:\b(?:its|their|the) (?:{_ROLES})),? ({_NAME})"),
    # "Brightwater Systems LLC will provide ..." (a letter from the vendor)
    re.compile(rf"({_NAME}) (?:will|shall|agrees to|is pleased to) (?:provide|perform|supply|deliver|furnish)"),
    # "PARTIES Hospital / Brightwater Systems LLC"
    re.compile(rf"(?i:\bparties\b):? ?({_NAME}) ?(?:/|&|-) ?({_NAME})"),
    # "between Brightwater Systems LLC (the "Vendor") and the Hospital"  /  "between the
    # Hospital and Brightwater Systems LLC"
    re.compile(rf"(?i:\bbetween) (?:\d{{1,3}} )?({_NAME})(?: \([^)]{{0,40}}\))? and (?:\d{{1,3}} )?({_NAME})"),
    # 'Brightwater Systems LLC as lessor'  /  'engages ...'  /  'will pay Brightwater ...'
    re.compile(rf"({_NAME})(?: \([^)]{{0,40}}\))? as (?:the )?(?:(?i:{_ROLES}))\b"),
    re.compile(rf"(?i:\b(?:engages|retains|hires|will pay|shall pay|pays|paid to|payable to)) ({_NAME})"),
)
# These next ones are looser, so they only count when the other name is the hospital:
#   "Hospital and Brightwater Systems LLC"   "Hospital / Brightwater"   "Hospital - Brightwater"
_HOSP = r"(?:[A-Z][A-Za-z]* ){0,4}(?:Hospital|Medical Center|Health System|Clinic)"
_BESIDE_HOSPITAL = (
    re.compile(rf"{_HOSP}(?: \([^)]{{0,40}}\))?[^.;]{{0,100}}?(?: and | with | / | & |\s[\u2014\u2013-]\s)({_NAME})"),
    re.compile(rf"({_NAME})(?: \([^)]{{0,40}}\))?(?:,? (?:a|an) [^()]{{0,80}}?)?(?: and | with | / | & |\s[\u2014\u2013-]\s)(?:the )?{_HOSP}"),
)
_HOSPITAL_NAME = re.compile(r"\b(?:hospital|medical center|health system|clinic)\b", re.IGNORECASE)


def _is_hospital(name: str) -> bool:
    return bool(_HOSPITAL_NAME.search(name)) or any(own in name.lower() for own in OWN_NAMES)


_FORM_WORDS = frozenset(
    "contract agreement department approval internal exhibit schedule section article services"
    " party parties hospital customer client effective term date".split()
)


def _looks_like_a_company(name: str) -> bool:
    """At least two words, and not a heading such as "Contract Approval"."""
    words = name.split()
    return len(words) >= 2 and words[0].lower() not in _FORM_WORDS


def _is_role_word(name: str) -> bool:
    """"The Contractor", "Vendor": a way of referring to a party, not a company name."""
    return bool(re.search(rf"(?i)(?:^|\s)(?:the )?(?:{_ROLES})$", name.strip()))


def _clean_party(name: str) -> str:
    """The company name without the words that describe it ("..., a Texas corporation")."""
    name = re.split(r",? (?:a|an) [a-z]", name, maxsplit=1)[0]
    name = re.sub(r"\.{2,}$", ".", name.strip(" ,;:"))
    return re.sub(r"\b(LLC|LLP|PLLC|LP)\.$", r"\1", name)  # that full stop ends the sentence


def _party_in_any_style(text: str) -> str | None:
    """The one party named in the text that is not the hospital. None if there is no such
    party, or if two different ones come up first, so nothing is guessed."""
    for pattern in _PARTY_PATTERNS + _BESIDE_HOSPITAL:
        for found in pattern.finditer(text[:3000]):
            others = [
                _clean_party(n)
                for n in found.groups()
                if n and not _is_hospital(n) and not _is_role_word(n) and _looks_like_a_company(n)
            ]
            if len(set(others)) == 1:
                return others[0]
    return None



def _end_from_length(text: str, start: date) -> date | None:
    """The end date when the contract states a length instead of a date."""
    match = re.search(_DURATION, text, re.IGNORECASE)
    if match:
        count, unit = match.group(1).lower(), match.group(2).lower()
        number = _number(count)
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


_AFTER_TITLE = re.compile(
    r"\b(?:This|THIS|Vendor|Supplier|Contractor|Customer|between|BETWEEN|made|dated|effective|WHEREAS|Dear)\b"
)


def _contract_type(text: str) -> str | None:
    """The type named in the title: the first words, up to where the body begins (so a
    company called "Brightwater Staffing" is not taken for a staffing contract)."""
    title = text[:_TITLE_LENGTH]
    body = _AFTER_TITLE.search(title)
    if body and body.start() > 0:
        title = title[: body.start()]
    for name, words in _TYPE_WORDS:
        if re.search(rf"\b{words}", title, re.IGNORECASE):
            return name
    return None


def _auto_renew(text: str) -> bool | None:
    if _RENEW_NO.search(text):
        return False
    if _RENEW_YES.search(text):
        return True
    if _RENEW_OPTION.search(text):
        return False  # the contract can be extended, but only if someone chooses to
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


_UNIT_AFTER = re.compile(
    r"(?:days?|months?|years?|weeks?|hours?|percent|%|dollars?|units?|pages?|annually|per)\b",
    re.IGNORECASE,
)


def strip_margin_numbers(text: str) -> str:
    """Remove the line numbers a scanned page carries in its margin.

    They are small whole numbers that count up (43 44 45 ...) with a few words between,
    so they are found as the longest such run. A number that is part of a figure is never
    taken for one: "30 days" keeps its 30 (unless another number comes just before it,
    as in "30 12 days"), and so does a run shorter than five numbers."""
    words = text.split()
    spots, keep = [], set()
    for i, w in enumerate(words):
        if not (w.isdigit() and len(w) <= 3) or (i and words[i - 1] in ("$", "Section", "Article", "No.", "#")):
            continue
        spots.append(i)
        followed_by_unit = i + 1 < len(words) and _UNIT_AFTER.match(words[i + 1])
        if followed_by_unit and not (i and re.fullmatch(r"[\d,.$]+", words[i - 1])):
            keep.add(i)  # "within 30 days": a figure of the contract, not a line number
    best, back = {}, {}
    for j, pj in enumerate(spots):
        best[j], back[j] = 1, None
        for i in range(max(0, j - 12), j):
            step, gap = int(words[pj]) - int(words[spots[i]]), pj - spots[i]
            if 1 <= step <= 4 and 3 <= gap <= 60 and best[i] + 1 > best[j]:
                best[j], back[j] = best[i] + 1, i
    if not best:
        return text
    end = max(best, key=best.get)
    if best[end] < 5:
        return text
    drop = set()
    while end is not None:
        if spots[end] not in keep:
            drop.add(spots[end])
        end = back[end]
    return " ".join(w for i, w in enumerate(words) if i not in drop)


def _number(text: str) -> int:
    """A count written as digits or as words ("three", "thirty-six")."""
    text = text.lower().strip()
    if text.isdigit():
        return int(text)
    total = 0
    for word in re.split(r"[- ]", text):
        total += _UNITS.index(word) + 1 if word in _UNITS else (_TENS.index(word) + 2) * 10
    return total


def _money(match: re.Match) -> Decimal:
    """The amount of money in a match of _AMOUNT (whichever way it was written)."""
    digits = match.group("amount1") or match.group("amount2")
    return Decimal(digits.replace(",", "")).quantize(Decimal("0.01"))


# Phrases that give the whole price outright, without the word "total".
_FIXED_RES = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rf"\b(?:fixed|flat)(?: total)?(?: fee| price| amount)?:?(?: of)? {_AMOUNT}",
        rf"\b(?:for|at) an? (?:total )?(?:price|fee|cost|amount) of[^$0-9.]{{0,50}}?{_AMOUNT}",
        rf"{_AMOUNT} (?:in total|in the aggregate|in all)\b",
    )
)
# A rent or fee per month or per year, to be multiplied by the length of the term.
_MONTHLY_RES = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rf"\bmonthly (?:rent|fee|payment|charge|price)s?(?: is| of)? ?[:\-]? ?{_AMOUNT}",
        rf"{_AMOUNT} (?:per|a|each|every) month\b",
    )
)
_YEARLY_RES = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rf"\b(?:annual|yearly|base) (?:\w+ )?(?:rent|fee|payment|charge|price)s?(?: is| of)? ?[:\-]? ?{_AMOUNT}",
        rf"{_AMOUNT} (?:per|a|each|every) year\b",
    )
)


def _term_months(text: str, start: date | None, end: date | None) -> int | None:
    """How many months the first term lasts: as stated, or from its start and end dates."""
    if found := re.search(_DURATION, text, re.IGNORECASE):
        return _number(found.group(1)) * (12 if found.group(2).lower() == "year" else 1)
    if start and end and end > start:
        return round(((end - start).days + 1) / 30.4375)
    return None


def _find_value(
    text: str, start: date | None = None, end: date | None = None
) -> tuple[Decimal | None, str | None]:
    """The total value and, when it was worked out, how. A stated total comes first; then
    a price per month or per year and how long it is paid; then a fixed price; and last a
    monthly or yearly rent multiplied by the length of the term."""
    if found := _VALUE_RE.search(text):
        return _money(found), None
    for pattern in (_RATE_RE, _ANNUAL_FEE_RE):
        if found := pattern.search(text):
            rate, unit = _money(found), found.group("unit").lower()
            count = _number(found.group("count"))
            note = f"Worked out as ${rate:,.2f} per {unit} for {count} {unit}{'s' if count != 1 else ''}."
            return (rate * count).quantize(Decimal("0.01")), note
    for pattern in _FIXED_RES:
        if found := pattern.search(text):
            return _money(found), None
    months = _term_months(text, start, end)
    if months:
        for patterns, per_year in ((_MONTHLY_RES, 12), (_YEARLY_RES, 1)):
            for pattern in patterns:
                if found := pattern.search(text):
                    rate = _money(found)
                    total = (rate * months * per_year / 12).quantize(Decimal("0.01"))
                    unit = "month" if per_year == 12 else "year"
                    note = f"Worked out as ${rate:,.2f} per {unit} over the {months}-month term."
                    return total, note
    return None, None


def read_fields(text: str) -> dict:
    """What the contract states, each None when it does not clearly say so:
    vendor, contract_type, services, department (the name as written), title (built
    from the vendor and type), start_date, end_date (date), auto_renew (bool),
    notice_period_days (int), value (Decimal) and value_note (how a value that is not
    stated outright was worked out)."""
    text = strip_margin_numbers(text)
    vendor = _party_in_any_style(text) or _other_party(text)
    if vendor is None:  # the wordings of our sample contracts
        for pattern in _VENDOR:
            if found := re.search(pattern, text):
                name = _clean_party(found.group(1))
                if not _is_hospital(name) and not _is_role_word(name):
                    vendor = name
                    break
    start = _first_date(text, _START)
    end = _first_date(text, _END)
    if (start is None or end is None) and (span := _RANGE.search(text)):
        first, last = _parse_date(span.group(1)), _parse_date(span.group(2))
        if first and last and first < last:
            start, end = start or first, end or last
    if end is None and start is not None:
        end = _end_from_length(text, start)
    value, value_note = _find_value(text, start, end)
    if value is None:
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
