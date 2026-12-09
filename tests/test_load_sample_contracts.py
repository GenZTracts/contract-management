"""Tests for scripts/load_sample_contracts.py. None of them need SQL Server."""

from datetime import date
from decimal import Decimal

import pytest

from scripts import load_sample_contracts as loader


def csv_row(**overrides) -> dict:
    row = {
        "filename": "c99_test.pdf",
        "counterparty": "Example Widgets LLC",
        "contract_type": "supplies",
        "services": "Synthetic test services",
        "start_date": "2026-01-01",
        "end_date": "2026-12-31",
        "auto_renew": "yes",
        "notice_period_days": "30",
        "value": "1234.50",
        "department": "Synthetic Cardiology",
        "has_approval_page": "yes",
    }
    row.update(overrides)
    return row


# --- parse_row -------------------------------------------------------------


def test_parse_row_builds_title_status_and_pdf_path():
    c = loader.parse_row(csv_row())
    assert c["title"] == "Example Widgets LLC, supplies"
    assert c["status"] == "Approved"
    assert c["pdf_path"] == "c99_test.pdf"


def test_parse_row_converts_types():
    c = loader.parse_row(csv_row())
    assert c["start_date"] == date(2026, 1, 1)
    assert c["end_date"] == date(2026, 12, 31)
    assert c["value"] == Decimal("1234.50")
    assert c["notice_period_days"] == 30


@pytest.mark.parametrize("text, bit", [("yes", 1), ("no", 0), ("YES", 1)])
def test_parse_row_auto_renew_becomes_bit(text, bit):
    assert loader.parse_row(csv_row(auto_renew=text))["auto_renew"] == bit


def test_parse_row_rejects_unknown_auto_renew():
    with pytest.raises(ValueError, match="c99_test.pdf"):
        loader.parse_row(csv_row(auto_renew="maybe"))


def test_parse_row_empty_notice_period_becomes_none():
    assert (
        loader.parse_row(csv_row(notice_period_days=""))["notice_period_days"] is None
    )


def test_real_answer_key_has_20_unique_rows():
    contracts = loader.read_answer_key()
    assert len(contracts) == 20
    assert len({c["pdf_path"] for c in contracts}) == 20


# --- load ------------------------------------------------------------------


class FakeDb:
    """Stands in for the db.queries functions the loader calls."""

    def __init__(self, existing_paths=()):
        self.existing_paths = set(existing_paths)
        self.inserted = []
        self.user_lookups = 0
        self.department_lookups = []

    def install(self, monkeypatch):
        monkeypatch.setattr(loader, "get_or_create_user_id", self.get_user)
        monkeypatch.setattr(loader, "get_or_create_department_id", self.get_dept)
        monkeypatch.setattr(loader, "contract_pdf_path_exists", self.exists)
        monkeypatch.setattr(loader, "insert_contract", self.insert)

    def get_user(self, cursor, email, display_name, role):
        assert (email, role) == ("seed.admin@example.test", "Superadmin")
        self.user_lookups += 1
        return 7

    def get_dept(self, cursor, name):
        self.department_lookups.append(name)
        return 100 + len(self.department_lookups)

    def exists(self, cursor, pdf_path):
        return pdf_path in self.existing_paths

    def insert(self, cursor, contract):
        self.inserted.append(contract)


def test_load_inserts_all_new_rows(monkeypatch):
    db = FakeDb()
    db.install(monkeypatch)
    contracts = loader.read_answer_key()

    assert loader.load(None, contracts) == (20, 0)
    assert db.user_lookups == 1
    assert all(c["created_by"] == 7 for c in db.inserted)
    # five departments in the answer key, each looked up once
    assert len(db.department_lookups) == len(set(db.department_lookups)) == 5


def test_load_skips_rows_already_in_database(monkeypatch):
    db = FakeDb(
        existing_paths={
            "c01_equipment_lease_pinegrove.pdf",
            "c20_staffing_agency_copperleaf.pdf",
        }
    )
    db.install(monkeypatch)

    assert loader.load(None, loader.read_answer_key()) == (18, 2)
    assert "c01_equipment_lease_pinegrove.pdf" not in {
        c["pdf_path"] for c in db.inserted
    }


def test_load_skips_duplicate_rows_in_csv(monkeypatch):
    db = FakeDb()
    db.install(monkeypatch)
    row = loader.parse_row(csv_row())

    assert loader.load(None, [row, dict(row)]) == (1, 1)


def test_load_uses_department_id_for_the_rows_department(monkeypatch):
    db = FakeDb()
    db.install(monkeypatch)
    loader.load(None, [loader.parse_row(csv_row(department="Synthetic Radiology"))])

    assert db.department_lookups == ["Synthetic Radiology"]
    assert db.inserted[0]["department_id"] == 101


# --- main ------------------------------------------------------------------


class FakeConnection:
    def __init__(self):
        self.committed = self.rolled_back = self.closed = False

    def cursor(self):
        return object()

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


def test_main_refuses_outside_development(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setattr(loader, "get_connection", lambda: pytest.fail("connected"))

    with pytest.raises(SystemExit):
        loader.main()


def test_main_commits_once_and_prints_counts(monkeypatch, capsys):
    monkeypatch.setenv("APP_ENV", "development")
    conn = FakeConnection()
    monkeypatch.setattr(loader, "get_connection", lambda: conn)
    FakeDb(existing_paths={"c05_supplies_galewind.pdf"}).install(monkeypatch)

    loader.main()

    assert conn.committed and not conn.rolled_back and conn.closed
    assert capsys.readouterr().out.strip() == "Inserted 19, skipped 1."


def test_main_rolls_back_when_an_insert_fails(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    conn = FakeConnection()
    monkeypatch.setattr(loader, "get_connection", lambda: conn)
    db = FakeDb()
    db.install(monkeypatch)

    def fail_on_tenth(cursor, contract):
        if len(db.inserted) == 9:
            raise RuntimeError("simulated database error")
        db.inserted.append(contract)

    monkeypatch.setattr(loader, "insert_contract", fail_on_tenth)

    with pytest.raises(RuntimeError):
        loader.main()
    assert conn.rolled_back and not conn.committed and conn.closed
