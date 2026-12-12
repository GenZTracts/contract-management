from datetime import date
from decimal import Decimal

import pytest

from scripts import load_sample_contracts as loader


def csv_row(**overrides):
    row = {
        "filename": "c99_test.pdf",
        "counterparty": "Testco LLC",
        "contract_type": "consulting",
        "services": "Synthetic services",
        "start_date": "2026-01-01",
        "end_date": "2026-12-31",
        "auto_renew": "yes",
        "notice_period_days": "30",
        "value": "1000",
        "department": "Synthetic Cardiology",
        "has_approval_page": "no",
    }
    row.update(overrides)
    return row


def test_convert_row_builds_title_status_and_types():
    out = loader.convert_row(csv_row())
    assert out["title"] == "Testco LLC, consulting"
    assert out["status"] == "Approved"
    assert out["pdf_path"] == "c99_test.pdf"
    assert out["auto_renew"] == 1
    assert out["notice_period_days"] == 30
    assert out["value"] == Decimal("1000")
    assert out["start_date"] == date(2026, 1, 1)


def test_convert_row_no_and_empty_notice():
    out = loader.convert_row(csv_row(auto_renew="no", notice_period_days=""))
    assert out["auto_renew"] == 0
    assert out["notice_period_days"] is None


def test_convert_row_rejects_bad_auto_renew():
    with pytest.raises(ValueError):
        loader.convert_row(csv_row(auto_renew="maybe"))


def test_real_csv_has_20_valid_rows():
    rows = loader.read_rows()
    assert len(rows) == 20
    assert len({r["pdf_path"] for r in rows}) == 20


class FakeConn:
    def __init__(self):
        self.committed = False
        self.rolled_back = False

    def cursor(self):
        return object()

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True


@pytest.fixture
def fake_db(monkeypatch):
    state = {"paths": set(), "inserted": []}
    q = loader.queries
    monkeypatch.setattr(q, "get_or_create_user_id", lambda c, e, n, r: 1)
    monkeypatch.setattr(q, "get_or_create_department_id", lambda c, name: 7)
    monkeypatch.setattr(
        q, "contract_exists_by_pdf_path", lambda c, p: p in state["paths"]
    )

    def fake_insert(cursor, **kw):
        state["paths"].add(kw["pdf_path"])
        state["inserted"].append(kw)

    state["backfilled"] = []
    monkeypatch.setattr(
        q,
        "set_file_hash_if_missing",
        lambda c, path, digest: state["backfilled"].append((path, digest)),
    )

    monkeypatch.setattr(q, "insert_contract", fake_insert)
    return state


def test_load_inserts_then_skips_on_second_run(fake_db):
    rows = loader.read_rows()
    conn = FakeConn()
    assert loader.load(conn, rows) == (20, 0)
    assert conn.committed
    assert loader.load(FakeConn(), rows) == (0, 20)
    assert fake_db["inserted"][0]["created_by"] == 1
    assert fake_db["inserted"][0]["department_id"] == 7


def test_load_rolls_back_on_failure(fake_db, monkeypatch):
    calls = {"n": 0}

    def boom(cursor, **kw):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("db failure")

    monkeypatch.setattr(loader.queries, "insert_contract", boom)
    conn = FakeConn()
    with pytest.raises(RuntimeError):
        loader.load(conn, loader.read_rows())
    assert conn.rolled_back
    assert not conn.committed


def test_every_sample_row_carries_the_sha256_of_its_pdf():
    import hashlib

    for row in loader.read_rows():
        pdf = loader.CSV_PATH.parent / row["pdf_path"]
        assert row["file_hash"] == hashlib.sha256(pdf.read_bytes()).hexdigest()


def test_a_second_run_fills_in_the_hash_of_rows_loaded_without_one(fake_db):
    rows = loader.read_rows()
    loader.load(FakeConn(), rows)
    loader.load(FakeConn(), rows)
    assert len(fake_db["backfilled"]) == 20
