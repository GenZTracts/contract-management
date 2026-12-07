from datetime import date, datetime
from decimal import Decimal

import pyodbc
import pytest

from app import main
from tests.helpers import logged_in_client

CONTRACT = {
    "contract_id": 5,
    "title": "Synthetic Lease",
    "department_id": 1,
    "department": "Synthetic Cardiology",
    "state": "Coming due",
    "counterparty": "Alpha Test Co.",
    "contract_type": "equipment lease",
    "services": "Synthetic services",
    "start_date": date(2026, 1, 1),
    "end_date": date(2027, 1, 1),
    "auto_renew": True,
    "notice_period_days": 60,
    "value": Decimal("1000"),
    "pdf_path": "c01_equipment_lease_pinegrove.pdf",
    "version": 1,
    "days_left": 40,
    "cancel_by": date(2026, 11, 2),
    "cancel_days_left": 45,
    "yearly_cost": Decimal("1000.00"),
    "upload_id": 3,
    "uploaded_by_name": "Synthetic Employee",
    "uploaded_at": datetime(2026, 12, 1, 9, 0),
    "reviewed_by_name": "Synthetic Legal",
    "reviewed_at": datetime(2026, 12, 2, 10, 30),
}


@pytest.fixture
def client(monkeypatch):
    return logged_in_client(monkeypatch)


def _fake_contract(monkeypatch, value):
    monkeypatch.setattr(main, "get_contract", lambda user, contract_id: value)


def _fake_path(monkeypatch, value):
    monkeypatch.setattr(main, "get_contract_pdf_path", lambda user, contract_id: value)


def test_detail_page_shows_fields_and_pdf_link(monkeypatch, client):
    _fake_contract(monkeypatch, CONTRACT)

    response = client.get("/contracts/5")

    assert response.status_code == 200
    for text in (
        "Synthetic Lease",
        "Alpha Test Co.",
        "Synthetic Cardiology",
        "60 days",
        "$1,000.00",
        "Jan 1, 2026",
        "Jan 1, 2027",
    ):
        assert text in response.text
    assert 'href="/contracts/5/pdf"' in response.text
    assert "Open PDF" in response.text


def test_detail_unknown_id_gives_404_page(monkeypatch, client):
    _fake_contract(monkeypatch, None)

    response = client.get("/contracts/999")

    assert response.status_code == 404
    assert "Not found" in response.text
    assert "<html" in response.text


def test_detail_database_error_gives_503(monkeypatch, client):
    def broken(user, contract_id):
        raise pyodbc.Error("db down")

    monkeypatch.setattr(main, "get_contract", broken)

    assert client.get("/contracts/5").status_code == 503


PDF_BYTES = b"%PDF-1.4 synthetic test file"


@pytest.fixture
def base_dir(tmp_path, monkeypatch):
    base = tmp_path / "share"
    base.mkdir()
    monkeypatch.setenv("PDF_BASE_DIR", str(base))
    return base


def test_pdf_in_subfolder_served_inline(monkeypatch, client, base_dir):
    (base_dir / "2025" / "acme").mkdir(parents=True)
    (base_dir / "2025" / "acme" / "c01.pdf").write_bytes(PDF_BYTES)
    _fake_path(monkeypatch, "2025/acme/c01.pdf")

    response = client.get("/contracts/5/pdf")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline")
    assert response.content == PDF_BYTES


def test_default_base_dir_is_sample_contracts(monkeypatch, client):
    monkeypatch.delenv("PDF_BASE_DIR", raising=False)
    _fake_path(monkeypatch, "c01_equipment_lease_pinegrove.pdf")

    assert main.pdf_base_dir() == main.APP_DIR.parent / "sample_contracts"
    response = client.get("/contracts/5/pdf")
    assert response.status_code == 200
    assert response.content.startswith(b"%PDF")


def test_blank_base_dir_uses_default(monkeypatch):
    monkeypatch.setenv("PDF_BASE_DIR", "  ")

    assert main.pdf_base_dir() == main.APP_DIR.parent / "sample_contracts"


def test_pdf_unknown_contract_gives_404(monkeypatch, client, base_dir):
    _fake_path(monkeypatch, None)

    assert client.get("/contracts/999/pdf").status_code == 404


def test_pdf_missing_file_gives_404(monkeypatch, client, base_dir):
    _fake_path(monkeypatch, "2025/does_not_exist.pdf")

    assert client.get("/contracts/5/pdf").status_code == 404


@pytest.mark.parametrize(
    "name",
    [
        "../x.pdf",
        "a/../../x.pdf",
        "a\\b.pdf",
        "..\\secret.pdf",
        "/etc/passwd",
        "C:/Windows/x.pdf",
        "c01..pdf",
        "..",
        "",
        "c01\0.pdf",
        "a//b.pdf",
        "./x.pdf",
    ],
)
def test_pdf_unsafe_paths_give_404(monkeypatch, client, base_dir, name):
    (base_dir.parent / "x.pdf").write_bytes(PDF_BYTES)
    (base_dir / "x.pdf").write_bytes(PDF_BYTES)
    _fake_path(monkeypatch, name)

    assert client.get("/contracts/5/pdf").status_code == 404


