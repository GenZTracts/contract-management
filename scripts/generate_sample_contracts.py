"""Generate 20 synthetic hospital contracts (PDF) plus an answer key CSV.

Everything here is fictional: companies, people, addresses and contract text.
Output goes to sample_contracts/. The run is deterministic (fixed seed).

Usage:
    python scripts/generate_sample_contracts.py
"""

import calendar
import csv
import io
import random
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

SEED = 2026
TODAY = date(2026, 11, 8)
OUT_DIR = Path(__file__).resolve().parent.parent / "sample_contracts"
HOSPITAL = "Synthetic Valley Rural Hospital"
FOOTER = "SYNTHETIC SAMPLE - NOT A REAL CONTRACT"

TYPES = [
    "equipment lease",
    "staffing agency",
    "software license",
    "maintenance",
    "supplies",
    "consulting",
]
DEPARTMENTS = [
    "Synthetic Cardiology",
    "Synthetic Radiology",
    "Synthetic Emergency",
    "Synthetic Laboratory",
    "Synthetic Pharmacy",
]
SERVICES = {
    "equipment lease": [
        "Lease of two bedside patient-monitoring systems with installation and staff training",
        "Lease of one mobile diagnostic imaging cart, including delivery and calibration",
        "Lease of a refrigerated specimen storage unit and temperature alarm system",
        "Lease of four infusion pump stations with scheduled replacement of worn parts",
    ],
    "staffing agency": [
        "Provision of temporary registered nurses for per-diem and weekend coverage",
        "Provision of locum tenens clinical coverage on an as-needed basis",
        "Supply of contract medical technologists for peak-volume periods",
        "Placement of temporary clinical support technicians and unit clerks",
    ],
    "software license": [
        "Subscription license for scheduling and workflow software, up to 75 named users",
        "Site license for a clinical reporting application, including updates",
        "Hosted license for an inventory tracking application, up to 40 users",
        "Enterprise license for a document archive and search application",
    ],
    "maintenance": [
        "Preventive maintenance and repair of patient-monitoring equipment with quarterly visits",
        "Annual service plan for HVAC and air-handling units serving clinical areas",
        "On-call repair and calibration of diagnostic instruments with 24-hour response",
        "Semiannual inspection and servicing of backup generators and transfer switches",
    ],
    "supplies": [
        "Supply of disposable gloves, gowns and masks delivered monthly",
        "Supply of sterile dressings and wound-care consumables on standing order",
        "Supply of laboratory reagents and sample containers delivered every two weeks",
        "Supply of single-use catheters and syringes under a fixed price list",
    ],
    "consulting": [
        "Advisory services to review departmental workflows and recommend efficiency improvements",
        "Consulting on quality-reporting readiness and documentation practices",
        "Consulting engagement to assess supply-chain practices and propose savings",
        "Advisory support for redesigning the staff scheduling model",
    ],
}
COUNTERPARTIES = [
    "Quillfeather Partners LLC", "Harrowgate Solutions Inc.", "Mistral Ridge Services Ltd.",
    "Copperleaf Group LLC", "Tanglewood Dynamics Inc.", "Fernbrook Associates LLC",
    "Ironvale Systems Corp.", "Sunmeadow Logistics Inc.", "Opaline Works LLC",
    "Brindlemoor Technologies Inc.", "Waverly Quay Ltd.", "Northcrest Interim Group LLC",
    "Pinegrove Meridian Corp.", "Ashenford Labs Inc.", "Kestrel Hollow LLC",
    "Vantage Orchard Inc.", "Redwillow Partners LLC", "Thistledown Co.",
    "Galewind Enterprises LLC", "Marrowbank Holdings Inc.",
]
FIRST = ["Imogen", "Declan", "Priya", "Tomas", "Marisol", "Hollis", "Wren", "Anselm", "Odette",
         "Rowan", "Calla", "Jasper", "Isolde", "Bram", "Nadia", "Corin", "Leif", "Saoirse",
         "Mateo", "Thea", "Idris", "Linnea", "Cormac", "Yara"]
