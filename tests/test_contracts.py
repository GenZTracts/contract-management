from datetime import date
from decimal import Decimal

import pyodbc

from app import main
from tests.helpers import logged_in_client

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


def _get(monkeypatch, fake, url="/contracts"):
    # Fake the query function so the test needs no SQL Server.
    monkeypatch.setattr(main, "list_contracts", fake)
    return logged_in_client(monkeypatch).get(url)


def test_contracts_page_shows_rows(monkeypatch):
    response = _get(monkeypatch, lambda user, category=None: FAKE_ROWS)

    assert response.status_code == 200
    for text in (
        "Alpha Test Co.",
        "supplies",
        "Synthetic Cardiology",
        "Dec 31, 2026",
        "Approved",
    ):
        assert text in response.text
    assert "$1,234,567.50" in response.text
    assert "$500.00" in response.text
    assert "Jun 30, 2027" in response.text
    assert "2026-12-31" not in response.text


def test_display_date_filter():
    assert main.display_date(date(2026, 12, 31)) == "Dec 31, 2026"
    assert main.display_date(date(2027, 1, 5)) == "Jan 5, 2027"
    assert main.display_date(None) == ""


def test_contracts_page_keeps_query_order(monkeypatch):
    response = _get(monkeypatch, lambda user, category=None: FAKE_ROWS)

    assert response.text.index("Alpha Test Co.") < response.text.index("Beta Test Co.")


def test_contracts_page_empty_state(monkeypatch):
    response = _get(monkeypatch, lambda user, category=None: [])

    assert response.status_code == 200
    assert "No contracts found." in response.text


def test_contracts_page_database_error_gives_503(monkeypatch):
    def broken(user, category=None):
        raise pyodbc.Error("db down")

    response = _get(monkeypatch, broken)

    assert response.status_code == 503
    assert "database is unavailable" in response.text


def test_navbar_links_to_contracts(monkeypatch):
    response = _get(monkeypatch, lambda user, category=None: [])

    assert 'href="/contracts"' in response.text


def test_heading_shows_all_and_row_count(monkeypatch):
    response = _get(monkeypatch, lambda user, category=None: FAKE_ROWS)

    assert "All contracts (2)" in response.text


def test_category_is_passed_and_shown_in_heading(monkeypatch):
    seen = []

    def fake(user, category=None):
        seen.append(category)
        return FAKE_ROWS[:1]

    response = _get(monkeypatch, fake, "/contracts?category=coming_due")

    assert response.status_code == 200
    assert seen == ["coming_due"]
    assert "Coming due contracts (1)" in response.text


def test_invalid_category_gives_404(monkeypatch):
    def must_not_run(user, category=None):
        raise AssertionError("database should not be queried")

    response = _get(monkeypatch, must_not_run, "/contracts?category=bogus")

    assert response.status_code == 404
    assert "Not found" in response.text


def test_rows_link_to_detail_pages(monkeypatch):
    response = _get(monkeypatch, lambda user, category=None: FAKE_ROWS)

    assert 'href="/contracts/1"' in response.text
    assert 'href="/contracts/2"' in response.text
