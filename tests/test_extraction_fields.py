"""The field rules, on short synthetic texts. Covers every wording the sample generator
uses plus common wordings it does not, so the rules are not tuned to the samples only."""

from datetime import date
from decimal import Decimal

import pytest

from app.extraction.fields import (
    HIGH,
    MEDIUM,
    NOT_FOUND,
    extract_fields,
    find_auto_renew,
    find_contract_type,
    find_counterparty,
    find_end_date,
    find_notice_days,
    find_start_date,
    find_value,
    split_body,
)

DEPTS = ["Synthetic Cardiology", "Synthetic Radiology", "Synthetic Pharmacy"]
HOSPITAL = "Synthetic Valley Rural Hospital"
START = date(2024, 12, 1)


# --- Counterparty ---------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        f'This Agreement is made as of December 1, 2024 between {HOSPITAL} (the "Hospital") '
        'and Acme Widgets Inc., of 12 Example Way (the "Contractor").',
        f"Dear Acme Widgets Inc. team: this letter sets out the terms on which {HOSPITAL} engages you.",
        f"Hospital {HOSPITAL} Contractor Acme Widgets Inc. Address 12 Example Way Department X",
        f"WHEREAS {HOSPITAL} requires services; and WHEREAS Acme Widgets Inc., 12 Example Way, is willing",
        f"Between {HOSPITAL} and Acme Widgets Inc. (12 Example Way).",
        f'Acme Widgets Inc. (the "Vendor") agrees to supply {HOSPITAL}.',
        "“Acme Widgets Inc.” is not used; Acme Widgets Inc. (the “Supplier”) is.",
    ],
)
def test_counterparty_wordings(body):
    body, _ = split_body([body])
    finding = find_counterparty(body, "")

    assert finding.value == "Acme Widgets Inc."
    assert finding.confidence == HIGH


def test_the_hospital_is_never_the_counterparty():
    finding = find_counterparty(f"Between Acme Widgets Inc. and {HOSPITAL} (here).", "")

    assert finding.value == "Acme Widgets Inc."


def test_counterparty_falls_back_to_the_approval_page_then_company_names():
    approval = f"Internal Contract Approval Record {HOSPITAL} - Contract: Zephyr Labs LLC Role Name"
    assert find_counterparty("No parties named here.", approval).value == "Zephyr Labs LLC"

    finding = find_counterparty("Invoices go to Zephyr Labs LLC monthly.", "")
    assert (finding.value, finding.confidence) == ("Zephyr Labs LLC", MEDIUM)


def test_counterparty_not_found():
    assert find_counterparty("nothing useful", "").confidence == NOT_FOUND


# --- Type -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "heading, expected",
    [
        ("Equipment Lease Agreement", "equipment lease"),
        ("Agreement for Software License Services", "software license"),
        ("Letter Agreement - Staffing Agency", "staffing agency"),
        ("Consulting Master Agreement", "consulting"),
    ],
)
def test_type_from_the_heading(heading, expected):
    assert find_contract_type(heading + " This Agreement ...", None).value == expected


def test_type_from_services_when_heading_has_none():
    finding = find_contract_type("Agreement. Terms follow.", "Provision of temporary registered nurses")

    assert (finding.value, finding.confidence) == ("staffing agency", MEDIUM)


def test_unknown_type_is_other():
    assert find_contract_type("Agreement", "Things").value == "other"


# --- Dates --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "This Agreement is made as of December 1, 2024 (the Effective Date).",
        "Effective date: December 1, 2024.",
        "Effective Date 2024-12-01 Address",
        "NOW, THEREFORE, the parties agree as follows, effective 1 December 2024:",
        "This Agreement begins on Dec 1, 2024 and expires on November 30, 2026.",
        "This Agreement shall continue for 24 months, beginning on 12/01/2024.",
        "Term: from December 1, 2024 until the last day of the fiscal year.",
        "The term runs from December 1, 2024 through and including November 30, 2026.",
    ],
)
def test_start_date_wordings(body):
    finding, _ = find_start_date(body)

    assert finding.value == START
    assert finding.confidence == HIGH


def test_signature_dates_are_not_taken_as_the_start():
    finding, _ = find_start_date("Signed: November 23, 2024 and the work starts 2024-12-01 later.")

    assert finding.value == date(2024, 12, 1)


