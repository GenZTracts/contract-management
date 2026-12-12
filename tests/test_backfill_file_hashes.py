import hashlib

from scripts import backfill_file_hashes as backfill


class FakeCursor:
    """Just enough of a database cursor for the backfill: a list of contracts."""

    def __init__(self, rows):
        self.rows = rows  # contract_id -> {"pdf_path", "file_hash"}
        self.rowcount = 0
        self._result = []

    def execute(self, sql, *params):
        self.rowcount = 0
        if sql.startswith("SELECT contract_id, pdf_path"):
            self._result = [
                type("R", (), {"contract_id": i, "pdf_path": r["pdf_path"]})
                for i, r in sorted(self.rows.items())
                if r["file_hash"] is None and r["pdf_path"]
            ]
        elif sql.startswith("SELECT 1 FROM contracts WHERE file_hash"):
            file_hash, contract_id = params
            hit = any(
                r["file_hash"] == file_hash and i != contract_id
                for i, r in self.rows.items()
            )
            self._result = [(1,)] if hit else []
        elif sql.startswith("UPDATE contracts SET file_hash"):
            file_hash, contract_id = params
            row = self.rows[contract_id]
            if row["file_hash"] is None:
                row["file_hash"] = file_hash
                self.rowcount = 1
        return self

    def fetchall(self):
        return self._result

    def fetchone(self):
        return self._result[0] if self._result else None


class FakeConn:
    def __init__(self, rows):
        self._cursor = FakeCursor(rows)
        self.committed = False

    def cursor(self):
        return self._cursor

    def commit(self):
        self.committed = True

    def rollback(self):
        raise AssertionError("nothing should roll back")


def test_fills_in_missing_hashes_and_leaves_the_rest(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4 a")
    (tmp_path / "b.pdf").write_bytes(b"%PDF-1.4 b")
    rows = {
        1: {"pdf_path": "a.pdf", "file_hash": None},
        2: {"pdf_path": "b.pdf", "file_hash": "x" * 64},  # already has one: untouched
        3: {"pdf_path": "gone.pdf", "file_hash": None},  # file not on disk
    }
    conn = FakeConn(rows)
    result = backfill.backfill(conn, tmp_path)
    assert result == {"done": 1, "missing": [3], "duplicates": []}
    assert rows[1]["file_hash"] == hashlib.sha256(b"%PDF-1.4 a").hexdigest()
    assert rows[2]["file_hash"] == "x" * 64
    assert rows[3]["file_hash"] is None and conn.committed


def test_two_contracts_with_the_same_file_are_listed_not_forced(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4 same")
    (tmp_path / "b.pdf").write_bytes(b"%PDF-1.4 same")
    rows = {
        1: {"pdf_path": "a.pdf", "file_hash": None},
        2: {"pdf_path": "b.pdf", "file_hash": None},
    }
    result = backfill.backfill(FakeConn(rows), tmp_path)
    assert result["done"] == 1 and result["duplicates"] == [2]
    assert rows[2]["file_hash"] is None


def test_a_path_outside_the_pdf_folder_is_never_read(tmp_path):
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(b"%PDF-1.4 secret")
    folder = tmp_path / "pdfs"
    folder.mkdir()
    rows = {1: {"pdf_path": "../outside.pdf", "file_hash": None}}
    result = backfill.backfill(FakeConn(rows), folder)
    assert result["missing"] == [1] and rows[1]["file_hash"] is None


def test_running_it_twice_changes_nothing_the_second_time(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4 a")
    rows = {1: {"pdf_path": "a.pdf", "file_hash": None}}
    backfill.backfill(FakeConn(rows), tmp_path)
    again = backfill.backfill(FakeConn(rows), tmp_path)
    assert again == {"done": 0, "missing": [], "duplicates": []}
