"""Every field of answer_key.csv, read from text PDFs and from scanned ones.

Text PDFs need nothing installed. Scanned ones need Tesseract (see app/ocr.py) and are
skipped on a machine that does not have it. Synthetic contracts only.
"""

import csv
from decimal import Decimal
from pathlib import Path

import pytest

from app import ocr
from app.contract_reader import read_fields, read_pdf

SAMPLES = Path(__file__).resolve().parent.parent / "sample_contracts"
KEY = list(csv.DictReader((SAMPLES / "answer_key.csv").open(encoding="utf-8")))


def expected(row: dict) -> dict:
    notice = row["notice_period_days"].strip()
    return {
        "vendor": row["counterparty"],
        "contract_type": row["contract_type"],
        "title": f"{row['counterparty']}, {row['contract_type']}",
        "services": row["services"],
        "department": row["department"],
        "start_date": row["start_date"],
        "end_date": row["end_date"],
        "auto_renew": row["auto_renew"] == "yes",
        "notice_period_days": int(notice) if notice else None,
        "value": float(row["value"]),
    }


def as_plain(found: dict) -> dict:
    found = {k: v for k, v in found.items() if k != "value_note"}  # not in the key
    return {
        **found,
        "start_date": str(found["start_date"]),
        "end_date": str(found["end_date"]),
        "value": None if found["value"] is None else float(found["value"]),
    }


def is_scan(row: dict) -> bool:
    return read_pdf_without_ocr(row) == ""


def read_pdf_without_ocr(row: dict) -> str:
    import io

    import pdfplumber

    with pdfplumber.open(io.BytesIO((SAMPLES / row["filename"]).read_bytes())) as pdf:
        return "".join(page.extract_text() or "" for page in pdf.pages).strip()


TEXT_ROWS = [r for r in KEY if not is_scan(r)]
SCANNED_ROWS = [r for r in KEY if is_scan(r)]


def test_the_samples_hold_both_kinds():
    assert len(TEXT_ROWS) == 14 and len(SCANNED_ROWS) == 6


@pytest.mark.parametrize("row", TEXT_ROWS, ids=lambda r: r["filename"])
def test_a_text_pdf_gives_every_field_of_the_answer_key(row):
    text, scanned = read_pdf((SAMPLES / row["filename"]).read_bytes())
    assert not scanned
    assert as_plain(read_fields(text)) == expected(row)


@pytest.mark.skipif(ocr.tesseract_command() is None, reason="Tesseract is not installed")
@pytest.mark.parametrize("row", SCANNED_ROWS, ids=lambda r: r["filename"])
def test_a_scanned_pdf_gives_every_field_of_the_answer_key(row):
    text, scanned = read_pdf((SAMPLES / row["filename"]).read_bytes())
    assert scanned
    found, want = as_plain(read_fields(text)), expected(row)
    # OCR can change the capitals of a word (it read "calibration" as "Calibration"),
    # which the person fixes in the review form. Everything else must be exact.
    assert found.pop("services").lower() == want.pop("services").lower()
    assert found == want


def test_a_scan_goes_through_the_same_reader_as_a_text_pdf(monkeypatch):
    row = SCANNED_ROWS[0]
    seen = []
    monkeypatch.setattr(ocr, "ocr_text", lambda data: seen.append(data) or "OCR TEXT")
    text, scanned = read_pdf((SAMPLES / row["filename"]).read_bytes())
    assert (text, scanned) == ("OCR TEXT", True) and len(seen) == 1


def test_a_text_pdf_is_never_sent_to_ocr(monkeypatch):
    monkeypatch.setattr(ocr, "ocr_text", lambda data: pytest.fail("OCR was run"))
    read_pdf((SAMPLES / TEXT_ROWS[0]["filename"]).read_bytes())


def test_without_tesseract_a_scan_gives_empty_text_not_an_error(monkeypatch):
    monkeypatch.setattr(ocr, "tesseract_command", lambda: None)
    assert ocr.ocr_text((SAMPLES / SCANNED_ROWS[0]["filename"]).read_bytes()) == ""


# --- Phrasings, on plain text -------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "renews"),
    [
        ("Automatic renewal: yes.", True),
        ("The term is automatically extended for 12 months.", True),
        ("This Agreement renews automatically for successive one-year periods.", True),
        ("Automatic renewal: no.", False),
        ("There is no automatic renewal.", False),
        ("This Agreement does not renew automatically.", False),
        ("Nothing is said about it.", None),
    ],
)
def test_automatic_renewal(text, renews):
    assert read_fields(text)["auto_renew"] is renews