def test_pdf_absolute_path_gives_404(monkeypatch, client, base_dir, tmp_path):
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(PDF_BYTES)
    _fake_path(monkeypatch, str(outside))

    assert client.get("/contracts/5/pdf").status_code == 404


def test_pdf_symlink_outside_base_gives_404(monkeypatch, client, base_dir, tmp_path):
    outside = tmp_path / "secret.pdf"
    outside.write_bytes(PDF_BYTES)
    link = base_dir / "link.pdf"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not available")
    _fake_path(monkeypatch, "link.pdf")

    assert client.get("/contracts/5/pdf").status_code == 404


def test_pdf_path_is_never_taken_from_url(monkeypatch, client, base_dir):
    (base_dir / "c01.pdf").write_bytes(PDF_BYTES)
    _fake_path(monkeypatch, None)

    response = client.get("/contracts/5/pdf?pdf_path=c01.pdf&filename=c01.pdf")

    assert response.status_code == 404


def test_detail_shows_the_derived_state_as_a_badge(monkeypatch, client):
    _fake_contract(monkeypatch, CONTRACT)

    html = client.get("/contracts/5").text

    assert '<span class="status-badge status-coming-due">Coming due</span>' in html
    assert "Approved" not in html


# --- The detail page: timing, yearly cost, source, and no developer fields -----------------------


def _html(monkeypatch, client, **overrides):
    _fake_contract(monkeypatch, {**CONTRACT, **overrides})
    return client.get("/contracts/5").text


def test_developer_fields_are_gone(monkeypatch, client):
    html = _html(monkeypatch, client)

    for text in ("PDF path", "Created by", "Created at", "c01_equipment_lease_pinegrove.pdf", "Contract ID"):
        assert text not in html
    assert "Contract #5" in html
    assert 'href="/contracts/5/pdf"' in html and "Open PDF" in html  # the PDF button is unchanged


def test_days_left_for_a_running_contract(monkeypatch, client):
    html = _html(monkeypatch, client)

    assert "Ends Jan 1, 2027" in html and "<strong>40 days left</strong>" in html


@pytest.mark.parametrize("days, text", [(1, "<strong>1 day left</strong>"), (0, "<strong>Ends today</strong>"),
                                        (-1, "<strong>1 day ago</strong>"), (-30, "<strong>30 days ago</strong>")])
def test_days_left_edges(monkeypatch, client, days, text):
    html = _html(monkeypatch, client, days_left=days, state="Expired" if days < 0 else "Coming due")

    assert text in html


def test_missed_cancel_by_date_is_an_error_panel_and_says_it_will_renew(monkeypatch, client):
    html = _html(monkeypatch, client, cancel_by=date(2026, 11, 2), cancel_days_left=-34)

    assert 'class="error-panel" id="timing-renewal"' in html
    assert "Cancel-by date missed." in html and "34 days ago" in html and "renews on Jan 1, 2027" in html


def test_cancel_by_within_30_days_is_a_warning(monkeypatch, client):
    html = _html(monkeypatch, client, cancel_days_left=10, cancel_by=date(2026, 12, 20))

    assert 'class="warn-panel" id="timing-renewal"' in html
    assert "Cancel by Dec 20, 2026" in html and "(10 days)" in html


def test_cancel_by_far_away_is_plain_text(monkeypatch, client):
    html = _html(monkeypatch, client, cancel_days_left=75, cancel_by=date(2027, 2, 1))

    assert '<p class="mb-0" id="timing-renewal">Cancel by <strong>Feb 1, 2027</strong>' in html
    assert "(75 days)" in html


def test_a_contract_that_does_not_auto_renew(monkeypatch, client):
    html = _html(monkeypatch, client, auto_renew=False, notice_period_days=None, cancel_by=None, cancel_days_left=None)

    assert "Does not renew automatically." in html and "Cancel by" not in html


def test_auto_renewing_without_a_notice_period(monkeypatch, client):
    html = _html(monkeypatch, client, notice_period_days=None, cancel_by=None, cancel_days_left=None)

    assert "No notice period is recorded." in html


def test_auto_renewing_contract_past_its_end_date(monkeypatch, client):
    html = _html(monkeypatch, client, days_left=-5, state="Expired", cancel_by=date(2026, 6, 1), cancel_days_left=-200)

    assert "Renews automatically, and has passed its end date." in html
    assert "Cancel-by date missed" not in html


def test_yearly_cost_and_value(monkeypatch, client):
    html = _html(monkeypatch, client, value=Decimal("90000"), yearly_cost=Decimal("30000.00"))

    assert 'id="detail-value">$90,000.00<' in html
    assert 'id="detail-yearly">$30,000.00' in html


def test_source_shows_who_uploaded_and_approved_with_a_link(monkeypatch, client):
    html = _html(monkeypatch, client)
    source = html[html.index('id="detail-source"') :]

    assert "Uploaded by Synthetic Employee on Dec 1, 2026" in source
    assert "approved by Synthetic Legal on Dec 2, 2026" in source
    assert 'href="/uploads/3">View upload #3</a>' in source


def test_a_contract_with_no_upload_says_it_was_loaded_directly(monkeypatch, client):
    html = _html(monkeypatch, client, upload_id=None, uploaded_by_name=None, uploaded_at=None,
                 reviewed_by_name=None, reviewed_at=None)

    assert "Loaded directly, with no upload record." in html and "View upload" not in html