@pytest.mark.parametrize(
    "body, expected",
    [
        ("This Agreement begins on Dec 1, 2024 and expires on November 30, 2026.", date(2026, 11, 30)),
        ("The term runs from 2024-12-01 through and including 2026-11-30.", date(2026, 11, 30)),
        ("Effective Dec 1, 2024, this Agreement remains in force until Nov 30, 2026.", date(2026, 11, 30)),
        ("This Agreement terminates on 11/30/2026.", date(2026, 11, 30)),
        ("The term of this Agreement is 24 months from the Effective Date.", date(2026, 11, 30)),
        ("Initial Term: 24 months commencing on the Effective Date.", date(2026, 11, 30)),
        ("The initial term is two (2) years from the Effective Date.", date(2026, 11, 30)),
        ("This Agreement has a term of 2 years starting on Dec 1, 2024.", date(2026, 11, 30)),
        ("The Agreement shall last two years after the Effective Date.", date(2026, 11, 30)),
    ],
)
def test_end_date_explicit_or_calculated(body, expected):
    finding, _ = find_end_date(body, START)

    assert finding.value == expected
    assert finding.confidence == HIGH


def test_renewal_periods_are_not_mistaken_for_the_term():
    body = (
        "Unless a party delivers notice not less than 90 days prior to expiration, the term is "
        "automatically extended for 12 months. Each renewal lasts one year. "
        "The term of this Agreement is 36 months from the Effective Date."
    )
    finding, _ = find_end_date(body, START)

    assert finding.value == date(2027, 11, 30)


def test_fiscal_year_end_from_the_text():
    body = "This Agreement ends at the close of the Hospital's current fiscal year (fiscal years end June 30)."
    finding, _ = find_end_date(body, date(2026, 7, 1))

    assert finding.value == date(2027, 6, 30)
    assert finding.confidence == MEDIUM


def test_fiscal_year_end_defaults_to_june_30_when_not_stated():
    finding, _ = find_end_date("The term runs to the end of the fiscal year.", date(2026, 3, 1))

    assert finding.value == date(2026, 6, 30)


def test_end_date_needs_a_start_date_when_it_is_calculated():
    finding, warnings = find_end_date("The term is 24 months.", None)

    assert finding.confidence == NOT_FOUND
    assert warnings


# --- Renewal and notice --------------------------------------------------------------


@pytest.mark.parametrize(
    "body, expected",
    [
        ("This Agreement renews automatically for successive one-year periods.", True),
        ("the term is automatically extended for 12 months", True),
        ("Automatic renewal: yes. Each renewal lasts one year.", True),
        ("This Agreement does not renew automatically.", False),
        ("There is no automatic renewal. The parties may agree to extend.", False),
        ("Automatic renewal: no. The Agreement ends at the close of the term.", False),
        ("This Agreement will not be automatically renewed.", False),
    ],
)
def test_auto_renew(body, expected):
    assert find_auto_renew(body).value is expected


def test_auto_renew_not_found():
    assert find_auto_renew("Nothing about it.").confidence == NOT_FOUND


@pytest.mark.parametrize(
    "body",
    [
        "unless either party gives written notice of non-renewal at least 60 days before the end",
        "Unless a party delivers notice of termination not less than 60 days prior to expiration",
        "To stop renewal, give 60 days' written notice before the current term ends.",
        "To stop renewal, give sixty (60) days notice before expiration.",
    ],
)
def test_notice_days(body):
    assert find_notice_days(body, True).value == 60


def test_payment_terms_are_not_notice_periods():
    body = "Invoices are payable within 30 days. Renewal is automatic with notice as agreed."

    assert find_notice_days(body, True).value is None


def test_no_notice_when_the_contract_does_not_renew():
    finding = find_notice_days("give 60 days' written notice", False)

    assert finding.value is None
    assert finding.confidence == HIGH


# --- Value ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "The total fee for the term is $81,600.00.",
        "the Hospital will pay the Contractor a total of USD 81,600.",
        "Contract value: $81,600, invoiced as described below.",
        "The Hospital will pay $3,400.00 per month, for a total initial-term value of $81,600.00.",
        "Monthly fee: $3,400. Aggregate value over the initial term: $81,600.",
        "Fees are $3,400.00 each month, which totals $81,600.00 across the term.",
        "Yearly charge of $40,800; total value of the initial term is $81,600.",
        "The Hospital shall pay USD 40,800 per year, making the total contract value USD 81,600.",
    ],
)
def test_value_takes_the_total_not_the_periodic_fee(body):
    finding, _ = find_value(body, START, date(2026, 11, 30))

    assert finding.value == Decimal("81600")
    assert finding.confidence == HIGH


