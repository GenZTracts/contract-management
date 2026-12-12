"""Read the fields of a contract out of its PDF.

Reads the vendor, contract type, services, department, start and end dates, whether it
renews automatically, the notice period and the value. A text PDF is read directly; a
scanned one is read with OCR (app/ocr.py) and then goes through the same code. A field
that is not clearly stated is left empty for the person to type: it is never guessed.
"""

import calendar
from difflib import SequenceMatcher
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
_WEEKDAY = r"(?:(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day,? )?"
_DATE = (
    rf"(?:{_WEEKDAY}{_MONTH} {_DAY},? ?{_YEAR}"  # March 5, 2024   March 5th, 2024
    rf"|(?:the )?{_WEEKDAY}{_DAY}(?: day)?(?: of)? {_MONTH},? ?{_YEAR}"  # 5 March 2024   the 5th day of March, 2024
    r"|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})"
)

# What comes just before the date that begins the contract.
_START = (
    r"(?:takes|take|taking|comes|came) (?:into )?effect (?:on|as of) ",
    r"(?:effective date|commencement date|start date|(?:lease )?commencement) ?(?:is |shall be )?(?:as of )?[:\-]? ?",
    r"(?:subscription|lease|rental|contract|service|coverage|license|order|agreement|term) (?:start|begin)s?(?: date)?:? ?(?:on )?",
    r"(?:begin(?:s|ning)?|commenc(?:es|ing)|start(?:s|ing)?) (?:on |as of )?",
    r"(?:term runs from|term: from) ",
    r"(?:made|entered into|made and entered into|dated|executed)(?: as of| on| this)? ",
    r"\beffective:? (?:as of |on )?",
    r"\bdated:? ",
    r"\bstarting ",
    r"\bfrom ",  # last: "TERM 24 months from January 1, 2026"
)
# What comes just before the date that ends it.
_END = (
    r"(?:expiration|expiry|end|termination) ?(?:date)? ?[:\-]? ?",
    r"(?:expires|ends|terminates|expiring|terminating|ending):? (?:on )?",
    r"(?:completed|complete|finished|concluded) by ",
    r"(?:until|till) ",
    r"(?:rental|lease|term|period|subscription|contract|service|coverage|license|order) to ",
    r"(?:no later than|not later than|substantially complete by|completion date:?) ",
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
    r"(?:initial term|term of this (?:agreement|lease|contract)|lease term|(?<!renewal )(?<!extended )(?<!additional )\bterm[.:]?|runs|has a term of"
    r"|lasts|agreement shall (?:continue|last)|(?:for|over) a (?:term|period) of"
    rf")(?: is| shall be| will be| of| for|:)? (?:a (?:period|term) of )?{_COUNT}[ -](month|year)s?"
)