@pytest.mark.parametrize(
    "text",
    [
        "Automatic renewal: yes. To stop renewal, give 60 days' written notice before the term ends.",
        "Unless a party delivers notice of termination not less than 60 days prior to expiration, the term is automatically extended.",
        "This Agreement renews automatically unless either party gives written notice of non-renewal at least 60 days before the end.",
    ],
)
def test_notice_period_phrasings(text):
    assert read_fields(text)["notice_period_days"] == 60


def test_a_notice_period_is_ignored_when_the_contract_does_not_renew():
    text = "There is no automatic renewal. Either party may leave on 30 days' written notice."
    assert read_fields(text)["notice_period_days"] is None


def test_the_type_is_read_from_the_title_only():
    assert read_fields("Consulting Master Agreement WHEREAS ...")["contract_type"] == "consulting"
    far = "x" * 100 + " supplies equipment lease"
    assert read_fields(far)["contract_type"] is None


def test_a_missing_vendor_or_type_leaves_the_title_empty():
    assert read_fields("Supplies Master Agreement")["title"] is None


# --- A lease, as a lawyer writes it (synthetic text in the same layout) ----------------

# The hospital is the Landlord, the other party the Tenant, and a scan adds margin line
# numbers between words.
LEASE = (
    "Jan-01-99 09:03A Fax Header 5550100 P.02 1 = 1/2/99 Store #1 2 5 LEASE "
    "8 THIS LEASE (Lease), made and entered into as of the day of May, 1999, "
    "9 by and between SYNTHETIC VALLEY RURAL HOSPITAL, a Vermont nonprofit, having an "
    "10 address of 1 Example Way, Testville, Vermont 00000 (hereinafter called Landlord), "
    "and ACME TEST PHARMACY, INC., a Delaware corporation, having an address of 2 Sample "
    "Road, Testville, Rhode Island 00000 (hereinafter called Tenant). "
    "20 Section 1.01. Landlord hereby leases to Tenant, and Tenant hereby 21 leases from "
    "Landlord, upon and subject to the terms of this Lease, a portion of the 22 real "
    "estate located at the Example Health Center, Route 1, Testville, Vermont, 23 as more "
    "particularly described in Exhibit A. "
    "42 Section 3.01. The original term of this Lease is for a period of 43 three (3) "
    "years. 47 Landlord and Tenant may each terminate this Lease upon ninety (90) days "
    "advance written notice. "
    "64 Section 4.01. Tenant agrees to pay to Landlord an annual rent of 66 Ten Thousand "
    "and 00/100 Dollars ($10,000.00), payable monthly."
)


def test_a_lease_gives_the_other_party_the_premises_notice_and_total_rent():
    found = read_fields(LEASE)
    assert found["vendor"] == "ACME TEST PHARMACY, INC."
    assert found["contract_type"] == "lease"
    assert found["title"] == "ACME TEST PHARMACY, INC., lease"
    assert found["services"] == (
        "Lease of a portion of the real estate located at the Example Health Center, "
        "Route 1, Testville, Vermont"
    )
    assert found["notice_period_days"] == 90
    assert found["value"] == Decimal("30000.00")
    assert found["value_note"] == "Worked out as the annual rent of $10,000.00 for 3 years."


def test_a_lease_leaves_dates_and_department_empty_when_not_stated():
    found = read_fields(LEASE)
    assert found["start_date"] is None and found["end_date"] is None
    assert found["department"] is None and found["auto_renew"] is None


def test_a_lease_where_both_parties_look_like_the_hospital_names_no_vendor():
    text = LEASE.replace("ACME TEST PHARMACY, INC.", "GIFFORD HOLDINGS, INC.")
    assert read_fields(text)["vendor"] is None


def test_a_lease_without_a_stated_term_gives_no_total():
    text = LEASE.replace("for a period of 43 three (3) years", "until further notice")
    found = read_fields(text)
    assert found["value"] is None and found["value_note"] is None


def test_a_lease_rent_in_months_is_prorated():
    text = LEASE.replace("three (3) years", "six (6) months")
    assert read_fields(text)["value"] == Decimal("5000.00")
