from datetime import date
from decimal import Decimal

import pytest

from scripts import load_sample_contracts as loader


def make_row(**overrides):
    row = {
        "filename": "c99_test.pdf",
        "counterparty": "Acme Test Corp.",
        "contract_type": "supplies",
        "services": "Synthetic services",
        "start_date": "2025-01-01",
        "end_date": "2026-01-01",
        "auto_renew": "yes",
        "notice_period_days": "30",
        "value": "1250.50",
        "department": "Synthetic Cardiology",
        "has_approval_page": "no",
    }
    row.update(overrides)
    return row


def test_row_to_contract_converts_fields():
    c = loader.row_to_contract(make_row())
    assert c["title"] == "Acme Test Corp., supplies"
    assert c["status"] == "Approved"
    assert c["pdf_path"] == "c99_test.pdf"
    assert c["auto_renew"] == 1
    assert c["notice_period_days"] == 30
    assert c["value"] == Decimal("1250.50")
    assert c["start_date"] == date(2025, 1, 1)
    assert c["department"] == "Synthetic Cardiology"


def test_no_becomes_zero_and_empty_notice_becomes_none():
    c = loader.row_to_contract(make_row(auto_renew="no", notice_period_days=""))
    assert c["auto_renew"] == 0
    assert c["notice_period_days"] is None


def test_bad_auto_renew_raises():
    with pytest.raises(ValueError):
        loader.row_to_contract(make_row(auto_renew="maybe"))


def test_all_twenty_csv_rows_convert():
    contracts = loader.read_contracts()
    assert len(contracts) == 20
    assert len({c["pdf_path"] for c in contracts}) == 20


# --- load(): fake connection, no SQL Server needed ---------------------------


class FakeConn:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0

    def cursor(self):
        return object()

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


@pytest.fixture
def fake_db(monkeypatch):
    state = {
        "existing": set(),
        "inserted": [],
        "fail_on": None,
        "users": 0,
        "depts": [],
    }

    def exists(cursor, pdf_path):
        return pdf_path in state["existing"]

    def get_user(cursor, email, display_name, role):
        assert (email, role) == ("seed.admin@example.test", "Admin")
        state["users"] += 1
        return 7

    def get_dept(cursor, name):
        state["depts"].append(name)
        return 100 + len(state["depts"])

    def insert(cursor, **kwargs):
        if kwargs["pdf_path"] == state["fail_on"]:
            raise RuntimeError("boom")
        assert kwargs["created_by"] == 7
        assert "department" not in kwargs
        state["inserted"].append(kwargs["pdf_path"])

    monkeypatch.setattr(loader.queries, "contract_exists_by_pdf_path", exists)
    monkeypatch.setattr(loader.queries, "get_or_create_user", get_user)
    monkeypatch.setattr(loader.queries, "get_or_create_department", get_dept)
    monkeypatch.setattr(loader.queries, "insert_contract", insert)
    return state


def test_load_inserts_all_and_commits_once(fake_db):
    conn = FakeConn()
    assert loader.load(loader.read_contracts(), conn) == (20, 0)
    assert conn.commits == 1 and conn.rollbacks == 0
    assert fake_db["users"] == 1
    assert len(fake_db["depts"]) == len(set(fake_db["depts"])) == 5


def test_load_skips_existing_pdf_paths(fake_db):
    contracts = loader.read_contracts()
    fake_db["existing"] = {c["pdf_path"] for c in contracts[:3]}
    assert loader.load(contracts, FakeConn()) == (17, 3)


def test_rerun_with_everything_loaded_writes_nothing(fake_db):
    contracts = loader.read_contracts()
    fake_db["existing"] = {c["pdf_path"] for c in contracts}
    assert loader.load(contracts, FakeConn()) == (0, 20)
    assert fake_db["users"] == 0 and fake_db["depts"] == []


def test_failure_rolls_back_and_never_commits(fake_db):
    contracts = loader.read_contracts()
    fake_db["fail_on"] = contracts[10]["pdf_path"]
    conn = FakeConn()
    with pytest.raises(RuntimeError):
        loader.load(contracts, conn)
    assert conn.rollbacks == 1 and conn.commits == 0


def test_main_refuses_outside_development(monkeypatch, capsys):
    monkeypatch.setenv("APP_ENV", "production")
    assert loader.main() == 1
    assert "Refusing" in capsys.readouterr().out