# An amount of money: $81,600.00   USD 81,600   81,600 dollars
_AMOUNT = (
    r"(?:(?:US\$ ?|\$ ?|USD ?)(?P<amount1>\d[\d,]*(?:\.\d{1,2})?)"
    r"|(?P<amount2>\d[\d,]*(?:\.\d{1,2})?) (?:dollars|USD)\b)"
)
# A total, never a monthly or yearly fee.
_VALUE_RE = re.compile(
    r"(?:total|totals|aggregate|contract value|contract price|purchase price|not to exceed"
    rf"|grand total)\b[^$0-9.]{{0,60}}?{_AMOUNT}",
    re.IGNORECASE,
)
# "$500,000 total", "$96,000 in total"
_TOTAL_AFTER_RE = re.compile(rf"{_AMOUNT} (?:total|in total|for the (?:full |entire )?(?:term|period))\b", re.IGNORECASE)
# An amount near these words is a limit or a charge, not the price of the contract.
_NOT_THE_PRICE = re.compile(
    r"insurance|liability|per occurrence|aggregate limit|coverage|indemnif|late fee|late payment|penalt"
    r"|interest|deductible|damages|limited to",
    re.IGNORECASE,
)
_BARE_FEE_RE = re.compile(
    rf"\b(?:fee|fees|price|compensation|cost|charge|amount)s?(?: is| of| will be| shall be)?:? ?{_AMOUNT}"
    r"(?![\d,])(?! ?(?:per|/|an? |each|every|monthly|annually|yearly|hourly))",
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
    ("equipment lease", r"equipment lease|lease of (?:\w+ )?equipment|equipment rental|rental of (?:\w+ )?equipment"),
    ("staffing agency", r"staffing"),
    ("software license", r"software (?:licen[sc]e|subscription|as a service)|saas\b"),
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
    r"no automatic renewal|not (?:be )?automatically (?:renew|extend)(?:ed|s)?|(?:does|do|shall|will) not (?:renew )?automatically(?: renew)?"
    r"|not (?:be )?(?:renew|extend)(?:ed)? automatically|automatic renewal: ?no|no auto-?renew"
    r"|auto(?:matic)?(?:ally)?[- ]?renew(?:al|s)?:? ?(?:no|none)\b"
    r"|renewal by (?:mutual |written )*(?:agreement|amendment)|extension must be (?:agreed|mutually)"
    r"|by new (?:order|agreement) only|only by (?:a )?new (?:order|agreement)|\bno renewal"
    r"|(?:any )?renewal (?:requires|must be|is by|only by) (?:a )?(?:written )?(?:amendment|agreement|mutual)"
    r"|(?:may|can) be renewed only"
    r"|(?:no|not) (?:subject to )?(?:renewal|auto-?renewal)(?: clause)?\b"
    r"|may be renewed only (?:by|with)",
    re.IGNORECASE,
)
_RENEW_YES = re.compile(
    r"automatic renewal: ?yes|renewal:? automatic|automatic (?:[\w-]+ )?renewals?"
    r"|renews? (?:from )?year[- ]to[- ]year|renews? (?:annually|yearly|each year)"
    r"|(?:will|shall) renew (?:again )?unless|unless [^.]{0,120}?(?:shall|will) (?:renew|continue|be extended)|automatically (?:be )?extended|renews? automatically"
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
_DAYS = rf"(?:(?:[a-z]+[- ]){{0,4}}\((\d{{1,3}})\)|(\d{{1,3}})|({_NUMBER_WORD}))"
# The notice period only counts when it is about stopping a renewal.
_NOTICE = (
    rf"notice(?: of (?:cancell?ation|termination|non-?renewal))?:? {_DAYS} days",  # "Cancellation notice 45 days"
    rf"notice is given {_DAYS} days",
    rf"given {_DAYS} days'? (?:before|prior)",
    rf"{_DAYS} months'? (?:prior |advance |written )*notice",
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


def _drop_page_furniture(pages: list[list[str]]) -> list[str]:
    """The lines of all pages, without what is printed on every page: a footer such as
    "Confidential - Form CS-14 Rev. 06/2019  Page 2", a running header, a page number."""
    seen: dict[str, int] = {}
    for lines in pages:
        for key in {re.sub(r"\d+", "#", line.strip().lower()) for line in lines if line.strip()}:
            seen[key] = seen.get(key, 0) + 1
    kept: list[str] = []
    for lines in pages:
        for line in lines:
            key = re.sub(r"\d+", "#", line.strip().lower())
            repeated = len(pages) > 1 and seen.get(key, 0) >= 2
            if repeated or re.fullmatch(r"(?:page )?# ?(?:of #)?", key):
                continue
            kept.append(line.strip())
    return kept


def read_pdf(data: bytes) -> tuple[str, bool]:
    """(all the text of a PDF, one line of the page per line, and whether it was a scan).
    A scanned PDF has no text layer, so it is read with OCR. Raises if the file cannot
    be opened. Lines repeated on every page (headers, footers) are left out."""
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        pages = [(page.extract_text() or "").splitlines() for page in pdf.pages[:MAX_PAGES]]
    text = "\n".join(_drop_page_furniture(pages))
    scanned = len(" ".join(text.split())) < SCANNED_BELOW
    if scanned:
        from app import ocr  # only scanned files need it

        pages = [page.splitlines() for page in ocr.ocr_text(data).split("\f")]
        text = "\n".join(_drop_page_furniture(pages))
    return text, scanned


def pdf_text(data: bytes) -> str:
    """All the text of a PDF as one line, read with OCR if it is a scan."""
    return " ".join(read_pdf(data)[0].split())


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


# A date written near these words belongs to some other document, not to this contract.
_SENTENCE_END = r"(?<=[a-z0-9)])(?<!\bno)(?<!\bnos)(?<!\binc)(?<!\bco)(?<!\bcorp)(?<!\bltd)(?<!\bst)\. (?=[A-Z])"
_OTHER_DOCUMENT = re.compile(
    r"price list|catalog|schedule|exhibit|memo|statement|supersede|prior agreement|previous|original|amend|proposal|letter of intent|published|last updated"
    r"|revised|version|\bquote\b|\binvoice\b|\bresolution\b|\bpolicy\b|\bterms of service\b|\bbaa\b",
    re.IGNORECASE,
)


_RANGE_BETWEEN = re.compile(rf"\bbetween ({_DATE}) and ({_DATE})", re.IGNORECASE)
# "from January 5 through March 27, 2026": the first date has no year of its own.
_RANGE_SHORT = re.compile(
    rf"\bfrom ({_MONTH} {_DAY}) ?(?:through|to|until|-|\u2013) ?({_DATE})", re.IGNORECASE
)


def _range_in(text: str) -> tuple[date, date] | None:
    """The first and last date of a stated period: "X through Y", "between X and Y"."""
    for pattern in (_RANGE, _RANGE_BETWEEN):
        if span := pattern.search(text):
            first, last = _parse_date(span.group(1)), _parse_date(span.group(2))
            if first and last and first < last:
                return first, last
    if span := _RANGE_SHORT.search(text):
        last = _parse_date(span.group(2))
        first = last and _parse_date(f"{span.group(1)}, {last.year}")
        if first and last:
            first = first.replace(year=last.year - 1) if first > last else first
            return first, last
    return None


def _first_date(text: str, lead_ins: tuple[str, ...]) -> date | None:
    for lead_in in lead_ins:
        for match in re.finditer(rf"{lead_in}({_DATE})", text, re.IGNORECASE):
            before = re.split(_SENTENCE_END, text[max(0, match.start() - 70) : match.start()], flags=re.IGNORECASE)[-1]
            if _OTHER_DOCUMENT.search(before):
                continue
            if found := _parse_date(match.group(1)):
                return found
    return None


# --- Naming the other party in any style of agreement -----------------------------------
# A company name is capitalised words that end at a company suffix ("Inc.", "LLC"); a
# name with no suffix is taken as up to five capitalised words.
_WORD = r"[A-Z][A-Za-z0-9&'\u2019.\-]*"
_SUFFIX = r"(?:Inc|INC|LLC|L\.L\.C|Corp|Corporation|Co|Company|Ltd|LLP|PLLC|P\.C|P\.A|PC|PA|PLC|LP|LLLP)"
_WORD_NO_STOP = r"[A-Z][A-Za-z0-9&'\u2019\-]*"  # a word that does not end a sentence
_NAME = rf"(?:(?:{_WORD}(?: &)?,? ){{0,6}}?{_SUFFIX}\.?(?![A-Za-z])|{_WORD_NO_STOP}(?: (?:&|and|of) {_WORD_NO_STOP}| {_WORD_NO_STOP}){{0,4}})"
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
        rf"(?i:the )?{_QUOTE}?(?:{_ROLES}){_QUOTE}?\)"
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


def _like(word: str, other: str) -> bool:
    return SequenceMatcher(None, word, other).ratio() >= 0.7


def _is_hospital(name: str) -> bool:
    if _HOSPITAL_NAME.search(name) or any(own in name.lower() for own in OWN_NAMES):
        return True
    # A scan can misread the hospital's name ("Sibi Valley Rural"): two of its words are enough.
    words = name.lower().split()
    return any(
        sum(any(_like(w, o) for w in words) for o in set(own.split()) if len(o) > 4) >= 2
        for own in OWN_NAMES
    )


_FORM_ID = re.compile(r"\bForm\b|\bRev\b|\d")  # "Form CS-14 Rev.": a footer, not a company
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
    words = name.split()
    while len(words) > 2 and (
        (words[0].isupper() and words[0].lower() in _TITLE_WORDS)
        or words[0].lower() in _LEADING_ROLE_WORDS
    ):
        words.pop(0)  # "CONSULTING AGREEMENT Fenwick & Larch LLP": the title is not the name
    name = " ".join(words)
    words = name.split()
    while len(words) > 2 and words[-1] in _NOT_A_NAME_END:
        words.pop()
    name = " ".join(words)
    name = re.split(r",? (?:a|an) [a-z]", name, maxsplit=1)[0]
    name = re.sub(r"\.{2,}$", ".", name.strip(" ,;:"))
    return re.sub(r"\b(LLC|LLP|PLLC|LP)\.$", r"\1", name)  # that full stop ends the sentence


_NOT_A_NAME_END = frozenset(
    "This The That These Those Each Either Both Any All Independent Licensed Authorized Our We Under Pricing"
    " Payment Term Terms Fees Total Effective Scope Notices Hospital Buyer Seller Lessee Lessor Client Customer".split()
)
_LEADING_ROLE_WORDS = frozenset(
    "dear between lessor lessee landlord tenant vendor supplier seller buyer provider contractor consultant licensor licensee agency".split()
)
_TITLE_WORDS = frozenset(
    "agreement contract contracts services service lease license licence supply maintenance consulting staffing"
    " software equipment order form master professional and for of the amendment tenens locum purchase rental"
    " renewal addendum engagement letter terms standard subscription support managed medical agency".split()
)
_LABELS = re.compile(
    r"^(?:vendor|supplier|lessor|licensor|seller|provider|service provider|contractor|consultant|agency"
    r"|rental company|landlord|manufacturer|company|counterparty)(?: name)?:? (.{3,80})$",
    re.IGNORECASE,
)


_NEXT_LABEL = r"\s+(?=(?:Lessee|Tenant|Buyer|Client|Customer|Licensee|Purchaser|Hospital|Address|Phone|Date)\b)"


def _party_on_a_label(lines: list[str]) -> str | None:
    """A line that is a label and a name: "Provider Kingfisher Transcription Services"."""
    for line in lines[:60]:
        found = _LABELS.match(line)
        if not found:
            continue
        name = _clean_party(re.split(_NEXT_LABEL, found.group(1), maxsplit=1)[0])
        words = name.split()
        if (
            2 <= len(words) <= 6
            and all(w[:1].isupper() for w in words if w not in ("&", "of", "and"))
            and not _is_hospital(name)
            and not _is_role_word(name)
        ):
            return name
    return None


_SUFFIX_WORDS = frozenset("Inc INC LLC Corp Co Ltd LLP PLLC PC LP".split())
_SENTENCE_START_WORDS = frozenset("this the each either under in on for at by if all any no".split())


def _subject_party(text: str) -> str | None:
    """The company that is the subject of a sentence about the hospital: "Brightwater
    Staffing LLC will supply nurses to Synthetic Valley Rural Hospital". Only a name
    that is followed by a verb, in a sentence that names the hospital."""
    pattern = re.compile(
        rf"(?:^|(?<=[.:;] )|(?<=\) )|(?<=\d{{4}}, ))({_NAME})(?:,? (?:a|an) [^.,]{{0,80}}?,|,[^,.]{{1,80}},|(?: \([^)]{{1,50}}\))+)?"
        rf"(?:,? (?:will|shall|agrees to|hereby|is to|has agreed to|is pleased to))? [a-z]+"
    )
    seen = set()
    for found in pattern.finditer(text[:2500]):
        name = _clean_party(found.group(1))
        if (
            name in seen
            or _is_hospital(name)
            or _is_role_word(name)
            or not _looks_like_a_company(name)
            or _FORM_ID.search(name)
            or name.split()[0].lower() in _SENTENCE_START_WORDS
            or any(w.endswith(".") and w.rstrip(".") not in _SUFFIX_WORDS and len(w) > 2 for w in name.split()[:-1])
            or any(w.lower() in ("will", "shall", "provides", "agrees", "may") for w in name.split())
        ):
            continue
        sentence = text[found.end() : found.end() + 260]
        sentence = re.split(r"(?<![A-Z][a-z])(?<!\b[A-Z])\. (?=[A-Z])", sentence)[0]
        if re.search(r"hospital|medical center|\bclient\b|\bcustomer\b", sentence, re.IGNORECASE):
            seen.add(name)
    return next(iter(seen)) if len(seen) == 1 else None


def _vendor_text(lines: list[str]) -> str:
    """The text the vendor is looked for in: without the title line, and in ordinary
    capitals when the whole contract is typed in capital letters."""
    if lines and len(lines[0].split()) <= 10 and "." not in lines[0] and re.search(
        r"agreement|contract|lease|order|letter|form|licen[sc]e|amendment|renewal", lines[0], re.IGNORECASE
    ):
        lines = lines[1:]
    text = " ".join(lines)
    letters = [ch for ch in text[:1500] if ch.isalpha()]
    if letters and sum(ch.isupper() for ch in letters) > 0.7 * len(letters):
        text = re.sub(
            r"[A-Z][A-Z'&.\-]*",
            lambda m: m.group(0) if m.group(0).rstrip(".") in ("LLC", "LLP", "LP", "PC", "PA", "PLLC", "II", "III")
            else m.group(0).capitalize(),
            text,
        )
        text = re.sub(r"\b(Inc|Corp|Co|Ltd)\b", r"\1", text)
    return text


def _party_in_any_style(text: str) -> str | None:
    """The one party named in the text that is not the hospital. None if there is no such
    party, or if two different ones come up first, so nothing is guessed."""
    for pattern in _PARTY_PATTERNS + _BESIDE_HOSPITAL:
        for found in pattern.finditer(text[:3000]):
            others = [
                name
                for name in (_clean_party(n) for n in found.groups() if n)
                if not _is_hospital(name)
                and not _is_role_word(name)
                and _looks_like_a_company(name)
                and not _FORM_ID.search(name)
            ]
            if len(set(others)) == 1:
                return others[0]
    return None



_NOT_YET = r"\b(?<!\d )(?<!\) )"  # a margin number right before a count: "(24) 9 months"
_LENGTH_PHRASES = (
    rf"\bfor (?:a |an )?(?:period of )?{_NOT_YET}{_COUNT}[ -](month|year)s?\b",  # for two years / for a one-year term
    rf"\b{_NOT_YET}{_COUNT}[ -](month|year)s? (?:term|period)\b",  # a 24-month term
    rf"{_NOT_YET}{_COUNT}[ -](month|year)s? (?:from|after) (?:the )?(?:effective date|commencement date"
    r"|date of (?:this agreement|signing)|date above|start date)",  # thirty-six months from the Effective Date
)
_RENEWAL_WORDS = re.compile(
    r"renew|extend|successive|additional|subsequent|per (?:month|year)|monthly|annual|\bpay|paid|surviv|confiden"
    r"|retain|record|warrant|insur|\bafter\b|following|statute|limitation|\beach\b",
    re.IGNORECASE,
)


def _stated_length(text: str):
    """(count, unit) of the first term, else None."""
    if match := re.search(_DURATION, text, re.IGNORECASE):
        return match.group(1).lower(), match.group(2).lower()
    for phrase in _LENGTH_PHRASES:
        for match in re.finditer(phrase, text, re.IGNORECASE):
            if not _RENEWAL_WORDS.search(text[max(0, match.start() - 50) : match.end()]):
                return match.group(1).lower(), match.group(2).lower()
    return None


def _end_from_length(text: str, start: date) -> date | None:
    """The end date when the contract states a length instead of a date."""
    match = _stated_length(text)
    if match:
        count, unit = match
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


_NOT_NOTICE = re.compile(r"\bcure|breach|discover|default|invoice|payment|late\b|dispute", re.IGNORECASE)


def _notice_days(text: str, auto_renew: bool | None) -> int | None:
    """Days of notice to stop a renewal (or, for a lease, to end it). Not the days to cure
    a breach or to pay an invoice."""
    for pattern in _NOTICE if auto_renew else ():
        for found in re.finditer(pattern, text, re.IGNORECASE):
            sentence = re.split(r"(?<=[a-z0-9)])\. (?=[A-Z])", text[max(0, found.start() - 150) : found.end()])[-1]
            if _NOT_NOTICE.search(sentence):
                continue
            try:
                days = _number(next(g for g in found.groups() if g).lower())
            except (ValueError, StopIteration):
                continue
            if "months" in found.group(0).lower():
                days *= 30
            if 1 <= days <= 365:
                return days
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
        rf"\blump[- ]sum(?: payment| fee)?(?: of)?:? {_AMOUNT}",
        rf"\b(?:pay|paid|payable)\b[^.$]{{0,40}}?{_AMOUNT} in (?:\w+ ){{0,3}}installments",
        rf"\b(?:purchase|spend|pay)\b[^.$]{{0,30}}?(?:approximately |about |an estimated )?{_AMOUNT} (?:during|over|throughout) the (?:term|period)",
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
        rf"\b(?:annual|yearly|base) (?:\w+ )?(?:rent|fee|payment|charge|price|value|cost|spend)s?(?: is| of)? ?[:\-]? ?(?:[a-z ]{{3,40}} dollars \()?{_AMOUNT}",
        rf"{_AMOUNT} (?:per|a|each|every) year\b",
    )
)


