"""Who may upload, edit, approve and reject, and that upload queries use the visibility rule."""

from pathlib import Path

import pytest

from db import queries
from tests.helpers import CARDIOLOGY, RADIOLOGY, USERS

MIGRATION = Path(__file__).resolve().parent.parent / "db" / "migrations" / "005_create_contract_uploads.sql"


def _u(key):
    return dict(USERS[key])


def _upload(department_id=CARDIOLOGY, uploaded_by=USERS["employee"]["user_id"]):
    return {"department_id": department_id, "uploaded_by": uploaded_by}


# --- Upload ----------------------------------------------------------------------


@pytest.mark.parametrize("key", ["admin", "legal", "finance"])
def test_global_roles_upload_to_any_department(key):
    assert queries.can_upload(_u(key), CARDIOLOGY)
    assert queries.can_upload(_u(key), RADIOLOGY)


@pytest.mark.parametrize("key", ["head", "employee"])
def test_department_roles_upload_only_to_their_department(key):
    assert queries.can_upload(_u(key), CARDIOLOGY)
    assert not queries.can_upload(_u(key), RADIOLOGY)


@pytest.mark.parametrize("user", [_u("nodept"), {"role": "Janitor", "department_id": CARDIOLOGY}, None])
def test_everyone_else_cannot_upload(user):
    assert not queries.can_upload(user, CARDIOLOGY)


def test_no_department_means_no_upload():
    assert not queries.can_upload(_u("admin"), None)


# --- Review (approve or reject) ---------------------------------------------------


@pytest.mark.parametrize("key", ["admin", "legal"])
def test_admin_and_legal_review_any_department(key):
    assert queries.can_review(_u(key), _upload(CARDIOLOGY))
    assert queries.can_review(_u(key), _upload(RADIOLOGY))


def test_department_head_reviews_only_their_department():
    assert queries.can_review(_u("head"), _upload(CARDIOLOGY))
    assert not queries.can_review(_u("head"), _upload(RADIOLOGY))


@pytest.mark.parametrize("key", ["employee", "finance", "nodept", "employee_rad"])
def test_employee_and_finance_cannot_review(key):
    assert not queries.can_review(_u(key), _upload(CARDIOLOGY))
    assert not queries.can_review(_u(key), _upload(RADIOLOGY))


@pytest.mark.parametrize("key", ["admin", "legal", "head"])
def test_nobody_reviews_their_own_upload(key):
    own = _upload(CARDIOLOGY, uploaded_by=USERS[key]["user_id"])

    assert not queries.can_review(_u(key), own)


def test_review_needs_a_user_and_an_upload():
    assert not queries.can_review(None, _upload())
    assert not queries.can_review(_u("admin"), None)


# --- Edit ----------------------------------------------------------------------------


def test_uploader_and_reviewers_can_edit_others_cannot():
    upload = _upload(CARDIOLOGY, uploaded_by=USERS["employee"]["user_id"])

    assert queries.can_edit_upload(_u("employee"), upload)  # the uploader
    assert queries.can_edit_upload(_u("head"), upload)  # a reviewer
    assert not queries.can_edit_upload(_u("finance"), upload)
    assert not queries.can_edit_upload(_u("employee_rad"), upload)


# --- Visibility on upload queries ----------------------------------------------------


def test_visibility_condition_accepts_the_upload_column():
    assert queries.visibility_condition(_u("employee"), "u.department_id") == (
        "u.department_id = ?",
        (CARDIOLOGY,),
    )


class _RecordingCursor:
    def __init__(self, calls):
        self.calls = calls
        self.rowcount = 0

    def execute(self, sql, *params):
        self.calls.append((" ".join(sql.split()), params))
        return self

    def fetchone(self):
        return None

    def fetchall(self):
        return []


class _RecordingConnection:
    def __init__(self, calls):
        self.calls = calls

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return _RecordingCursor(self.calls)

    def commit(self):
        pass

    def rollback(self):
        pass


@pytest.fixture
def recorded(monkeypatch):
    calls = []
    monkeypatch.setattr(queries, "get_connection", lambda: _RecordingConnection(calls))
    return calls


