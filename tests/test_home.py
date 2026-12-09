import re
import sqlite3
import sys
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import main
from db import queries


@pytest.fixture(autouse=True)
def no_temporary_login(monkeypatch):
    # A developer's .env must not log anyone in during tests.
    monkeypatch.delenv("DEV_LOGIN_ROLE", raising=False)
    monkeypatch.delenv("PDF_BASE_DIR", raising=False)


def test_home_page_warns_only_when_the_database_is_down(monkeypatch):
    # Fake the query function so the test needs no SQL Server.
    monkeypatch.setattr(
        main,
        "get_first_department",
        lambda: {"department_id": 1, "name": "Synthetic Cardiology"},
    )
    response = TestClient(main.app).get("/")
    assert response.status_code == 200
    assert "Database connected" not in response.text
    assert "Cannot reach the database" not in response.text

    def down():
        raise RuntimeError("synthetic outage")

    monkeypatch.setattr(main, "get_first_department", down)
    response = TestClient(main.app).get("/")
    assert response.status_code == 503
    assert "Cannot reach the database" in response.text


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
        values = dict(zip(names, row))
        for name in ("start_date", "end_date"):
            if values.get(name):
                values[name] = date.fromisoformat(values[name])
        return SimpleNamespace(**values)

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
        CREATE TABLE contracts (contract_id INTEGER PRIMARY KEY, title TEXT,
            department_id INTEGER, created_by INTEGER, status TEXT, value REAL);
        INSERT INTO departments VALUES (1, 'Cardiology Test'), (2, 'Radiology Test');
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


def home_as(monkeypatch, user):
    monkeypatch.setattr(main, "get_first_department", lambda: None)
    monkeypatch.setattr(main, "current_user", lambda request: user)
    return TestClient(main.app).get("/contracts").text


def listed(page):
    return set(re.findall("Alpha|Bravo|Charlie", page))


def test_home_page_lists_only_the_logged_in_users_contracts(db, monkeypatch):
    assert listed(home_as(monkeypatch, SUPERVISOR)) == {"Alpha"}
    assert listed(home_as(monkeypatch, MANAGER)) == {"Alpha", "Bravo"}
    assert listed(home_as(monkeypatch, VP)) == {"Charlie"}
    assert listed(home_as(monkeypatch, SUPER_ADMIN)) == {"Alpha", "Bravo", "Charlie"}
    page = home_as(monkeypatch, OUTSIDERS[1])
    assert "does not have access" in page and not listed(page)
    page = home_as(monkeypatch, None)
    assert "Please log in" in page and not listed(page)


