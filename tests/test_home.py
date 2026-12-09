import re
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import main
from db import queries


@pytest.fixture(autouse=True)
def not_development(monkeypatch):
    # A developer's .env must not switch the role picker on during other tests.
    monkeypatch.delenv("APP_ENV", raising=False)


def test_home_page_shows_row_read_from_database(monkeypatch):
    # Fake the query function so the test needs no SQL Server.
    monkeypatch.setattr(
        main,
        "get_first_department",
        lambda: {"department_id": 1, "name": "Synthetic Cardiology"},
    )

    response = TestClient(main.app).get("/")

    assert response.status_code == 200
    assert "Synthetic Cardiology" in response.text


# --- Roles and permissions ----------------------------------------------------
# The real query functions run against an in-memory SQLite database. Synthetic data.

SUPERVISOR = {"role": "Supervisor", "user_id": 10, "department_id": 1}
MANAGER = {"role": "Manager", "user_id": 20, "department_id": 1}
VP = {"role": "VP", "user_id": 30, "department_id": 2}
SUPER_ADMIN = {"role": "Super Admin", "user_id": 40, "department_id": None}
OUTSIDERS = [
    None,
    {"role": "Employee", "user_id": 10, "department_id": 1},
    {"role": "Admin", "user_id": 10, "department_id": 1},
    {"role": "Super VP", "user_id": 10, "department_id": 1},
    {"role": "supervisor", "user_id": 10, "department_id": 1},
]
EVERY_CONTRACT = {1, 2, 3}


class Cursor:
    """Enough of a pyodbc cursor, on top of SQLite."""

    def __init__(self, db):
        self._cursor = db.cursor()

    def execute(self, sql, *params):
        if "OUTPUT INSERTED.contract_id" in sql:  # SQLite spells it RETURNING
            sql = sql.replace("OUTPUT INSERTED.contract_id", "")
            sql += " RETURNING contract_id"
        self._cursor.execute(sql, params)
        return self

    def _row(self, row):
        names = [c[0] for c in self._cursor.description]
        return SimpleNamespace(**dict(zip(names, row)))

    def fetchall(self):
        return [self._row(r) for r in self._cursor.fetchall()]

    def fetchone(self):
        rows = self.fetchall()
        return rows[0] if rows else None

    @property
    def rowcount(self):
        return self._cursor.rowcount


class Connection:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.db.commit()
        return False

    def cursor(self):
        return Cursor(self.db)


@pytest.fixture
def db(monkeypatch):
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.executescript("""
        CREATE TABLE departments (department_id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE users (user_id INTEGER PRIMARY KEY, display_name TEXT);
        CREATE TABLE contracts (contract_id INTEGER PRIMARY KEY, title TEXT,
            department_id INTEGER, created_by INTEGER, status TEXT, value REAL);
        INSERT INTO departments VALUES (1, 'Cardiology Test'), (2, 'Radiology Test');
        INSERT INTO users VALUES (10, 'Synthetic Person');
        INSERT INTO contracts VALUES (1, 'Alpha Lease', 1, 10, 'Draft', 1),
            (2, 'Bravo Supplies', 1, 99, 'Draft', 2),
            (3, 'Charlie Service', 2, 99, 'Draft', 3);
    """)
    monkeypatch.setattr(queries, "get_connection", lambda: Connection(db))
    return db


def row(db, contract_id):
    sql = "SELECT title, status, value FROM contracts WHERE contract_id = ?"
    return db.execute(sql, (contract_id,)).fetchone()


def seen(user):
    return {c["contract_id"] for c in queries.get_contracts(user)}


@pytest.mark.parametrize(
    "role,allowed",
    [
        ("Supervisor", {"view", "upload"}),
        ("Manager", {"view", "approve", "edit"}),
        ("VP", {"view", "approve", "edit"}),
        ("Super Admin", {"view", "upload", "edit"}),
        ("Employee", set()),
        (None, set()),
    ],
)
def test_what_each_role_may_do(role, allowed):
    assert {a for a in queries.ACTIONS if queries.can({"role": role}, a)} == allowed


