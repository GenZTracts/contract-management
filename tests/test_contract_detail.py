"""The contract detail page: who may open it, edit it and change its owner.

The real query functions run against an in-memory SQLite database, so the tests check
the rows that really change, not just the SQL text. All data is synthetic.
"""

import re
import sqlite3
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import contracts as contract_pages
from app import main
from db import contracts as store
from db import queries
from tests.fake_auth_db import CORE_GROUPS

CARDIOLOGY, RADIOLOGY, FACILITIES = 1, 2, 3


def person(role, user_id, department_id=None, department_ids=None):
    permissions, everywhere = CORE_GROUPS.get(role, ((), False))
    return {
        "permissions": sorted(permissions),
        "all_departments": everywhere,
        "user_id": user_id,
        "display_name": f"Synthetic {role}",
        "role": role,
        "department_id": department_id,
        "department_ids": department_ids
        if department_ids is not None
        else ([department_id] if department_id else []),
    }


SUPERVISOR = person("Supervisor", 10, CARDIOLOGY)  # uploaded contract 1
MANAGER = person("Manager", 20, CARDIOLOGY)
VP = person("VP", 30, None, [RADIOLOGY, FACILITIES])
CONTRACT_ADMIN = person("Contract Admin", 40)
LEGAL = person("Legal", 50)
FINANCE = person("Finance", 60)
USER_ADMIN = person("User Admin", 70)
EVERYONE = {
    "supervisor": (SUPERVISOR, {1, 2}),  # the whole department, read only
    "manager": (MANAGER, {1, 2}),
    "vp": (VP, {3, 4}),
    "contract admin": (CONTRACT_ADMIN, {1, 2, 3, 4}),
    "legal": (LEGAL, {1, 2, 3, 4}),
    "finance": (FINANCE, {1, 2, 3, 4}),
    "user admin": (USER_ADMIN, set()),
    "nobody": (None, set()),
}
CAN_EDIT = [MANAGER, VP, CONTRACT_ADMIN]
CANNOT_EDIT = [LEGAL, FINANCE]
NO_DETAIL_PAGE = [USER_ADMIN]


