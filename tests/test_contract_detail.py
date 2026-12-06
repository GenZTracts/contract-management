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
    "created_by": 1,
    "status": "Approved",
    "state": "Coming due",
    "created_at": datetime(2026, 1, 1, 12, 0),
    "counterparty": "Alpha Test Co.",
    "contract_type": "equipment lease",
    "services": "Synthetic services",
    "start_date": date(2026, 1, 1),
    "end_date": date(2027, 1, 1),
    "auto_renew": True,
    "notice_period_days": 60,
    "value": Decimal("1000"),
    "pdf_path": "c01_equipment_lease_pinegrove.pdf",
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