LAST = ["Wexcombe", "Trelawney", "Marchbanks", "Dunmore", "Pellworth", "Ashgrove", "Kirkbride",
        "Fenwick", "Oakhurst", "Lindqvist", "Brackenridge", "Holloway-Finch", "Tennant",
        "Rookwood", "Sablewood", "Hartigan", "Quennell", "Veldhuis", "Applegarth", "Moorcroft"]
HOSPITAL_TITLES = ["Chief Financial Officer", "Chief Operating Officer", "Compliance Officer",
                   "Legal Counsel", "Director of Procurement"]

# (start, months, end_mode, value_mode, amount, fixed_end)
#   end_mode: fixed | months | years | fye
#   value_mode: total | monthly | annual (amount is per month / per year / total)
#   fixed_end overrides start+months when the term is not a whole number of months
Spec = tuple
D = date
SPECS: list[Spec] = [
    # expired (end before 2026-11-08)
    (D(2023, 3, 1), 36, "years", "annual", 24000, None),
    (D(2025, 5, 1), 12, "months", "total", 148500, None),
    (D(2024, 7, 1), 24, "fixed", "monthly", 6200, None),
    (D(2025, 9, 1), 12, "months", "total", 36750, None),
    (D(2025, 11, 1), 12, "fixed", "annual", 92000, None),
    # ending within 90 days (by 2027-02-06)
    (D(2024, 12, 1), 24, "months", "monthly", 3400, None),
    (D(2024, 1, 1), 36, "years", "total", 415000, None),
    (D(2025, 2, 1), 24, "fixed", "annual", 57500, None),
    (D(2026, 3, 1), 11, "months", "total", 28900, None),
    (D(2025, 7, 1), None, "fixed", "total", 63200, D(2027, 1, 15)),
    # active (end after 2027-02-06)
    (D(2026, 1, 1), 24, "fixed", "annual", 310000, None),
    (D(2025, 4, 1), 36, "years", "total", 1250000, None),
    (D(2026, 6, 1), 12, "months", "monthly", 18500, None),
    (D(2026, 3, 1), 36, "months", "annual", 84000, None),
    (D(2025, 10, 1), 24, "years", "total", 540000, None),
    (D(2026, 8, 1), 24, "fixed", "monthly", 9750, None),
    (D(2026, 7, 1), 12, "fye", "total", 176400, None),
    (D(2026, 10, 1), 60, "years", "annual", 480000, None),
    (D(2025, 6, 1), None, "fixed", "total", 18250, D(2027, 3, 15)),
    (D(2026, 9, 1), 18, "months", "monthly", 7200, None),
]
AUTO_RENEW = [True, False, True, False, True, False, True, False, True, False,
              False, True, False, True, False, True, False, True, False, True]
NOTICES = [60, 90, 30, 120, 90, 60, 30, 90, 120, 60]

# 1-based positions after shuffling
SCANNED = {2, 5, 9, 12, 16, 19}
WITH_APPROVAL = {1, 3, 5, 8, 10, 12, 14, 17, 19, 20}  # 7 text + 3 scanned


@dataclass
class Contract:
    n: int
    ctype: str
    party: str
    dept: str
    services: str
    start: date
    end: date
    months: int | None
    end_mode: str
    value_mode: str
    amount: int
    auto_renew: bool
    notice: int | None
    scanned: bool
    approval: bool
    date_fmt: int
    variant: int
    style: int

    @property
    def total(self) -> int:
        if self.value_mode == "monthly":
            return self.amount * self.months
        if self.value_mode == "annual":
            return self.amount * self.months // 12
        return self.amount

    @property
    def filename(self) -> str:
        slug = self.party.lower().split()[0].strip(",.")
        return f"c{self.n:02d}_{self.ctype.replace(' ', '_')}_{slug}.pdf"


