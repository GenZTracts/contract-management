"""Synthetic contracts in many styles, each with the answer a reader should give.

Used by tests/test_reader_variety.py. Everything here is made up: invented company
names, invented amounts. Each document is built from one choice per part (opening,
date style, term, price, renewal), so a few dozen phrasings give hundreds of different
contracts. A part that states nothing has the answer None: the reader must leave that
field empty rather than guess.

make_corpus(noise=True) also adds what a scanned page adds: margin line numbers between
words and a few letters misread by OCR.
"""

import calendar
import random
from datetime import date, timedelta
from decimal import Decimal

HOSPITAL = "Synthetic Valley Rural Hospital"

_FIRST = ["Brightwater", "Oakridge", "Northfield", "Cedarline", "Stonebrook", "Larkspur",
          "Ironwood", "Silverpine", "Harborview", "Meadowgate", "Redfern", "Alderbrook"]
_SECOND = ["Medical Supply", "Health Partners", "Staffing", "Systems", "Biomedical",
           "Technologies", "Services", "Solutions", "Equipment", "Software"]
_SUFFIX = ["LLC", "Inc.", "Corp.", "Co.", "LLP"]
_STATES = ["Delaware", "Ohio", "Texas", "Pennsylvania", "New York"]


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


DATE_STYLES = {
    "long": lambda d: f"{calendar.month_name[d.month]} {d.day}, {d.year}",
    "day-first": lambda d: f"{d.day} {calendar.month_name[d.month]} {d.year}",
    "iso": lambda d: d.isoformat(),
    "us-slash": lambda d: f"{d.month:02d}/{d.day:02d}/{d.year}",
    "short-month": lambda d: f"{calendar.month_abbr[d.month]}. {d.day}, {d.year}",
    "ordinal": lambda d: f"{calendar.month_name[d.month]} {_ordinal(d.day)}, {d.year}",
    "day-of": lambda d: f"the {_ordinal(d.day)} day of {calendar.month_name[d.month]}, {d.year}",
}


def add_months(d: date, months: int) -> date:
    total = d.month - 1 + months
    year, month = d.year + total // 12, total % 12 + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def _money(x: Decimal, style: int) -> str:
    return (f"${x:,.2f}", f"${x:,.0f}", f"USD {x:,.0f}", f"{x:,.0f} dollars")[style % 4]


def _openings(v, d, hospital):
    return {
        "agreement-by-and-between": (
            f'This Agreement is made as of {d} (the "Effective Date") by and between '
            f'{hospital} (the "Hospital") and {v}, a {{state}} corporation ("Vendor").'),
        "entered-into-on": (
            f'This Agreement is entered into on {d} between {v} ("Contractor") and '
            f'{hospital} ("Hospital").'),
        "labelled": f"Vendor: {v}. Customer: {hospital}. Effective Date: {d}.",
        "lease": (
            f'This Lease is made and entered into as of {d}, by and between {v}, a {{state}} '
            f'corporation (hereinafter called "Landlord"), and {hospital}, a nonprofit '
            f'corporation (hereinafter called "Tenant").'),
        "msa": f"MASTER SERVICE AGREEMENT between {hospital} and {v}, effective {d}.",
        "supplier": (
            f"This Supply Agreement dated {d} is between {hospital} and its supplier, {v}, "
            f'a {{state}} limited liability company ("Supplier").'),
        "reverse-order": (
            f'This Agreement is made on {d} between {v} ("Licensor") and {hospital}.'),
    }


# (title line, the type a reader should give, or None when no listed type applies)
TITLES = [
    ("EQUIPMENT LEASE AGREEMENT", "equipment lease"),
    ("SOFTWARE LICENSE AGREEMENT", "software license"),
    ("STAFFING AGENCY AGREEMENT", "staffing agency"),
    ("MAINTENANCE AGREEMENT", "maintenance"),
    ("CONSULTING AGREEMENT", "consulting"),
    ("SUPPLIES AGREEMENT", "supplies"),
    ("Master Services Agreement", None),
]


def _term(style: str, end_text: str, n: int, unit: str):
    unit_s = unit + ("s" if n != 1 else "")
    words = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}.get(n, str(n))
    return {
        "expires-on": f"This Agreement expires on {end_text}.",
        "terminates-on": f"The Agreement shall terminate on {end_text}, unless renewed.",
        "through": f"The Agreement remains in effect through {end_text}.",
        "until": f"The Agreement continues in force until {end_text}.",
        "end-date-label": f"End Date: {end_text}.",
        "term-years": f"The term of this Agreement is {words} ({n}) {unit_s}, beginning on the Effective Date.",
        "initial-term": f"The initial term is {n} {unit_s} from the Effective Date.",
        "shall-continue": f"This Agreement shall continue for {words} ({n}) {unit_s} from the date above.",
    }[style]


END_STYLES = ["expires-on", "terminates-on", "through", "until", "end-date-label"]
LENGTH_STYLES = ["term-years", "initial-term", "shall-continue"]


def _price(style: str, total: Decimal, k: int):
    if style == "none":
        return "Fees are set out in the attached schedule."
    t = _money(total, k)
    if style == "total":
        return f"The total contract price is {t}."
    if style == "cap":
        return f"Total fees under this Agreement shall not exceed {t}."
    if style == "purchase":
        return f"Purchase price: {t}."
    if style == "value":
        return f"The Contract Value is {t}."
    raise KeyError(style)


