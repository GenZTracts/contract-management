import pytest

from scripts import load_sample_contracts as lsc


class FakeDb:
    """In-memory stand-in for the queries the loader calls (synthetic data only)."""

    def __init__(self, departments=None, users=None, pdfs=None, fail_on=None):
        self.departments = dict(departments or {})
        self.users = dict(users or {})
        self.pdfs = set(pdfs or [])
        self.fail_on = fail_on
        self.contracts = []
        self.new_users = []

    def install(self, monkeypatch):
        q = lsc.queries
        monkeypatch.setattr(q, "get_user_id_by_email", lambda c, e: self.users.get(e))

        def insert_user(c, email, name, role):
            self.users[email] = 99
            self.new_users.append((email, name, role))
            return 99

        monkeypatch.setattr(q, "insert_user", insert_user)
        monkeypatch.setattr(
            q, "get_department_id_by_name", lambda c, n: self.departments.get(n)
        )

        def insert_department(c, name):
            self.departments[name] = 100 + len(self.departments)
            return self.departments[name]

        monkeypatch.setattr(q, "insert_department", insert_department)
        monkeypatch.setattr(
            q, "contract_exists_by_pdf_path", lambda c, p: p in self.pdfs
        )

        def insert_contract(c, **kw):
            if kw["pdf_path"] == self.fail_on:
                raise RuntimeError("boom")
            self.contracts.append(kw)

        monkeypatch.setattr(q, "insert_contract", insert_contract)


def make_row(n, auto="no", notice="", dept="Synthetic Cardiology"):
    return {
        "filename": f"c{n:02d}.pdf",
        "counterparty": f"Acme {n} Corp.",
        "contract_type": "supplies",
        "services": "Synthetic services",
        "start_date": "2025-01-01",
        "end_date": "2026-01-01",
        "auto_renew": auto,
        "notice_period_days": notice,
        "value": "1000",
        "department": dept,
    }


def test_conversions(monkeypatch):
    db = FakeDb()
    db.install(monkeypatch)
    rows = [make_row(1, "no", ""), make_row(2, "yes", "90")]

    assert lsc.load(None, rows) == (2, 0)

    first, second = db.contracts
    assert first["title"] == "Acme 1 Corp., supplies"
    assert first["status"] == "Approved"
    assert first["pdf_path"] == "c01.pdf"
    assert first["auto_renew"] == 0 and first["notice_period_days"] is None
    assert second["auto_renew"] == 1 and second["notice_period_days"] == 90


def test_creates_missing_admin_and_department(monkeypatch):
    db = FakeDb()
    db.install(monkeypatch)
    lsc.load(None, [make_row(1), make_row(2)])

    assert db.new_users == [("seed.admin@example.test", "Seed Admin", "Admin")]
    assert "Synthetic Cardiology" in db.departments
    assert len(db.departments) == 1  # second row reuses it
    assert all(c["created_by"] == 99 for c in db.contracts)


def test_reuses_existing_admin_and_department(monkeypatch):
    db = FakeDb(
        departments={"Synthetic Cardiology": 7},
        users={"seed.admin@example.test": 5},
    )
    db.install(monkeypatch)
    lsc.load(None, [make_row(1)])

    assert db.new_users == []
    assert db.departments == {"Synthetic Cardiology": 7}
    assert db.contracts[0]["department_id"] == 7
    assert db.contracts[0]["created_by"] == 5


def test_skips_existing_pdf_path(monkeypatch):
    db = FakeDb(pdfs={"c01.pdf"})
    db.install(monkeypatch)

    assert lsc.load(None, [make_row(1), make_row(2)]) == (1, 1)
    assert [c["pdf_path"] for c in db.contracts] == ["c02.pdf"]


class FakeConn:
    def __init__(self):
        self.autocommit = True
        self.committed = self.rolled_back = self.closed = False

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


def test_failure_rolls_back_and_does_not_commit(monkeypatch, capsys):
    db = FakeDb(fail_on="c02.pdf")
    db.install(monkeypatch)
    conn = FakeConn()
    monkeypatch.setattr(lsc, "get_connection", lambda: conn)
    monkeypatch.setattr(lsc.csv, "DictReader", lambda f: [make_row(1), make_row(2)])

    with pytest.raises(RuntimeError):
        lsc.main()

    assert conn.rolled_back and not conn.committed and conn.closed
    assert conn.autocommit is False
    assert "Inserted" not in capsys.readouterr().out


def test_success_commits_once_and_prints_counts(monkeypatch, capsys):
    db = FakeDb(pdfs={"c01.pdf"})
    db.install(monkeypatch)
    conn = FakeConn()
    monkeypatch.setattr(lsc, "get_connection", lambda: conn)
    monkeypatch.setattr(lsc.csv, "DictReader", lambda f: [make_row(1), make_row(2)])

    lsc.main()

    assert conn.committed and not conn.rolled_back
    assert "Inserted: 1, skipped: 1" in capsys.readouterr().out


def test_real_answer_key_has_20_rows_that_convert():
    import csv

    with lsc.CSV_PATH.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 20
    contracts = [lsc._row_to_contract(r) for r in rows]
    assert all(c["status"] == "Approved" for c in contracts)
    assert sum(c["notice_period_days"] is None for c in contracts) == sum(
        r["notice_period_days"] == "" for r in rows
    )