def add_months(d: date, months: int) -> date:
    m = d.month - 1 + months
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def fmt_date(d: date, style: int) -> str:
    month = calendar.month_name[d.month]
    return [
        f"{month} {d.day}, {d.year}",
        f"{d.day} {month} {d.year}",
        d.isoformat(),
        f"{calendar.month_abbr[d.month]} {d.day}, {d.year}",
    ][style % 4]


def money(n: int, v: int) -> str:
    return [f"${n:,.2f}", f"USD {n:,}", f"${n:,}"][v % 3]


def person(rng: random.Random) -> str:
    return f"{rng.choice(FIRST)} {rng.choice(LAST)}"


def build_contracts(rng: random.Random) -> list[Contract]:
    specs = list(zip(SPECS, AUTO_RENEW, strict=True))
    notices = iter(NOTICES)
    prepared = []
    for (start, months, end_mode, vmode, amount, fixed_end), auto in specs:
        end = fixed_end or add_months(start, months) - timedelta(days=1)
        notice = next(notices) if auto else None
        prepared.append((start, months, end, end_mode, vmode, amount, auto, notice))
    rng.shuffle(prepared)

    parties = COUNTERPARTIES[:]
    rng.shuffle(parties)
    contracts = []
    for i, (start, months, end, end_mode, vmode, amount, auto, notice) in enumerate(prepared):
        n = i + 1
        ctype = TYPES[i % 6]
        contracts.append(Contract(
            n=n, ctype=ctype, party=parties[i], dept=DEPARTMENTS[i % 5],
            services=SERVICES[ctype][(i // 6) % 4], start=start, end=end,
            months=months, end_mode=end_mode, value_mode=vmode, amount=amount,
            auto_renew=auto, notice=notice, scanned=n in SCANNED,
            approval=n in WITH_APPROVAL, date_fmt=rng.randrange(4),
            variant=rng.randrange(3), style=rng.randrange(5),
        ))
    return contracts


# ---------------------------------------------------------------- wording

def term_sentence(c: Contract) -> str:
    def f(d):
        return fmt_date(d, c.date_fmt)
    eff = f(c.start)
    v = c.variant
    if c.end_mode == "fixed":
        return [
            f"This Agreement begins on {eff} and expires on {f(c.end)}.",
            f"The term runs from {eff} through and including {f(c.end)}.",
            f"Effective {eff}, this Agreement remains in force until {f(c.end)}.",
        ][v]
    if c.end_mode == "months":
        return [
            f"The term of this Agreement is {c.months} months from the Effective Date.",
            f"This Agreement shall continue for {c.months} months, beginning on {eff}.",
            f"Initial Term: {c.months} months commencing on the Effective Date.",
        ][v]
    if c.end_mode == "years":
        words = {2: "two", 3: "three", 5: "five"}[c.months // 12]
        years = c.months // 12
        return [
            f"The initial term is {words} ({years}) years from the Effective Date.",
            f"This Agreement has a term of {years} years starting on {eff}.",
            f"The Agreement shall last {words} years after the Effective Date.",
        ][v]
    return [  # fiscal year
        ("The term runs from the Effective Date through the end of the Hospital's fiscal "
        "year in which the Effective Date falls. The Hospital's fiscal year ends on June 30."),
        ("This Agreement ends at the close of the Hospital's current fiscal year "
        "(fiscal years end June 30)."),
        (f"Term: from {eff} until the last day of the Hospital's fiscal year, "
        "which is June 30."),
    ][v]


def renewal_sentence(c: Contract) -> str:
    v = c.variant
    if c.auto_renew:
        n = c.notice
        return [
            ("This Agreement renews automatically for successive one-year periods unless "
            f"either party gives written notice of non-renewal at least {n} days before "
            "the end of the then-current term."),
            (f"Unless a party delivers notice of termination not less than {n} days prior to "
            "expiration, the term is automatically extended for 12 months, and again each "
            "year thereafter."),
            (f"Automatic renewal: yes. Each renewal lasts one year. To stop renewal, give "
            f"{n} days' written notice before the current term ends."),
        ][v]
    return [
        ("This Agreement does not renew automatically. Any extension requires a written "
        "amendment signed by both parties."),
        "There is no automatic renewal. The parties may agree in writing to extend the term.",
        ("Automatic renewal: no. The Agreement ends at the close of the term unless the "
        "parties sign a renewal."),
    ][v]


def value_sentence(c: Contract) -> str:
    v = c.variant
    t = money(c.total, c.date_fmt)
    if c.value_mode == "total":
        return [
            f"The total fee for the term is {t}.",
            (f"In consideration of the Services, the Hospital will pay the Contractor "
            f"a total of {t}."),
            f"Contract value: {t}, invoiced as described below.",
        ][v]
    if c.value_mode == "monthly":
        m = money(c.amount, c.date_fmt)
        return [
            f"The Hospital will pay {m} per month, for a total initial-term value of {t}.",
            f"Monthly fee: {m}. Aggregate value over the initial term: {t}.",
            f"Fees are {m} each month, which totals {t} across the term.",
        ][v]
    a = money(c.amount, c.date_fmt)
    return [
        f"The annual fee is {a}, payable in advance, for an aggregate initial-term value of {t}.",
        f"Yearly charge of {a}; total value of the initial term is {t}.",
        f"The Hospital shall pay {a} per year, making the total contract value {t}.",
    ][v]


BOILERPLATE = [
    ("Independent Contractor", ("The Contractor is an independent contractor and not an "
     "employee or agent of the Hospital.")),
    ("Confidentiality", ("Each party will keep the other's non-public information confidential "
     "and use it only to perform this Agreement.")),
    ("Governing Law", "This Agreement is governed by the laws of the State of Exampleland."),
    ("Insurance", ("The Contractor will maintain commercial general liability insurance "
     "appropriate to the Services.")),
    ("Entire Agreement", ("This document is the entire agreement of the parties on its subject "
     "and replaces all earlier discussions.")),
    ("Invoices", "Invoices are payable within thirty days of receipt of a correct invoice."),
    ("Assignment", "Neither party may assign this Agreement without the other's written consent."),
    ("Compliance", "Each party will comply with laws that apply to its performance."),
]


def party_address(c: Contract, rng: random.Random) -> str:
    return f"{rng.randint(100, 999)} Example Way, Testville, Exampleland 00000"


# ---------------------------------------------------------------- rendering

def make_styles():
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("t", parent=base["Title"], fontSize=17, spaceAfter=10),
        "h": ParagraphStyle("h", parent=base["Heading3"], spaceBefore=8, spaceAfter=3),
        "body": ParagraphStyle("b", parent=base["BodyText"], fontSize=10.5, leading=14,
                               spaceAfter=6),
        "small": ParagraphStyle("s", parent=base["BodyText"], fontSize=9, leading=12),
    }


def body_flowables(c: Contract, rng: random.Random, st) -> list:
    eff = fmt_date(c.start, c.date_fmt)
    addr = party_address(c, rng)
    title_by_style = [
        f"{c.ctype.title()} Agreement",
        f"Agreement for {c.ctype.title()} Services",
        f"{c.ctype.title()} Contract",
        f"{c.ctype.title()} Master Agreement",
        f"Letter Agreement - {c.ctype.title()}",
    ]
    out = [Paragraph(title_by_style[c.style], st["title"])]
    extras = rng.sample(BOILERPLATE, 4)
    term, renew, value = term_sentence(c), renewal_sentence(c), value_sentence(c)
    scope = (f"The Contractor will provide the following to the {c.dept} department: "
             f"{c.services[0].lower() + c.services[1:]}.")

    def numbered(heads_and_text, prefix):
        for k, (h, t) in enumerate(heads_and_text, 1):
            out.append(Paragraph(f"{prefix.format(k)} {h}", st["h"]))
            out.append(Paragraph(t, st["body"]))

    if c.style == 0:  # formal articles
        out.append(Paragraph(
            f"This Agreement is made as of {eff} (the &quot;Effective Date&quot;) between "
            f"{HOSPITAL} (the &quot;Hospital&quot;) and {c.party}, of {addr} "
            f"(the &quot;Contractor&quot;).", st["body"]))
        numbered([("Scope", scope), ("Term", term), ("Renewal", renew), ("Fees", value)]
                 + extras, "ARTICLE {}.")
    elif c.style == 1:  # narrative letter
        out.append(Paragraph(
            f"Dear {c.party} team: this letter sets out the terms on which {HOSPITAL} "
            f"engages you, starting {eff}. Your address on file is {addr}.", st["body"]))
        out.append(Paragraph(f"{scope} {term} {renew}", st["body"]))
        out.append(Paragraph(f"{value} Other terms follow.", st["body"]))
        for h, t in extras:
            out.append(Paragraph(f"<b>{h}.</b> {t}", st["body"]))
    elif c.style == 2:  # header table + short clauses
        rows = [
            ["Hospital", HOSPITAL], ["Contractor", c.party], ["Address", addr],
            ["Department", c.dept], ["Effective Date", eff],
        ]
        tbl = Table(rows, colWidths=[1.5 * inch, 4.8 * inch])
        tbl.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                                 ("FONTSIZE", (0, 0), (-1, -1), 10)]))
        out += [tbl, Spacer(1, 10)]
        numbered([("Services", scope), ("Term", term), ("Renewal", renew),
                  ("Payment", value)] + extras, "{}.")
    elif c.style == 3:  # recitals
        out.append(Paragraph(
            f"WHEREAS {HOSPITAL} requires services for its {c.dept} department; and "
            f"WHEREAS {c.party}, {addr}, is willing to provide them; NOW, THEREFORE, the "
            f"parties agree as follows, effective {eff}:", st["body"]))
        numbered([("Services", scope), ("Payment", value), ("Duration", term),
                  ("Renewal and Notice", renew)] + extras, "Section {}:")
    else:  # bold lead-ins
        out.append(Paragraph(f"Between <b>{HOSPITAL}</b> and <b>{c.party}</b> ({addr}).",
                             st["body"]))
        for h, t in [("Effective date", f"{eff}."), ("What is covered", scope),
                     ("Money", value), ("How long", term), ("Renewing", renew)] + extras:
            out.append(Paragraph(f"<b>{h}:</b> {t}", st["body"]))

    # signatures
    hosp_signer, party_signer = person(rng), person(rng)
    signed = fmt_date(c.start - timedelta(days=rng.randint(5, 12)), c.date_fmt)
    sig = Table(
        [[HOSPITAL, c.party],
         [f"By: {hosp_signer}", f"By: {party_signer}"],
         ["Title: Chief Executive Officer", "Title: Authorized Officer"],
         [f"Signed: {signed}", f"Signed: {signed}"]],
        colWidths=[3.1 * inch, 3.1 * inch])
    sig.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9.5),
                             ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")]))
    out += [Spacer(1, 18), sig]
    return out


