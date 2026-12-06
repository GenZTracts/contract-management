"""The dev reset script: development only, asks first, backs up before it deletes."""

import json
from decimal import Decimal

import pytest

from db import queries
from scripts import reset_contracts as reset

DATA = {
    "contracts": [{"contract_id": 1, "value": Decimal("5.50")}],
    "contract_uploads": [{"upload_id": 1, "stored_path": "uploads/2026/12/a.pdf"}],
}


class FakeConn:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return "cursor"

    def commit(self):
        self.log.append("commit")

    def rollback(self):
        self.log.append("rollback")


@pytest.fixture
def run(monkeypatch, tmp_path):
    """Run main() with the database and queries faked; returns the call log."""
    log = []
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("PDF_BASE_DIR", str(tmp_path / "pdfs"))
    monkeypatch.setattr(reset, "get_connection", lambda: log.append("connect") or FakeConn(log))
    monkeypatch.setattr(queries, "export_contract_data", lambda cursor: log.append("export") or DATA)
    monkeypatch.setattr(queries, "delete_all_contracts_and_uploads",
                        lambda cursor: log.append("delete") or {"contracts": 1, "contract_uploads": 1})
    monkeypatch.setattr(reset, "remove_uploaded_files", lambda paths, base: log.append(("files", paths)) or 1)
    return log


def test_refuses_outside_development_and_does_not_even_connect(run, monkeypatch, tmp_path):
    monkeypatch.setenv("APP_ENV", "production")

    with pytest.raises(SystemExit, match="Refusing"):
        reset.main(["--yes", "--backup", str(tmp_path / "b.json")])

    assert run == []


def test_refuses_when_app_env_is_missing(run, monkeypatch, tmp_path):
    monkeypatch.delenv("APP_ENV")

    with pytest.raises(SystemExit, match="Refusing"):
        reset.main(["--yes", "--backup", str(tmp_path / "b.json")])


def test_without_yes_it_asks_and_anything_but_reset_cancels(run, monkeypatch, tmp_path):
    monkeypatch.setattr("builtins.input", lambda prompt: "yes")
    backup = tmp_path / "b.json"

    with pytest.raises(SystemExit, match="Cancelled"):
        reset.main(["--backup", str(backup)])

    assert "delete" not in run and not backup.exists()


def test_typing_reset_continues(run, monkeypatch, tmp_path):
    monkeypatch.setattr("builtins.input", lambda prompt: "RESET")

    reset.main(["--backup", str(tmp_path / "b.json")])

    assert "delete" in run and "commit" in run


def test_backup_is_written_before_anything_is_deleted(run, tmp_path, monkeypatch):
    backup = tmp_path / "b.json"
    seen = {}
    real_delete = queries.delete_all_contracts_and_uploads

    def delete(cursor):
        seen["backup_existed"] = backup.exists()
        return real_delete(cursor)

    monkeypatch.setattr(queries, "delete_all_contracts_and_uploads", delete)

    reset.main(["--yes", "--backup", str(backup)])

    assert seen["backup_existed"]
    saved = json.loads(backup.read_text())
    assert saved["contracts"] == [{"contract_id": 1, "value": "5.50"}]  # Decimal kept as text
    assert run.index("export") < run.index("delete") < run.index("commit")


def test_files_are_removed_only_after_the_commit(run, tmp_path):
    reset.main(["--yes", "--backup", str(tmp_path / "b.json")])

    assert run.index("commit") < run.index(("files", ["uploads/2026/12/a.pdf"]))


def test_a_failed_delete_rolls_back_and_removes_no_files(run, monkeypatch, tmp_path):
    def boom(cursor):
        raise RuntimeError("db error")

    monkeypatch.setattr(queries, "delete_all_contracts_and_uploads", boom)

    with pytest.raises(RuntimeError):
        reset.main(["--yes", "--backup", str(tmp_path / "b.json")])

    assert "rollback" in run and "commit" not in run and not any(isinstance(c, tuple) for c in run)


def test_a_backup_that_cannot_be_written_raises_before_any_delete(tmp_path):
    bad = {"contracts": [object()], "contract_uploads": []}  # cannot be serialized

    with pytest.raises(TypeError):
        reset.write_backup(bad, tmp_path / "b.json")


# --- Removing the uploaded files ---------------------------------------------------------------


def test_only_files_under_uploads_are_removed(tmp_path):
    (tmp_path / "uploads" / "2026" / "12").mkdir(parents=True)
    upload = tmp_path / "uploads" / "2026" / "12" / "a.pdf"
    original = tmp_path / "c01_original.pdf"
    outside = tmp_path.parent / "outside.pdf"
    for f in (upload, original, outside):
        f.write_bytes(b"%PDF-")

    removed = reset.remove_uploaded_files(
        ["uploads/2026/12/a.pdf", "c01_original.pdf", "../outside.pdf", "uploads/../c01_original.pdf",
         "uploads\\x.pdf", "uploads/missing.pdf"],
        tmp_path,
    )

    assert removed == 1
    assert not upload.exists() and original.exists() and outside.exists()
    assert not (tmp_path / "uploads" / "2026").exists()  # empty folders are cleaned up


def test_nothing_to_remove_when_there_is_no_uploads_folder(tmp_path):
    assert reset.remove_uploaded_files(["uploads/a.pdf"], tmp_path) == 0


# --- The SQL in db/queries.py -----------------------------------------------------------------


class RecordingCursor:
    description = [("contract_id",), ("value",)]
    rowcount = 3

    def __init__(self):
        self.sql = []

    def execute(self, sql, *params):
        self.sql.append(" ".join(sql.split()))
        return self

    def fetchall(self):
        return [(1, 2)]


def test_delete_removes_uploads_before_contracts_and_resets_both_counters():
    cursor = RecordingCursor()

    deleted = queries.delete_all_contracts_and_uploads(cursor)

    assert cursor.sql[:2] == ["DELETE FROM contract_uploads", "DELETE FROM contracts"]
    assert "DBCC CHECKIDENT ('contracts', RESEED, 0)" in cursor.sql
    assert "DBCC CHECKIDENT ('contract_uploads', RESEED, 0)" in cursor.sql
    assert deleted == {"contract_uploads": 3, "contracts": 3}
    assert not any("WHERE" in s or "users" in s or "departments" in s for s in cursor.sql)


def test_export_reads_both_tables_as_dicts():
    cursor = RecordingCursor()

    data = queries.export_contract_data(cursor)

    assert cursor.sql == ["SELECT * FROM contracts", "SELECT * FROM contract_uploads"]
    assert data["contracts"] == [{"contract_id": 1, "value": 2}]