def _rate_price(style: str, rate: Decimal, n: int, k: int):
    """("text", total) for a price given as an amount per month or per year."""
    r = _money(rate, k)
    if style == "monthly":
        return f"Hospital shall pay Vendor {r} per month for {n} months.", rate * n
    return f"The annual fee is {r} for each of {n} years.", rate * n


PRICE_STYLES = ["total", "cap", "purchase", "value", "none", "monthly", "yearly"]


def _renewal(style: str, notice: int):
    return {
        "auto-notice": (
            f"This Agreement renews automatically for successive one-year terms unless "
            f"either party gives {notice} days written notice of non-renewal.", True, notice),
        "auto-before": (
            f"This Agreement shall automatically renew for additional one-year periods unless "
            f"terminated by written notice at least {notice} days before the end of the "
            f"then-current term.", True, notice),
        "auto-extended": (
            f"The term is automatically extended for one year at a time unless a party gives "
            f"notice of non-renewal at least {notice} days prior to expiration.", True, notice),
        "no-auto": ("This Agreement shall not renew automatically.", False, None),
        "amendment": ("Any renewal requires a written amendment signed by both parties.", False, None),
        "option": ("Tenant may extend the term for two additional periods of five years each by "
                   "written notice to Landlord.", False, None),
        "silent": ("", None, None),
    }[style]


RENEWAL_STYLES = ["auto-notice", "auto-before", "auto-extended", "no-auto", "amendment", "option", "silent"]
OPENING_STYLES = ["agreement-by-and-between", "entered-into-on", "labelled", "lease", "msa", "supplier", "reverse-order"]

_FILLER = (
    "The parties agree to the terms below. Each party will act in good faith. Payment is due "
    "within thirty days of an invoice. Neither party may assign this Agreement without written "
    "consent. This Agreement is governed by the laws of the state where the Hospital is located. "
    "Confidential information will be protected. Insurance will be kept in force."
)


def _noise(text: str, rng: random.Random) -> str:
    """What a scanned page adds: margin line numbers between words, and misread letters."""
    words, out, line = text.split(), [], 1
    for i, w in enumerate(words):
        if i and i % 11 == 0:
            line += 1
            out.append(str(line))
        out.append(w)
    text = " ".join(out)
    for old, new in (("Lease", "Leasc"), ("the ", "tbe "), ("Agreement", "Agreemcnt")):
        if rng.random() < 0.15:
            i = text.find(old, 200)  # never touch the first lines
            if i != -1:
                text = text[:i] + new + text[i + len(old):]
    return text


def make_corpus(count: int = 400, noise: bool = False, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    docs = []
    for i in range(count):
        vendor = f"{rng.choice(_FIRST)} {rng.choice(_SECOND)} {rng.choice(_SUFFIX)}"
        start = date(rng.randint(2019, 2026), rng.randint(1, 12), rng.randint(1, 28))
        style = rng.choice(list(DATE_STYLES))
        opening = rng.choice(OPENING_STYLES)
        title, ctype = ("LEASE AGREEMENT", "lease") if opening == "lease" else rng.choice(TITLES)
        n, unit = rng.choice([(1, "year"), (2, "year"), (3, "year"), (5, "year"), (12, "month"), (24, "month"), (36, "month")])
        by_length = rng.random() < 0.4
        if by_length:
            term_style = rng.choice(LENGTH_STYLES)
            end = add_months(start, n * (12 if unit == "year" else 1)) - timedelta(days=1)
            term = _term(term_style, "", n, unit)
        else:
            term_style = rng.choice(END_STYLES)
            end = add_months(start, rng.choice([12, 24, 36, 60])) - timedelta(days=1)
            term = _term(term_style, DATE_STYLES[rng.choice(["long", "iso", "us-slash", "ordinal"]) if rng.random() < 0.8 else style](end), n, unit)
        price_style = rng.choice(PRICE_STYLES)
        total = Decimal(rng.randint(8, 900) * 1000 + rng.choice([0, 0, 500]))
        if price_style in ("monthly", "yearly"):
            months = rng.choice([12, 24, 36]) if price_style == "monthly" else rng.choice([2, 3, 5])
            price, total = _rate_price(price_style, Decimal(rng.randint(2, 40) * 500), months, rng.randint(0, 3))
        else:
            price = _price(price_style, total, rng.randint(0, 3))
        renew_text, auto_renew, notice = _renewal(rng.choice(RENEWAL_STYLES), rng.choice([30, 60, 90, 120]))
        start_text = DATE_STYLES[style](start)
        intro = _openings(vendor, start_text, HOSPITAL)[opening].format(state=rng.choice(_STATES))
        text = " ".join([title, intro, _FILLER, term, price, renew_text, _FILLER])
        if noise:
            text = _noise(text, rng)
        docs.append({
            "id": i, "text": text, "opening": opening, "date_style": style,
            "term_style": term_style, "price_style": price_style, "renewal": renew_text[:30],
            "expect": {
                "vendor": vendor, "start_date": start, "end_date": end,
                "value": None if price_style == "none" else total,
                "contract_type": ctype, "auto_renew": auto_renew, "notice_period_days": notice,
            },
        })
    return docs
