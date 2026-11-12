import re

import pyodbc
import pytest
from fastapi.testclient import TestClient

from app import main
from db import queries

DEPARTMENT = {"department_id": 1, "name": "Synthetic Cardiology"}
COUNTS = {"active": 7, "expired": 3, "coming_due": 2}


def _get(monkeypatch, department=DEPARTMENT, counts=COUNTS):
    # Fake the query functions so the tests need no SQL Server.
    # A callable is used as given, so a test can pass one that raises.
    def as_fn(value):
        return value if callable(value) else (lambda: value)

    monkeypatch.setattr(main, "get_first_department", as_fn(department))
    monkeypatch.setattr(main, "get_contract_counts", as_fn(counts))
    return TestClient(main.app).get("/")


def _card_number(html, card_id):
    match = re.search(rf'id="{card_id}".*?display-6">(\d+)<', html, re.S)
    assert match, f"card {card_id} not found"
    return int(match.group(1))


def test_home_page_shows_row_read_from_database(monkeypatch):
    response = _get(monkeypatch)

    assert response.status_code == 200
    assert "Synthetic Cardiology" in response.text
    assert "Database connected" in response.text


def test_home_page_shows_counts_on_cards(monkeypatch):
    response = _get(monkeypatch)

    assert response.status_code == 200
    for label in ("Active", "Expired", "Coming Due"):
        assert label in response.text
    assert _card_number(response.text, "card-active") == 7
    assert _card_number(response.text, "card-expired") == 3
    assert _card_number(response.text, "card-coming-due") == 2


def test_home_page_shows_zero_counts(monkeypatch):
    zeros = {"active": 0, "expired": 0, "coming_due": 0}
    response = _get(monkeypatch, counts=zeros)

    assert response.status_code == 200
    assert _card_number(response.text, "card-active") == 0


def test_home_page_shows_counts_when_departments_empty(monkeypatch):
    response = _get(monkeypatch, department=None)

    assert response.status_code == 200
    assert "departments table is empty" in response.text
    assert _card_number(response.text, "card-active") == 7


def test_cards_link_to_filtered_lists(monkeypatch):
    response = _get(monkeypatch)

    for category in ("active", "expired", "coming_due"):
        assert f'href="/contracts?category={category}"' in response.text


@pytest.mark.parametrize(
    "error", [pyodbc.Error("db down"), RuntimeError("no conn string")]
)
def test_home_page_counts_error_gives_503(monkeypatch, error):
    def broken():
        raise error

    response = _get(monkeypatch, counts=broken)

    assert response.status_code == 503
    assert "Cannot reach the database" in response.text
    assert "card-active" not in response.text


def test_home_page_department_error_gives_503(monkeypatch):
    def broken():
        raise pyodbc.Error("db down")

    response = _get(monkeypatch, department=broken)

    assert response.status_code == 503
    assert "Cannot reach the database" in response.text


def test_counts_sql_uses_database_date_and_case():
    sql = queries.CONTRACT_COUNTS_SQL

    assert "CAST(GETDATE() AS DATE)" in sql
    assert "DATEADD(DAY, 90" in sql
    assert "CASE" in sql


def test_counts_and_list_share_category_conditions():
    for name, condition in queries.CATEGORY_CONDITIONS.items():
        assert condition in queries.CONTRACT_COUNTS_SQL
        assert condition in queries.build_list_sql(name)


def test_list_sql_rejects_unknown_category():
    with pytest.raises(ValueError):
        queries.build_list_sql("bogus'; DROP TABLE contracts;--")