def test_what_each_role_sees(db):
    assert seen(SUPERVISOR) == {1}  # only what they uploaded
    assert seen(MANAGER) == {1, 2}  # their department
    assert seen(VP) == {3}
    assert seen(SUPER_ADMIN) == EVERY_CONTRACT
    for user in OUTSIDERS:
        assert seen(user) == set()
    assert seen({**MANAGER, "department_id": None}) == set()
    assert queries.get_contract(MANAGER, 3) is None
    assert queries.get_contract(MANAGER, 1)["title"] == "Alpha Lease"


@pytest.mark.parametrize("user", [MANAGER, VP, *OUTSIDERS])
def test_who_may_not_upload(db, user):
    with pytest.raises(PermissionError):
        queries.upload_contract(user, "Delta", 1)
    assert db.execute("SELECT COUNT(*) FROM contracts").fetchone()[0] == 3


def test_upload_creates_a_draft_the_uploader_can_see(db):
    new_id = queries.upload_contract(SUPERVISOR, "Delta", 1, {"value": 500})
    assert row(db, new_id) == ("Delta", "Draft", 500)
    assert new_id in seen(SUPERVISOR)
    with pytest.raises(PermissionError):  # not their department
        queries.upload_contract(SUPERVISOR, "Echo", 2)
    assert queries.upload_contract(SUPER_ADMIN, "Echo", 2) in seen(VP)


@pytest.mark.parametrize("user", [SUPERVISOR, SUPER_ADMIN, *OUTSIDERS])
def test_who_may_not_approve(db, user):
    with pytest.raises(PermissionError):
        queries.approve_contract(user, 1)
    assert row(db, 1)[1] == "Draft"


@pytest.mark.parametrize("user", [SUPERVISOR, *OUTSIDERS])
def test_who_may_not_edit(db, user):
    with pytest.raises(PermissionError):
        queries.edit_contract(user, 1, "Changed")
    assert row(db, 1)[0] == "Alpha Lease"


def test_approve_and_edit_only_work_on_visible_contracts(db):
    assert queries.approve_contract(MANAGER, 3) is False
    assert queries.edit_contract(MANAGER, 3, "Changed") is False
    assert row(db, 3) == ("Charlie Service", "Draft", 3)
    assert queries.approve_contract(VP, 3) is True
    assert row(db, 3)[1] == "Approved"
    assert queries.approve_contract(VP, 3) is False  # already approved
    assert row(db, 1)[1] == "Draft"


def test_an_edited_contract_needs_approval_again(db):
    queries.approve_contract(MANAGER, 1)
    assert queries.edit_contract(SUPER_ADMIN, 1, "Changed", {"value": 9}) is True
    assert row(db, 1) == ("Changed", "Draft", 9)


def test_unknown_field_names_never_reach_the_sql(db):
    for bad in ({"status": "Approved"}, {"created_by": 1}, {"value = 0 --": 1}):
        with pytest.raises(ValueError):
            queries.upload_contract(SUPERVISOR, "Delta", 1, bad)
        with pytest.raises(ValueError):
            queries.edit_contract(MANAGER, 1, "Changed", bad)
    assert row(db, 1) == ("Alpha Lease", "Draft", 1)


def pick(client, role, user_id=10, department_id=1):
    data = {"role": role, "user_id": user_id, "department_id": department_id}
    return client.post("/dev/role", data=data, follow_redirects=False)


def test_role_picker_changes_what_the_home_page_lists(db, monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setattr(main, "get_first_department", lambda: None)
    client = TestClient(main.app)
    first = client.get("/").text
    assert "Choose your role" in first and not re.search("Alpha|Bravo|Charlie", first)
    expected = {
        "Supervisor": {"Alpha"},
        "Manager": {"Alpha", "Bravo"},
        "Super Admin": {"Alpha", "Bravo", "Charlie"},
    }
    for role, names in expected.items():
        assert pick(client, role).status_code == 303
        page = client.get("/").text
        assert set(re.findall("Alpha|Bravo|Charlie", page)) == names, role
    assert pick(client, "Root").status_code == 400


def test_role_picker_does_not_exist_outside_development(db, monkeypatch):
    monkeypatch.setattr(main, "get_first_department", lambda: None)
    client = TestClient(main.app, cookies={"dev_user": "3-10-1"})
    assert pick(client, "Super Admin").status_code == 404
    page = client.get("/").text
    assert "Choose your role" not in page and "Alpha" not in page