def test_value_is_calculated_from_a_monthly_fee_when_no_total_is_stated():
    finding, warnings = find_value("The Hospital pays $3,400 per month.", START, date(2026, 11, 30))

    assert finding.value == Decimal("81600.00")
    assert finding.confidence == MEDIUM
    assert warnings


def test_value_not_found():
    finding, _ = find_value("No money here.", START, None)

    assert finding.confidence == NOT_FOUND


# --- Whole documents -----------------------------------------------------------------

BODY = (
    "Supplies Master Agreement WHEREAS Synthetic Valley Rural Hospital requires services for its "
    "Synthetic Pharmacy department; and WHEREAS Galewind Enterprises LLC, 902 Example Way, is "
    "willing; NOW, THEREFORE, the parties agree as follows, effective 2026-03-01: Section 1: "
    "Services The Contractor will provide the following to the Synthetic Pharmacy department: "
    "supply of disposable gloves, gowns and masks delivered monthly. Section 2: Payment Yearly "
    "charge of $84,000; total value of the initial term is $252,000. Section 3: Duration This "
    "Agreement shall continue for 36 months, beginning on 2026-03-01. Section 4: Unless a party "
    "delivers notice of termination not less than 30 days prior to expiration, the term is "
    "automatically extended for 12 months. Signed: 2026-02-24"
)
APPROVAL = (
    "Internal Contract Approval Record Synthetic Valley Rural Hospital - Contract: Galewind "
    "Enterprises LLC Initiator Manager, Synthetic Cardiology 2026-01-20 Departments covered: "
    "Synthetic Cardiology, Synthetic Radiology Status: Approved by all listed approvers."
)


def test_a_whole_contract():
    fields = extract_fields([BODY], DEPTS)
    values = {k: f.value for k, f in fields.findings.items()}

    assert values == {
        "counterparty": "Galewind Enterprises LLC",
        "services": "Supply of disposable gloves, gowns and masks delivered monthly",
        "contract_type": "supplies",
        "start_date": date(2026, 3, 1),
        "end_date": date(2029, 2, 28),
        "auto_renew": True,
        "notice_period_days": 30,
        "value": Decimal("252000"),
        "title": "Galewind Enterprises LLC, supplies",
    }
    assert fields.department.value == "Synthetic Pharmacy"


def test_the_approval_page_never_decides_the_department():
    fields = extract_fields([BODY, APPROVAL], DEPTS)

    assert fields.department.value == "Synthetic Pharmacy"
    assert any("several departments" in w for w in fields.warnings)


def test_an_unreadable_document_gives_empty_fields_and_a_warning():
    fields = extract_fields(["~~ scribble ~~"], DEPTS)

    assert all(f.value is None for k, f in fields.findings.items() if k != "contract_type")
    assert fields.department.value is None
    assert any("handwritten" in w for w in fields.warnings)


def test_counterparty_from_a_signature_line_that_starts_with_the_hospital():
    # Real OCR output: the header table rows were lost, only the signature line has the name.
    body = (
        "Consulting Contract Hospital | Synthetic Valley Rural Hosptal Effective Date 1 October 2026 "
        "The Contractor will provide advisory review. Synthetic Valley Rural Hospital Larkspur "
        "Example Advisors Inc. By: Saoirse Hartigan By: Wren Fenwick"
    )
    finding = find_counterparty(body, "")

    assert (finding.value, finding.confidence) == ("Larkspur Example Advisors Inc.", MEDIUM)


def test_ocr_noise_from_handwriting_still_gets_the_handwriting_warning():
    # Real OCR output of a handwriting-style scan: plenty of characters, no usable words.
    noise = (
        "NNNease os NNN a NNNOU POONNO SERNN OS T oo LOON NSN ie a eee a ae a ee ee en ee eee "
        "ee eee eee a ai aaa aaa ema ce eae ata) ON Seo ON TON Onn eee eee OC OC NN NTaesS masa "
        "aa a a a a a ce ca cca coc Sac"
    )
    fields = extract_fields([noise], DEPTS)

    assert len(noise) > 200
    assert any("handwritten" in w for w in fields.warnings)


def test_a_normal_contract_gets_no_handwriting_warning():
    assert not any("handwritten" in w for w in extract_fields([BODY], DEPTS).warnings)
