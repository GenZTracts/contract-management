from datetime import date
from decimal import Decimal

import pyodbc
from fastapi.testclient import TestClient

from app import main

FAKE_ROWS = [
    {
        "contract_id": 1,
        "counterparty": "Alpha Test Co.",
        "contract_type": "supplies",
        "department": "Synthetic Cardiology",
        "end_date": date(2026, 12, 31),
        "value": Decimal("1234567.5"),
        "status": "Approved",
    },
    {
        "contract_id": 2,
        "counterparty": "Beta Test Co.",
        "contract_type": "consulting",
        "department": "Synthetic Pharmacy",
        "end_date": date(2027, 6, 30),
        "value": Decimal("500"),
        "status": "Approved",
    },
]


def _get(monkeypatch, fake):
    # Fake the query function so the test needs no SQL Server.
    monkeypatch.setattr(main, "list_contracts", fake)
    return TestClient(main.app).get("/contracts")


def test_contracts_page_shows_rows(monkeypatch):
    response = _get(monkeypatch, lambda: FAKE_ROWS)

    assert response.status_code == 200
    for text in ("Alpha Test Co.", "supplies", "Synthetic Cardiology", "2026-12-31", "Approved"):
        assert text in response.text
    assert "$1,234,567.50" in response.text
    assert "$500.00" in response.text


def test_contracts_page_keeps_query_order(monkeypatch):
    response = _get(monkeypatch, lambda: FAKE_ROWS)

    assert response.text.index("Alpha Test Co.") < response.text.index("Beta Test Co.")


def test_contracts_page_empty_state(monkeypatch):
    response = _get(monkeypatch, lambda: [])

    assert response.status_code == 200
    assert "No contracts found." in response.text


def test_contracts_page_database_error_gives_503(monkeypatch):
    def broken():
        raise pyodbc.Error("db down")

    response = _get(monkeypatch, broken)

    assert response.status_code == 503
    assert "database is unavailable" in response.text


def test_navbar_links_to_contracts(monkeypatch):
    response = _get(monkeypatch, lambda: [])

    assert 'href="/contracts"' in response.text