def approval_flowables(c: Contract, rng: random.Random, st) -> list:
    initiator = person(rng)
    approvers = [(person(rng), t) for t in rng.sample(HOSPITAL_TITLES, rng.randint(2, 3))]
    other_depts = [d for d in DEPARTMENTS if d != c.dept]
    depts = [c.dept] + ([rng.choice(other_depts)] if rng.random() < 0.4 else [])
    day = c.start - timedelta(days=rng.randint(30, 50))
    out = [PageBreak(), Paragraph("Internal Contract Approval Record", st["title"]),
           Paragraph(f"{HOSPITAL} - Contract: {c.party}", st["body"])]
    rows = [["Role", "Name", "Title / Department", "Date"]]
    rows.append(["Initiator", initiator, f"Manager, {c.dept}", fmt_date(day, c.date_fmt)])
    for name, title in approvers:
        day += timedelta(days=rng.randint(2, 6))
        rows.append(["Approver", name, title, fmt_date(day, c.date_fmt)])
    tbl = Table(rows, colWidths=[1.0 * inch, 1.7 * inch, 2.4 * inch, 1.3 * inch])
    tbl.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                             ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                             ("FONTSIZE", (0, 0), (-1, -1), 9.5)]))
    out += [tbl, Spacer(1, 12),
            Paragraph(f"Departments covered: {', '.join(depts)}", st["body"]),
            Paragraph("Status: Approved by all listed approvers.", st["body"])]
    return out