def test_a_visitor_cannot_choose_a_role(db, monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setitem(sys.modules, "app.auth", None)  # no login module
    monkeypatch.setattr(main, "get_first_department", lambda: None)
    client = TestClient(main.app, cookies={"dev_user": "3-10-1"})
    page = client.get("/contracts?role=Super+Admin&user_id=10&department_id=1").text
    assert not listed(page) and "<select" not in page and "Please log in" in page
    assert client.post("/dev/role", data={"role": "Super Admin"}).status_code == 404


def test_the_user_comes_from_the_login_module(monkeypatch):
    login = SimpleNamespace(current_user=lambda request: MANAGER)
    monkeypatch.setitem(sys.modules, "app.auth", login)
    assert main.current_user(None) == MANAGER
    monkeypatch.setitem(sys.modules, "app.auth", None)
    assert main.current_user(None) is None


def visit(monkeypatch, host="127.0.0.1", path="/contracts", **env):
    monkeypatch.setitem(sys.modules, "app.auth", None)  # no login module
    monkeypatch.setattr(main, "get_first_department", lambda: None)
    env = {"APP_ENV": "development", "DEV_LOGIN_ROLE": "Manager", **env}
    for name, value in {"DEV_LOGIN_DEPARTMENT_ID": "1", **env}.items():
        monkeypatch.setenv(name, value)

    async def from_host(scope, receive, send):
        await main.app({**scope, "client": (host, 5000)}, receive, send)

    return TestClient(from_host).get(path).text


def test_temporary_login_uses_the_role_set_by_the_developer(db, monkeypatch):
    page = visit(monkeypatch)
    assert "Temporary development login" in page
    assert listed(page) == {"Alpha", "Bravo"}


@pytest.mark.parametrize(
    "change",
    [
        {"APP_ENV": "production"},
        {"APP_ENV": ""},
        {"DEV_LOGIN_ROLE": ""},
        {"host": "192.168.1.20"},  # another computer
    ],
)
def test_temporary_login_is_off_everywhere_else(db, monkeypatch, change):
    page = visit(monkeypatch, **change)
    assert "Please log in" in page and not listed(page)


def test_the_real_login_replaces_the_temporary_one(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_LOGIN_ROLE", "Super Admin")
    login = SimpleNamespace(current_user=lambda request: None)  # not logged in
    monkeypatch.setitem(sys.modules, "app.auth", login)
    assert main.current_user(None) is None


def test_test_links_switch_the_temporary_role(db, monkeypatch):
    page = visit(monkeypatch)
    for link in ("Supervisor", "Manager", "VP", "Super%20Admin"):
        assert f'href="/contracts?as={link}"' in page
    page = visit(monkeypatch, path="/contracts?as=Super%20Admin")
    assert listed(page) == {"Alpha", "Bravo", "Charlie"}
    page = visit(monkeypatch, path="/contracts?as=Supervisor", DEV_LOGIN_USER_ID="10")
    assert listed(page) == {"Alpha"}
    assert listed(visit(monkeypatch, path="/contracts?as=Root")) == {"Alpha", "Bravo"}


@pytest.mark.parametrize(
    "change",
    [{"APP_ENV": "production"}, {"DEV_LOGIN_ROLE": ""}, {"host": "192.168.1.20"}],
)
def test_test_links_do_nothing_outside_the_temporary_login(db, monkeypatch, change):
    page = visit(monkeypatch, path="/contracts?as=Super%20Admin", **change)
    assert "?as=" not in page and not listed(page)


def test_test_links_cannot_override_the_real_login(db, monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_LOGIN_ROLE", "Manager")
    login = SimpleNamespace(current_user=lambda request: SUPERVISOR)
    monkeypatch.setitem(sys.modules, "app.auth", login)
    monkeypatch.setattr(main, "get_first_department", lambda: None)
    page = TestClient(main.app).get("/contracts?as=Super%20Admin").text
    assert listed(page) == {"Alpha"} and "?as=" not in page


# --- Contract PDFs -------------------------------------------------------------


@pytest.fixture
def pdfs(db, monkeypatch, tmp_path):
    """A PDF for each contract, plus a file outside the folder."""
    folder = tmp_path / "pdfs"
    folder.mkdir()
    db.execute("ALTER TABLE contracts ADD COLUMN pdf_path TEXT")
    for contract_id, name in ((1, "alpha.pdf"), (2, "bravo.pdf"), (3, "charlie.pdf")):
        (folder / name).write_bytes(b"%PDF-1.4 synthetic " + name.encode())
        sql = "UPDATE contracts SET pdf_path = ? WHERE contract_id = ?"
        db.execute(sql, (name, contract_id))
    (tmp_path / "outside.pdf").write_bytes(b"%PDF-1.4 outside")
    monkeypatch.setenv("PDF_BASE_DIR", str(folder))
    return db


def get_pdf(monkeypatch, user, contract_id):
    monkeypatch.setattr(main, "current_user", lambda request: user)
    return TestClient(main.app).get(f"/contracts/{contract_id}/pdf")


@pytest.mark.parametrize(
    "user,allowed",
    [
        (SUPERVISOR, {1}),
        (MANAGER, {1, 2}),
        (VP, {3}),
        (SUPER_ADMIN, {1, 2, 3}),
        *((outsider, set()) for outsider in OUTSIDERS),
    ],
)
def test_pdfs_open_only_for_contracts_the_user_may_view(
    pdfs, monkeypatch, user, allowed
):
    for contract_id in (1, 2, 3, 99):
        response = get_pdf(monkeypatch, user, contract_id)
        if contract_id in allowed:
            assert response.status_code == 200
            assert response.content.startswith(b"%PDF")
            assert response.headers["content-type"] == "application/pdf"
            assert response.headers["cache-control"] == "no-store"
        else:
            assert response.status_code == 404
            assert b"%PDF" not in response.content


@pytest.mark.parametrize("bad", ["../outside.pdf", "missing.pdf", "", None])
def test_pdf_path_cannot_leave_the_folder(pdfs, monkeypatch, bad):
    pdfs.execute("UPDATE contracts SET pdf_path = ? WHERE contract_id = 1", (bad,))
    assert get_pdf(monkeypatch, SUPER_ADMIN, 1).status_code == 404


def test_each_listed_contract_links_to_its_pdf(pdfs, monkeypatch):
    page = home_as(monkeypatch, MANAGER)
    assert 'href="/contracts/1/pdf"' in page and 'href="/contracts/2/pdf"' in page
    assert "/contracts/3/pdf" not in page


def test_pdf_links_keep_the_test_role(pdfs, monkeypatch):
    page = visit(monkeypatch, path="/contracts?as=Super%20Admin")
    assert 'href="/contracts/3/pdf?as=Super%20Admin"' in page


# --- Tabs, search and charts ----------------------------------------------------

VENDORS = "Pinewood|Quartz|Rosewood"


@pytest.fixture
def detailed(db, monkeypatch):
    """The three contracts with the details the list and charts use."""
    for column in ("counterparty", "contract_type", "start_date", "end_date"):
        db.execute(f"ALTER TABLE contracts ADD COLUMN {column} TEXT")
    rows = [
        (1, "Pinewood Co", "supplies", "2025-01-01", "2026-01-31", 100),
        (2, "Quartz Co", "consulting", "2025-01-01", "2026-12-20", 200),
        (3, "Rosewood Co", "maintenance", "2025-01-01", "2030-01-01", 300),
    ]
    for contract_id, *values in rows:
        db.execute(
            "UPDATE contracts SET counterparty = ?, contract_type = ?,"
            " start_date = ?, end_date = ?, value = ? WHERE contract_id = ?",
            (*values, contract_id),
        )
    monkeypatch.setattr(main, "today", lambda: date(2026, 12, 8))
    monkeypatch.setattr(main, "get_first_department", lambda: None)
    return db


def open_page(monkeypatch, user, path):
    monkeypatch.setattr(main, "current_user", lambda request: user)
    response = TestClient(main.app).get(path)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    return response.text


def vendors(page):
    return set(re.findall(VENDORS, page))


@pytest.mark.parametrize("path", ["/", "/contracts", "/dashboard"])
def test_every_page_has_the_three_tabs_and_no_javascript(detailed, monkeypatch, path):
    page = open_page(monkeypatch, MANAGER, path)
    for href in ('href="/"', 'href="/contracts"', 'href="/dashboard"'):
        assert href in page
    assert page.count('aria-current="page"') == 1
    assert "<script" not in page


@pytest.mark.parametrize(
    "user,allowed",
    [
        (SUPERVISOR, {"Pinewood"}),
        (MANAGER, {"Pinewood", "Quartz"}),
        (VP, {"Rosewood"}),
        (SUPER_ADMIN, {"Pinewood", "Quartz", "Rosewood"}),
        (None, set()),
        (OUTSIDERS[1], set()),
    ],
)
def test_no_tab_or_search_shows_more_than_the_role_allows(
    detailed, monkeypatch, user, allowed
):
    for path in (
        "/",
        "/contracts",
        "/dashboard",
        "/contracts?q=Co",
        "/contracts?department=Radiology+Test",
        "/contracts?status=ok",
    ):
        assert vendors(open_page(monkeypatch, user, path)) <= allowed, path
    assert vendors(open_page(monkeypatch, user, "/contracts")) == allowed
    assert vendors(open_page(monkeypatch, user, "/dashboard")) == allowed


def test_search_filters_and_sorting(detailed, monkeypatch):
    def rows(query):
        page = open_page(monkeypatch, SUPER_ADMIN, "/contracts" + query)
        if "<tbody>" not in page:
            return []
        return re.findall(VENDORS, page.split("<tbody>")[1])

    assert rows("") == ["Pinewood", "Quartz", "Rosewood"]  # soonest end first
    assert rows("?sort=value&dir=desc") == ["Rosewood", "Quartz", "Pinewood"]
    assert rows("?q=quartz") == ["Quartz"]
    assert rows("?contract_type=maintenance") == ["Rosewood"]
    assert rows("?status=expired") == ["Pinewood"]
    assert rows("?status=soon") == ["Quartz"]
    assert rows("?q=zzz") == []


def test_dashboard_draws_the_charts(detailed, monkeypatch):
    page = open_page(monkeypatch, SUPER_ADMIN, "/dashboard")
    for heading in (
        "Contracts by status",
        "Value by contract type",
        "Contracts ending each year",
        "Biggest contracts",
        "Contracts in force over time",
        "Value in force over time",
        "Time left against value",
        "Where the value sits",
        "Contract value by department",
    ):
        assert heading in page
    assert page.count("<svg") >= 8


def test_dashboard_copes_with_one_contract_or_none(detailed, monkeypatch):
    assert "Biggest contracts" in open_page(monkeypatch, VP, "/dashboard")
    nobody = {**SUPERVISOR, "user_id": 555}
    assert "nothing to chart" in open_page(monkeypatch, nobody, "/dashboard")