@pytest.mark.parametrize(
    "call",
    [
        lambda u: queries.list_uploads(u),
        lambda u: queries.list_uploads(u, "Needs review"),
        lambda u: queries.get_upload(u, 5),
        lambda u: queries.get_upload_text(u, 5),
        lambda u: queries.update_upload_fields(u, 5, CARDIOLOGY, {}),
        lambda u: queries.retry_upload(u, 5),
        lambda u: queries.approve_upload(u, 5, CARDIOLOGY, {}),
        lambda u: queries.list_departments(u),
    ],
)
def test_upload_queries_are_scoped_to_the_users_department(recorded, call):
    call(_u("employee_rad"))

    sql, params = recorded[0]
    assert "department_id = ?" in sql
    assert RADIOLOGY in params
    assert f"department_id = {RADIOLOGY}" not in sql  # bound as a parameter, never pasted in


def test_count_awaiting_review_is_scoped(monkeypatch):
    calls = []

    class Cursor(_RecordingCursor):
        def fetchone(self):
            return type("Row", (), {"n": 3})()

    class Conn(_RecordingConnection):
        def cursor(self):
            return Cursor(self.calls)

    monkeypatch.setattr(queries, "get_connection", lambda: Conn(calls))

    assert queries.count_uploads_awaiting_review(_u("employee_rad")) == 3
    sql, params = calls[0]
    assert "u.status = 'Needs review'" in sql and params == (RADIOLOGY,)


def test_list_uploads_rejects_unknown_status():
    with pytest.raises(ValueError):
        queries.list_uploads(_u("admin"), "Deleted")


def test_approve_does_nothing_when_the_upload_is_not_visible_or_not_in_review(recorded):
    assert queries.approve_upload(_u("admin"), 5, CARDIOLOGY, {}) is None
    assert len(recorded) == 1  # only the locking SELECT ran; nothing was inserted


# --- Migration ------------------------------------------------------------------------


def test_migration_005_creates_the_uploads_table_with_its_rules():
    sql = " ".join(MIGRATION.read_text(encoding="utf-8").split())

    assert "CREATE TABLE contract_uploads" in sql
    assert "'Processing', 'Needs review', 'Approved', 'Rejected', 'Failed'" in sql
    assert "status = 'Approved' AND contract_id IS NOT NULL" in sql
    assert "REFERENCES contracts (contract_id)" in sql
    for column in queries.UPLOAD_FIELDS:
        assert f" {column} " in sql


# --- The review queue: the SQL condition must match can_review --------------------


def _sqlite_with_uploads():
    import sqlite3

    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE contract_uploads (upload_id INTEGER, department_id INTEGER, uploaded_by INTEGER)")
    rows = [
        (i, dept, uploader)
        for i, (dept, uploader) in enumerate(
            (d, u["user_id"]) for d in (CARDIOLOGY, RADIOLOGY) for u in USERS.values()
        )
    ]
    db.executemany("INSERT INTO contract_uploads VALUES (?, ?, ?)", rows)
    return db, rows


@pytest.mark.parametrize("key", list(USERS))
def test_reviewable_condition_agrees_with_can_review_for_every_role(key):
    db, rows = _sqlite_with_uploads()
    user = _u(key)
    sql, params = queries.reviewable_condition(user)

    in_sql = {r[0] for r in db.execute(f"SELECT upload_id FROM contract_uploads AS u WHERE {sql}", params)}
    in_python = {
        r[0] for r in rows if queries.can_review(user, {"department_id": r[1], "uploaded_by": r[2]})
    }

    assert in_sql == in_python


@pytest.mark.parametrize("key", ["admin", "legal", "head"])
def test_a_reviewer_never_sees_their_own_upload_in_the_queue(key):
    db, rows = _sqlite_with_uploads()
    user = _u(key)
    sql, params = queries.reviewable_condition(user)

    ids = {r[0] for r in db.execute(f"SELECT upload_id FROM contract_uploads AS u WHERE {sql}", params)}

    assert ids and not any(r[2] == user["user_id"] for r in rows if r[0] in ids)


@pytest.mark.parametrize("key", ["employee", "employee_rad", "finance", "nodept"])
def test_roles_that_cannot_approve_have_no_review_queue(key):
    assert not queries.can_review_any(_u(key))
    assert queries.reviewable_condition(_u(key)) == ("1 = 0", ())


@pytest.mark.parametrize("key", ["admin", "legal", "head"])
def test_roles_that_can_approve_have_a_review_queue(key):
    assert queries.can_review_any(_u(key))


def test_review_view_is_limited_to_needs_review_and_the_reviewable_condition(recorded):
    queries.list_uploads(_u("head"), None, "review")

    sql, params = recorded[0]
    assert "u.uploaded_by <> ?" in sql and "u.status = ?" in sql
    assert params == (CARDIOLOGY, CARDIOLOGY, USERS["head"]["user_id"], "Needs review")