def render_pdf_bytes(c: Contract, rng: random.Random) -> bytes:
    st = make_styles()
    flow = body_flowables(c, rng, st)
    if c.approval:
        flow += approval_flowables(c, rng, st)

    def footer(canvas, doc):
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(colors.grey)
        canvas.drawCentredString(letter[0] / 2, 0.5 * inch, f"{FOOTER}  |  page {doc.page}")

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=letter, leftMargin=inch, rightMargin=inch,
                      topMargin=inch, bottomMargin=0.9 * inch,
                      title=f"Synthetic contract {c.n:02d}", author="Synthetic generator"
                      ).build(flow, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def scan_effect(pdf_bytes: bytes, nrng: np.random.Generator) -> list[Image.Image]:
    pages = []
    for page in pdfium.PdfDocument(pdf_bytes):
        img = page.render(scale=200 / 72).to_pil().convert("L")
        angle = float(nrng.uniform(0.5, 1.5) * nrng.choice([-1, 1]))
        img = img.rotate(angle, resample=Image.BICUBIC, fillcolor=255)
        img = img.filter(ImageFilter.GaussianBlur(0.6))
        arr = np.asarray(img, dtype=np.float32)
        _h, w = arr.shape
        gradient = np.linspace(0, nrng.uniform(6, 16), w)[None, :]  # uneven lighting
        arr = arr - gradient + nrng.normal(0, 7, arr.shape)
        specks = nrng.random(arr.shape) < 0.0006
        arr[specks] = nrng.uniform(60, 140, specks.sum())
        pages.append(Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "L"))
    return pages