class Cursor:
    """Enough of a pyodbc cursor, on top of SQLite."""

    DATES = ("start_date", "end_date")
    STAMPS = ("updated_at", "changed_at")

    def __init__(self, db):
        self._cursor = db.cursor()

    def execute(self, sql, *params):
        fixed = []
        for p in params:
            if isinstance(p, datetime | date):
                p = p.isoformat(sep=" ") if isinstance(p, datetime) else p.isoformat()
            elif isinstance(p, Decimal):
                p = str(p)
            fixed.append(p)
        self._cursor.execute(sql, fixed)
        return self

    def _row(self, row):
        values = dict(zip([c[0] for c in self._cursor.description], row))
        for key in self.DATES:
            if values.get(key):
                values[key] = date.fromisoformat(values[key])
        for key in self.STAMPS:
            if values.get(key):
                values[key] = datetime.fromisoformat(values[key])
        if values.get("value") is not None:
            values["value"] = Decimal(str(values["value"]))
        return SimpleNamespace(**values)

    def fetchall(self):
        return [self._row(r) for r in self._cursor.fetchall()]

    def fetchone(self):
        row = self._cursor.fetchone()
        return None if row is None else self._row(row)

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
        CREATE TABLE users (user_id INTEGER PRIMARY KEY, display_name TEXT,
            role TEXT, is_active INTEGER, department_id INTEGER);
        CREATE TABLE contracts (contract_id INTEGER PRIMARY KEY, title TEXT,
            department_id INTEGER, created_by INTEGER, status TEXT, vendor TEXT,
            contract_type TEXT, services TEXT, start_date TEXT, end_date TEXT,
            auto_renew INTEGER, notice_period_days INTEGER, value TEXT,
            pdf_path TEXT, owner_user_id INTEGER, version INTEGER DEFAULT 1,
            updated_at TEXT, rejection_reason TEXT, decided_by INTEGER,
            decided_at TEXT, file_hash TEXT);
        CREATE TABLE contract_changes (change_id INTEGER PRIMARY KEY AUTOINCREMENT,
            contract_id INTEGER, changed_by INTEGER, changed_at TEXT, field TEXT,
            old_value TEXT, new_value TEXT);
        INSERT INTO departments VALUES (1, 'Cardiology Test'), (2, 'Radiology Test'),
            (3, 'Facilities Test');
        INSERT INTO users VALUES
            (10, 'Sam Supervisor', 'Supervisor', 1, 1),
            (11, 'Ivy Inactive', 'Supervisor', 0, 1),
            (12, 'Rae Radiology', 'Supervisor', 1, 2),
            (13, 'Max Manager', 'Manager', 1, 1),
            (20, 'Synthetic Manager', 'Manager', 1, 1);
    """)
    rows = [
        (1, "Alpha Lease", 1, 10, "Approved", "Alpha Vendor", "equipment lease"),
        (2, "Bravo Supplies", 1, 99, "Draft", "Bravo Vendor", "supplies"),
        (3, "Charlie Service", 2, 99, "Approved", "Charlie Vendor", "maintenance"),
        (4, "Delta Cleaning", 3, 99, "Draft", "Delta Vendor", "services"),
    ]
    for contract_id, title, dept, by, status, vendor, kind in rows:
        db.execute(
            "INSERT INTO contracts (contract_id, title, department_id, created_by,"
            " status, vendor, contract_type, services, start_date, end_date,"
            " auto_renew, notice_period_days, value, pdf_path, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'Synthetic services', '2026-01-01',"
            " '2027-12-31', 0, 30, '1000.00', ?, '2026-01-01 00:00:00')",
            (contract_id, title, dept, by, status, vendor, kind, f"c{contract_id}.pdf"),
        )
    for module in (store, queries):
        monkeypatch.setattr(module, "get_connection", lambda: Connection(db))
    monkeypatch.setattr(main, "today", lambda: date(2026, 12, 8))
    monkeypatch.setattr(main, "get_first_department", lambda: None)
    return db


def row(db, contract_id):
    cursor = db.execute("SELECT * FROM contracts WHERE contract_id = ?", (contract_id,))
    names = [c[0] for c in cursor.description]
    return dict(zip(names, cursor.fetchone()))


def history(db, contract_id=1):
    cursor = db.execute(
        "SELECT field, old_value, new_value, changed_by FROM contract_changes"
        " WHERE contract_id = ? ORDER BY change_id",
        (contract_id,),
    )
    return cursor.fetchall()


def client_for(monkeypatch, user):
    monkeypatch.setattr(contract_pages, "current_user", lambda request: user)
    monkeypatch.setattr(main, "current_user", lambda request: user)
    return TestClient(main.app, follow_redirects=False)


def token(client, path="/contracts/1"):
    page = client.get(path).text
    return re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)


def form_for(db, contract_id=1, **changes):
    r = row(db, contract_id)
    form = {
        "title": r["title"],
        "vendor": r["vendor"],
        "contract_type": r["contract_type"],
        "services": r["services"],
        "start_date": r["start_date"],
        "end_date": r["end_date"],
        "notice_period_days": str(r["notice_period_days"]),
        "value": r["value"],
        "version": str(r["version"]),
    }
    form.update(changes)
    return form


def edit(client, db, contract_id=1, with_token=True, **changes):
    data = form_for(db, contract_id, **changes)
    if with_token:
        data["csrf_token"] = token(client, f"/contracts/{contract_id}")
    return client.post(f"/contracts/{contract_id}/edit", data=data)


# --- The link in the Contracts tab ---------------------------------------------


def test_contract_name_in_the_contracts_tab_opens_its_detail_page(db, monkeypatch):
    page = client_for(monkeypatch, MANAGER).get("/contracts").text
    assert re.search(
        r'<a class="contract-link" href="/contracts/1"[^>]*>Alpha Vendor</a>', page
    )
    assert 'href="/contracts/2"' in page
    assert 'href="/contracts/3"' not in page  # another department


@pytest.mark.parametrize("user", NO_DETAIL_PAGE)
def test_user_admin_gets_no_link_in_the_contracts_tab(db, monkeypatch, user):
    page = client_for(monkeypatch, user).get("/contracts").text
    assert "contract-link" not in page and 'href="/contracts/1"' not in page


@pytest.mark.parametrize("user", [MANAGER, LEGAL, SUPERVISOR])
def test_other_roles_still_get_the_link(db, monkeypatch, user):
    page = client_for(monkeypatch, user).get("/contracts").text
    assert 'class="contract-link" href="/contracts/1"' in page


@pytest.mark.parametrize("user", NO_DETAIL_PAGE)
def test_user_admin_cannot_open_or_change_anything(db, monkeypatch, user):
    client = client_for(monkeypatch, user)
    assert client.get("/contracts/1").status_code == 403
    for action, data in (
        ("edit", {"vendor": "Hacked", "version": "1"}),
        ("owner", {"owner_user_id": "10"}),
    ):
        r = client.post(f"/contracts/1/{action}", data={**data, "csrf_token": "x"})
        assert r.status_code == 403
    assert (
        row(db, 1)["vendor"] == "Alpha Vendor" and row(db, 1)["owner_user_id"] is None
    )


# --- Who can open the page ----------------------------------------------------


@pytest.mark.parametrize("who", EVERYONE)
def test_the_page_opens_only_for_contracts_the_role_may_see(db, monkeypatch, who):
    user, allowed = EVERYONE[who]
    client = client_for(monkeypatch, user)
    for contract_id in (1, 2, 3, 4, 99):
        response = client.get(f"/contracts/{contract_id}")
        if user is None:
            assert response.status_code == 303
            assert response.headers["location"] == "/login"
        elif contract_id in allowed:
            assert response.status_code == 200
            assert f"c{contract_id}.pdf" not in response.text
        elif user in NO_DETAIL_PAGE:
            assert response.status_code == 403
        else:
            assert response.status_code == 404  # same as one that does not exist
            for name in ("Alpha", "Bravo", "Charlie", "Delta"):
                assert name not in response.text


def test_the_page_shows_the_contract_and_stays_in_the_contracts_tab(db, monkeypatch):
    page = client_for(monkeypatch, MANAGER).get("/contracts/1").text
    for text in (
        "Alpha Vendor",
        "Alpha Lease",
        "Cardiology Test",
        "Approved",
        "Sam Supervisor" if False else "Synthetic services",
        "$1,000.00",
    ):
        assert text in page
    assert 'href="/contracts/1/pdf"' in page
    assert re.search(r'<a href="/contracts"[^>]*aria-current="page"', page)
    assert "<script" not in page


@pytest.mark.parametrize("user", CAN_EDIT)
def test_roles_that_may_edit_get_the_forms(db, monkeypatch, user):
    contract = 3 if user is VP else 1
    page = client_for(monkeypatch, user).get(f"/contracts/{contract}").text
    assert f'action="/contracts/{contract}/edit"' in page
    assert f'action="/contracts/{contract}/owner"' in page
    assert 'name="version"' in page and 'name="csrf_token"' in page
    assert 'name="department_id"' not in page and 'name="pdf_path"' not in page


@pytest.mark.parametrize("user", CANNOT_EDIT)
def test_other_roles_see_the_details_but_no_forms(db, monkeypatch, user):
    page = client_for(monkeypatch, user).get("/contracts/1").text
    assert "Alpha Vendor" in page and "Only Managers, VPs and Contract admins" in page
    assert "<form" not in page.split("<main")[1].split("</main>")[0]


# --- Editing -------------------------------------------------------------------


def test_an_edit_is_saved_versioned_recorded_and_sent_back_to_draft(db, monkeypatch):
    client = client_for(monkeypatch, MANAGER)
    r = edit(client, db, vendor="Alpha Vendor Inc.", value="1,250.50", auto_renew="1")
    assert r.status_code == 303 and r.headers["location"] == "/contracts/1?done=saved"
    saved = row(db, 1)
    assert saved["vendor"] == "Alpha Vendor Inc." and saved["auto_renew"] == 1
    assert Decimal(saved["value"]) == Decimal("1250.50")
    assert saved["version"] == 2 and saved["status"] == "Draft"
    assert history(db) == [
        ("vendor", "Alpha Vendor", "Alpha Vendor Inc.", 20),
        ("auto_renew", "No", "Yes", 20),
        ("value", "1000.00", "1250.50", 20),
        ("status", "Approved", "Draft", 20),
    ]
    page = client.get("/contracts/1?done=saved").text
    assert "Alpha Vendor Inc." in page and "again until it is approved" in page
    assert (
        "Synthetic Manager" in page and "(empty)" not in page.split("History")[1][:50]
    )


def test_saving_without_changes_changes_nothing(db, monkeypatch):
    r = edit(client_for(monkeypatch, MANAGER), db)
    assert r.headers["location"] == "/contracts/1?done=same"
    assert row(db, 1)["version"] == 1 and row(db, 1)["status"] == "Approved"
    assert history(db) == []


def test_an_old_form_cannot_overwrite_a_newer_edit(db, monkeypatch):
    first = client_for(monkeypatch, MANAGER)
    second = client_for(monkeypatch, VP | {"department_ids": [CARDIOLOGY]})
    stale = form_for(db)  # both people open version 1
    assert edit(first, db, vendor="Newer Vendor").status_code == 303
    stale["vendor"] = "Older Vendor"
    stale["csrf_token"] = token(second)
    r = second.post("/contracts/1/edit", data=stale)
    assert r.status_code == 409 and "Someone else changed this contract" in r.text
    assert "Newer Vendor" in r.text  # the page shows the current details
    assert row(db, 1)["vendor"] == "Newer Vendor" and row(db, 1)["version"] == 2


def test_department_and_pdf_cannot_be_edited(db, monkeypatch):
    client = client_for(monkeypatch, MANAGER)
    edit(
        client,
        db,
        vendor="Changed",
        department_id="2",
        pdf_path="c3.pdf",
        status="Approved",
        created_by="1",
        version="1",
    )
    saved = row(db, 1)
    assert saved["vendor"] == "Changed"
    assert saved["department_id"] == 1 and saved["pdf_path"] == "c1.pdf"
    assert saved["created_by"] == 10 and saved["status"] == "Draft"


@pytest.mark.parametrize(
    "bad",
    [
        {"title": "  "},
        {"vendor": ""},
        {"contract_type": "x" * 51},
        {"services": ""},
        {"start_date": "not a date"},
        {"end_date": "2025-01-01"},  # before the start
        {"notice_period_days": "-5"},
        {"notice_period_days": "abc"},
        {"value": "lots"},
        {"value": "-1"},
        {"value": "99999999999"},
    ],
)
def test_a_bad_form_is_refused_and_keeps_what_was_typed(db, monkeypatch, bad):
    client = client_for(monkeypatch, MANAGER)
    r = edit(client, db, **{"vendor": "Typed Vendor", **bad})
    assert r.status_code == 400 and 'role="alert"' in r.text
    assert row(db, 1)["vendor"] == "Alpha Vendor" and row(db, 1)["version"] == 1
    if "vendor" not in bad:
        assert "Typed Vendor" in r.text
    assert history(db) == []


def test_text_is_escaped_in_the_page(db, monkeypatch):
    client = client_for(monkeypatch, MANAGER)
    edit(client, db, vendor="<script>alert(1)</script>")
    assert "<script>alert" not in client.get("/contracts/1").text


# --- Who may change things -------------------------------------------------------


@pytest.mark.parametrize("user", CANNOT_EDIT)
def test_roles_that_may_not_edit_are_refused(db, monkeypatch, user):
    client = client_for(monkeypatch, user)
    assert edit(client, db, vendor="Hacked").status_code == 403
    r = client.post(
        "/contracts/1/owner",
        data={"owner_user_id": "10", "csrf_token": token(client)},
    )
    assert r.status_code == 403
    assert (
        row(db, 1)["vendor"] == "Alpha Vendor" and row(db, 1)["owner_user_id"] is None
    )
    with pytest.raises(PermissionError):
        store.update_contract(user, 1, 1, dict.fromkeys(store.EDITABLE))
    with pytest.raises(PermissionError):
        store.set_owner(user, 1, 10)


def test_nobody_can_edit_a_contract_outside_their_scope(db, monkeypatch):
    for user, hidden in ((MANAGER, 3), (VP, 1)):
        client = client_for(monkeypatch, user)
        assert client.post(
            f"/contracts/{hidden}/edit", data={"csrf_token": "x"}
        ).status_code in (403, 404)
        before = row(db, hidden)
        r = client.get(f"/contracts/{hidden}")
        assert r.status_code == 404
        assert row(db, hidden) == before
    assert (
        store.update_contract(MANAGER, 3, 1, dict.fromkeys(store.EDITABLE)) == "missing"
    )
    assert store.set_owner(MANAGER, 3, 10) == "missing"


def test_forms_without_a_valid_token_are_refused(db, monkeypatch):
    client = client_for(monkeypatch, MANAGER)
    assert edit(client, db, with_token=False, vendor="Hacked").status_code == 403
    r = client.post(
        "/contracts/1/owner", data={"owner_user_id": "10", "csrf_token": "forged.value"}
    )
    assert r.status_code == 403
    assert (
        row(db, 1)["vendor"] == "Alpha Vendor" and row(db, 1)["owner_user_id"] is None
    )


def test_signed_out_people_are_sent_to_log_in(db, monkeypatch):
    client = client_for(monkeypatch, None)
    assert client.post("/contracts/1/edit", data={}).status_code == 303
    assert client.post("/contracts/1/owner", data={}).status_code == 303


# --- Owner -------------------------------------------------------------------------


def test_only_active_supervisors_of_the_department_are_offered(db, monkeypatch):
    page = client_for(monkeypatch, MANAGER).get("/contracts/1").text
    options = re.findall(r'<option value="(\d+)"', page)
    assert options == ["10"]  # not the inactive, other-department or Manager accounts
    assert "Sam Supervisor" in page and "Ivy Inactive" not in page


def test_an_owner_can_be_assigned_changed_and_cleared(db, monkeypatch):
    client = client_for(monkeypatch, MANAGER)

    def assign(value):
        return client.post(
            "/contracts/1/owner",
            data={"owner_user_id": value, "csrf_token": token(client)},
        )

    assert assign("10").headers["location"] == "/contracts/1?done=owner"
    assert row(db, 1)["owner_user_id"] == 10
    assert "Sam Supervisor" in client.get("/contracts/1").text
    assert assign("10").headers["location"] == "/contracts/1?done=same"
    assert assign("").status_code == 303 and row(db, 1)["owner_user_id"] is None
    assert history(db) == [
        ("owner", None, "Sam Supervisor", 20),
        ("owner", "Sam Supervisor", None, 20),
    ]
    # Changing the owner is not an edit: still Approved, same version.
    assert row(db, 1)["status"] == "Approved" and row(db, 1)["version"] == 1


@pytest.mark.parametrize("bad", ["11", "12", "13", "20", "999"])
def test_the_owner_must_be_an_active_supervisor_of_that_department(
    db, monkeypatch, bad
):
    client = client_for(monkeypatch, MANAGER)
    r = client.post(
        "/contracts/1/owner", data={"owner_user_id": bad, "csrf_token": token(client)}
    )
    assert r.status_code == 400 and "must be a Supervisor" in r.text
    assert row(db, 1)["owner_user_id"] is None and history(db) == []


@pytest.mark.parametrize("bad", ["abc", "-1", "1; DROP TABLE contracts", "9" * 12])
def test_a_garbled_owner_is_refused(db, monkeypatch, bad):
    client = client_for(monkeypatch, MANAGER)
    r = client.post(
        "/contracts/1/owner", data={"owner_user_id": bad, "csrf_token": token(client)}
    )
    assert r.status_code == 400 and row(db, 1)["owner_user_id"] is None


def test_at_a_glance_shows_vendor_and_dates_and_editors_get_the_new_heading(
    db, monkeypatch
):
    page = client_for(monkeypatch, MANAGER).get("/contracts/1").text
    glance = page.split("At a glance")[1].split("</dl>")[0]
    for text in ("Vendor", "Alpha Vendor", "Start date", "Jan 01, 2026"):
        assert text in glance
    assert "End date" in glance and "Dec 31, 2027" in glance
    assert "Pre Go-Live Feedback (Edit Contract Fields)" in page
    legal = client_for(monkeypatch, LEGAL).get("/contracts/1").text
    assert "Pre Go-Live Feedback" not in legal


def test_a_supervisor_reads_any_contract_in_the_department_but_cannot_change_it(
    db, monkeypatch
):
    client = client_for(monkeypatch, SUPERVISOR)
    assert client.get("/contracts/1").status_code == 200
    assert (
        client.get("/contracts/2").status_code == 200
    )  # same department, not their upload
    assert client.get("/contracts/3").status_code == 404  # another department
    for action, data in (
        ("edit", {"vendor": "Hacked", "version": "1"}),
        ("owner", {"owner_user_id": "10"}),
    ):
        r = client.post(f"/contracts/1/{action}", data={**data, "csrf_token": "x"})
        assert r.status_code == 403
    assert row(db, 1)["vendor"] == "Alpha Vendor"