def test_mine_view_filters_on_the_uploader_as_a_parameter(recorded):
    queries.list_uploads(_u("employee"), "Needs review", "mine")

    sql, params = recorded[0]
    assert "u.uploaded_by = ?" in sql
    assert USERS["employee"]["user_id"] in params and "u.uploaded_by = 5" not in sql


def test_list_uploads_rejects_unknown_view():
    with pytest.raises(ValueError):
        queries.list_uploads(_u("admin"), None, "everyone")


def test_count_awaiting_review_excludes_own_uploads_in_sql(recorded):
    try:
        queries.count_uploads_awaiting_review(_u("admin"))
    except AttributeError:
        pass  # the recording cursor returns no row; only the SQL matters here

    sql, params = recorded[0]
    assert "u.uploaded_by <> ?" in sql and params == (USERS["admin"]["user_id"],)


def test_count_my_uploads_awaiting_review_is_the_users_own(recorded):
    try:
        queries.count_my_uploads_awaiting_review(_u("employee"))
    except AttributeError:
        pass

    sql, params = recorded[0]
    assert "u.status = 'Needs review'" in sql and "u.uploaded_by = ?" in sql
    assert params == (USERS["employee"]["user_id"], CARDIOLOGY)


# --- The file-hash constraint, seen from db/queries.py ------------------------------------------


class _IntegrityConn(_RecordingConnection):
    """Fails the INSERT INTO contracts like the database does when the constraint is hit."""

    def __init__(self, calls, message):
        super().__init__(calls)
        self.message = message

    def cursor(self):
        outer = self

        class Cursor(_RecordingCursor):
            def execute(self, sql, *params):
                self.calls.append((sql, params))
                if "INSERT INTO contracts" in sql:
                    import pyodbc

                    raise pyodbc.IntegrityError("23000", outer.message)
                return self

            def fetchone(self):
                row = type("Row", (), {"upload_id": 5, "stored_path": "uploads/x.pdf",
                                       "file_sha256": "a" * 64, "department_id": CARDIOLOGY,
                                       "uploaded_by": USERS["employee"]["user_id"], "contract_id": 9})
                return row()

        return Cursor(self.calls)


FIELDS = {f: None for f in queries.UPLOAD_FIELDS}


def test_approve_turns_the_unique_constraint_error_into_duplicate_contract(monkeypatch):
    calls = []
    monkeypatch.setattr(
        queries, "get_connection",
        lambda: _IntegrityConn(calls, "Violation of UNIQUE KEY constraint 'uq_contracts_file_sha256'"),
    )

    with pytest.raises(queries.DuplicateContract) as caught:
        queries.approve_upload(_u("admin"), 5, CARDIOLOGY, FIELDS)

    assert caught.value.contract_id == 9


def test_approve_does_not_swallow_other_integrity_errors(monkeypatch):
    import pyodbc

    monkeypatch.setattr(
        queries, "get_connection", lambda: _IntegrityConn([], "Violation of FOREIGN KEY constraint")
    )

    with pytest.raises(pyodbc.IntegrityError):
        queries.approve_upload(_u("admin"), 5, CARDIOLOGY, FIELDS)


def test_approve_copies_the_uploads_hash_onto_the_contract(monkeypatch):
    calls = []

    class Conn(_RecordingConnection):
        def cursor(self):
            class Cursor(_RecordingCursor):
                def fetchone(self):
                    row = type("Row", (), {"upload_id": 5, "stored_path": "uploads/x.pdf",
                                           "file_sha256": "b" * 64, "department_id": CARDIOLOGY,
                                           "uploaded_by": USERS["employee"]["user_id"],
                                           "contract_id": 11})
                    return row()
            return Cursor(self.calls)

    monkeypatch.setattr(queries, "get_connection", lambda: Conn(calls))

    assert queries.approve_upload(_u("admin"), 5, CARDIOLOGY, FIELDS) == 11

    insert_sql, insert_params = next(c for c in calls if "INSERT INTO contracts" in c[0])
    assert "file_sha256" in insert_sql and "b" * 64 in insert_params


def test_the_migration_and_the_constraint_name_used_by_the_code_agree():
    migration = (MIGRATION.parent / "006_add_contract_file_hash.sql").read_text()

    assert queries.UNIQUE_FILE_HASH_CONSTRAINT in migration