def write_contract(c: Contract, rng: random.Random, nrng: np.random.Generator) -> None:
    pdf_bytes = render_pdf_bytes(c, rng)
    path = OUT_DIR / c.filename
    if not c.scanned:
        path.write_bytes(pdf_bytes)
        return
    pages = scan_effect(pdf_bytes, nrng)
    pages[0].save(path, "PDF", resolution=200.0, save_all=True, append_images=pages[1:])


def write_answer_key(contracts: list[Contract]) -> None:
    cols = ["filename", "counterparty", "contract_type", "services", "start_date", "end_date",
            "auto_renew", "notice_period_days", "value", "department", "has_approval_page"]
    with open(OUT_DIR / "answer_key.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for c in contracts:
            w.writerow([c.filename, c.party, c.ctype, c.services, c.start.isoformat(),
                        c.end.isoformat(), "yes" if c.auto_renew else "no",
                        c.notice if c.notice else "", c.total, c.dept,
                        "yes" if c.approval else "no"])


def main() -> None:
    OUT_DIR.mkdir(exist_ok=True)
    rng = random.Random(SEED)
    nrng = np.random.default_rng(SEED)
    contracts = build_contracts(rng)
    for c in contracts:
        write_contract(c, rng, nrng)
    write_answer_key(contracts)
    print(f"Wrote {len(contracts)} PDFs and answer_key.csv to {OUT_DIR}")


if __name__ == "__main__":
    main()
