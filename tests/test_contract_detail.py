from datetime import date, datetime
from decimal import Decimal

import pyodbc
import pytest
from fastapi.testclient import TestClient

from app import main

CONTRACT = {
    "contract_id": 5,
    "title": "Synthetic Lease",
    "department_id": 1,
    "department": "Synthetic Cardiology",
    "created_by": 1,
    "status": "Approved",
    "created_at": datetime(2026, 1, 1, 12, 0),
    "counterparty": "Alpha Test Co.",
    "contract_type": "equipment lease",
    "services": "Synthetic services",
    "start_date": date(2026, 1, 1),
    "end_date": date(2027, 1, 1),
    "auto_renew": True,
    "notice_period_days": 60,
    "value": Decimal("1000"),
    "pdf_filename": "c01_equipment_lease_pinegrove.pdf",
}


@pytest.fixture
def client():
    return TestClient(main.app)


def _fake_contract(monkeypatch, value):
    monkeypatch.setattr(main, "get_contract", lambda contract_id: value)


def _fake_filename(monkeypatch, value):
    monkeypatch.setattr(main, "get_contract_pdf_filename", lambda contract_id: value)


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
    def broken(contract_id):
        raise pyodbc.Error("db down")

    monkeypatch.setattr(main, "get_contract", broken)

    assert client.get("/contracts/5").status_code == 503


def test_pdf_served_inline(monkeypatch, client):
    _fake_filename(monkeypatch, "c01_equipment_lease_pinegrove.pdf")

    response = client.get("/contracts/5/pdf")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline")
    assert response.content.startswith(b"%PDF")


def test_pdf_unknown_contract_gives_404(monkeypatch, client):
    _fake_filename(monkeypatch, None)

    assert client.get("/contracts/999/pdf").status_code == 404


def test_pdf_missing_file_gives_404(monkeypatch, client):
    _fake_filename(monkeypatch, "does_not_exist.pdf")

    assert client.get("/contracts/5/pdf").status_code == 404


@pytest.mark.parametrize(
    "name",
    [
        "../README.md",
        "../../etc/passwd",
        "..\\secret.pdf",
        "sub/c01_equipment_lease_pinegrove.pdf",
        "/etc/passwd",
        "c01..pdf",
        "..",
        "",
        "c01\0.pdf",
    ],
)
def test_pdf_unsafe_file_names_give_404(monkeypatch, client, name):
    _fake_filename(monkeypatch, name)

    assert client.get("/contracts/5/pdf").status_code == 404


def test_pdf_file_name_is_never_taken_from_url(monkeypatch, client):
    _fake_filename(monkeypatch, None)

    response = client.get("/contracts/5/pdf?filename=c01_equipment_lease_pinegrove.pdf")

    assert response.status_code == 404