def _term_months(text: str, start: date | None, end: date | None) -> int | None:
    """How many months the first term lasts: as stated, or from its start and end dates."""
    if found := _stated_length(text):
        return _number(found[0]) * (12 if found[1] == "year" else 1)
    if start and end and end > start:
        return round(((end - start).days + 1) / 30.4375)
    return None


def _near_a_limit(text: str, found: re.Match) -> bool:
    """True when the amount is in a sentence about insurance, late fees and the like."""
    before = text[max(0, found.start() - 150) : found.start()]
    sentence = re.split(r"(?<=[a-z0-9)])\. (?=[A-Z])", before)[-1]
    return bool(_NOT_THE_PRICE.search(sentence + found.group(0)))


def _find_value(
    text: str, start: date | None = None, end: date | None = None
) -> tuple[Decimal | None, str | None]:
    """The total value and, when it was worked out, how. A stated total comes first; then
    a price per month or per year and how long it is paid; then a fixed price; and last a
    monthly or yearly rent multiplied by the length of the term."""
    for pattern in (_TOTAL_AFTER_RE, _VALUE_RE):
        for found in pattern.finditer(text):
            if not _near_a_limit(text, found):
                return _money(found), None
    for pattern in (_RATE_RE, _ANNUAL_FEE_RE):
        if (found := pattern.search(text)) and not _near_a_limit(text, found):
            rate, unit = _money(found), found.group("unit").lower()
            count = _number(found.group("count"))
            note = f"Worked out as ${rate:,.2f} per {unit} for {count} {unit}{'s' if count != 1 else ''}."
            return (rate * count).quantize(Decimal("0.01")), note
    for pattern in _FIXED_RES:
        for found in pattern.finditer(text):
            if not _near_a_limit(text, found):
                return _money(found), None
    months = _term_months(text, start, end)
    if months and months <= 12:  # a plain "fee" is the whole price only for a term of a year or less
        for found in _BARE_FEE_RE.finditer(text):
            if not _near_a_limit(text, found):
                return _money(found), None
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
    lines = [line for line in (" ".join(part.split()) for part in text.split("\n")) if line]
    text = " ".join(text.split())
    text = re.sub(r"(\$ ?\d{1,3}(?:,\d{3})*)[,.] (\d{3}\b)", r"\1,\2", text)  # "$57, 600" from a scan
    text = strip_margin_numbers(text)
    vendor_text = strip_margin_numbers(_vendor_text(lines))
    vendor = (
        _party_on_a_label(lines)
        or _party_in_any_style(vendor_text)
        or _other_party(text)
        or _subject_party(vendor_text)
    )
    if vendor is None:  # the wordings of our sample contracts
        for pattern in _VENDOR:
            if found := re.search(pattern, text):
                name = _clean_party(found.group(1))
                if not _is_hospital(name) and not _is_role_word(name):
                    vendor = name
                    break
    start = _first_date(text, _START)
    end = _first_date(text, _END)
    if (start is None or end is None) and (span := _range_in(text)):
        start, end = start or span[0], end or span[1]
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
