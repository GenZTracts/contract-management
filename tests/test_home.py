import re
import sqlite3
from datetime import date
from types import SimpleNamespace
import pytest
from fastapi.testclient import TestClient
from app import main
from db import queries
from tests.fake_auth_db import CORE_GROUPS


@pytest.fixture(autouse=True)
def ignore_local_settings(monkeypatch):
    # A developer's .env must not change which PDF folder the tests use.
    monkeypatch.delenv("PDF_BASE_DIR", raising=False)


def test_home_page_warns_only_when_the_database_is_down(monkeypatch):
    # Fake the query function so the test needs no SQL Server.
    monkeypatch.setattr(
        main,
        "get_first_department",
        lambda: {"department_id": 1, "name": "Synthetic Cardiology"},
    )
    monkeypatch.setattr(main, "current_user", lambda request: MANAGER)
    monkeypatch.setattr(main, "get_contracts", lambda user: [])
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


def core(role, user_id, department_id, **more):
    """A signed-in user as the login loader builds them: the role is their core group,
    which gives their permissions and whether they see every department."""
    permissions, everywhere = CORE_GROUPS.get(role, ((), False))
    return {
        "role": role,
        "user_id": user_id,
        "department_id": department_id,
        "permissions": sorted(permissions),
        "all_departments": everywhere,
        **more,
    }


SUPERVISOR = core("Supervisor", 10, 1)


MANAGER = core("Manager", 20, 1)


VP = core("VP", 30, 2)


CONTRACT_ADMIN = core("Contract Admin", 40, None)


USER_ADMIN = core("User Admin", 50, None)  # users only


LEGAL = core("Legal", 60, None)  # views everything


FINANCE = core("Finance", 70, None)  # views everything


OUTSIDERS = [
    None,
    USER_ADMIN,
    {"role": "Employee", "user_id": 10, "department_id": 1},
    {"role": "Super Admin", "user_id": 10, "department_id": 1},
    {"role": "Super VP", "user_id": 10, "department_id": 1},
    {"role": "supervisor", "user_id": 10, "department_id": 1},
]


EVERY_CONTRACT = {1, 2, 3, 4}


FACILITIES_CONTRACT = 4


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
        CREATE TABLE users (user_id INTEGER PRIMARY KEY, display_name TEXT);
        INSERT INTO users VALUES (10, 'Sam Supervisor'), (99, 'Pat Other');
        CREATE TABLE contracts (contract_id INTEGER PRIMARY KEY, title TEXT,
            department_id INTEGER, created_by INTEGER, status TEXT, value REAL);
        INSERT INTO departments VALUES (1, 'Cardiology Test'), (2, 'Radiology Test'), (3, 'Facilities');
        INSERT INTO contracts VALUES (1, 'Alpha Lease', 1, 10, 'Draft', 1),
            (2, 'Bravo Supplies', 1, 99, 'Draft', 2),
            (3, 'Charlie Service', 2, 99, 'Draft', 3),
            (4, 'Delta Boilers', 3, 99, 'Draft', 4);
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
        ("Manager", {"view", "upload", "approve", "edit"}),
        ("VP", {"view", "upload", "approve", "edit"}),
        ("Contract Admin", {"view", "upload", "approve", "edit"}),
        ("Legal", {"view"}),
        ("Finance", {"view"}),
        ("User Admin", set()),  # manages users only
        ("Employee", set()),
        (None, set()),
    ],
)
def test_what_each_role_may_do(role, allowed):
    # can() reads only the person's permissions (from their groups), never the role name.
    assert {a for a in queries.ACTIONS if queries.can(core(role, 1, None), a)} == allowed
    assert not any(queries.can({"role": role}, a) for a in queries.ACTIONS)


def test_what_each_role_sees(db):
    assert seen(SUPERVISOR) == {1, 2}  # their department, like a Manager
    assert seen(MANAGER) == {1, 2}  # their department
    assert seen(VP) == {3}
    for user in (CONTRACT_ADMIN, LEGAL, FINANCE):
        assert seen(user) == EVERY_CONTRACT
    for user in OUTSIDERS:
        assert seen(user) == set()
    assert seen({**MANAGER, "department_id": None}) == set()
    assert queries.get_contract(MANAGER, 3) is None
    assert queries.get_contract(MANAGER, 1)["title"] == "Alpha Lease"


@pytest.mark.parametrize("user", [LEGAL, FINANCE, *OUTSIDERS])
def test_who_may_not_upload(db, user):
    with pytest.raises(PermissionError):
        queries.upload_contract(user, "Echo", 1)
    assert db.execute("SELECT COUNT(*) FROM contracts").fetchone()[0] == 4


def test_upload_creates_a_draft_the_uploader_can_see(db):
    new_id = queries.upload_contract(SUPERVISOR, "Echo", 1, {"value": 500})
    assert row(db, new_id) == ("Echo", "Draft", 500)
    assert new_id in seen(SUPERVISOR)
    with pytest.raises(PermissionError):  # not their department
        queries.upload_contract(SUPERVISOR, "Foxtrot", 2)
    assert queries.upload_contract(CONTRACT_ADMIN, "Foxtrot", 2) in seen(VP)


@pytest.mark.parametrize("user,own,other", [(MANAGER, 1, 2), (VP, 2, 1)])
def test_managers_and_vps_upload_only_into_their_own_department(db, user, own, other):
    assert queries.upload_contract(user, "Golf", own) in seen(user)
    with pytest.raises(PermissionError):
        queries.upload_contract(user, "Hotel", other)


@pytest.mark.parametrize("user", [SUPERVISOR, LEGAL, FINANCE, *OUTSIDERS])
def test_who_may_not_approve(db, user):
    with pytest.raises(PermissionError):
        queries.approve_contract(user, 1)
    assert row(db, 1)[1] == "Draft"


@pytest.mark.parametrize("user", [SUPERVISOR, LEGAL, FINANCE, *OUTSIDERS])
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


def test_a_contract_admin_approves_only_facilities_contracts(db):
    assert queries.approve_contract(CONTRACT_ADMIN, 1) is False
    assert queries.approve_contract(CONTRACT_ADMIN, 3) is False
    assert row(db, 1)[1] == "Draft" and row(db, 3)[1] == "Draft"
    assert queries.approve_contract(CONTRACT_ADMIN, FACILITIES_CONTRACT) is True
    assert row(db, FACILITIES_CONTRACT)[1] == "Approved"


def test_a_contract_admin_may_edit_any_contract(db):
    assert queries.edit_contract(CONTRACT_ADMIN, 3, "Changed") is True


def test_an_edited_contract_needs_approval_again(db):
    queries.approve_contract(MANAGER, 1)
    assert queries.edit_contract(CONTRACT_ADMIN, 1, "Changed", {"value": 9}) is True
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
    assert listed(home_as(monkeypatch, SUPERVISOR)) == {"Alpha", "Bravo"}
    assert listed(home_as(monkeypatch, MANAGER)) == {"Alpha", "Bravo"}
    assert listed(home_as(monkeypatch, VP)) == {"Charlie"}
    assert listed(home_as(monkeypatch, CONTRACT_ADMIN)) == {"Alpha", "Bravo", "Charlie"}
    page = home_as(monkeypatch, OUTSIDERS[2])
    assert "does not have access" in page and not listed(page)
    page = home_as(monkeypatch, USER_ADMIN)  # sees no contracts and no contract tabs
    assert "/approvals" not in page and "/access" in page and not listed(page)
    assert 'aria-label="Main"' not in page
    monkeypatch.setattr(main, "current_user", lambda request: None)
    response = TestClient(main.app).get("/contracts", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/login"


def test_the_user_comes_only_from_the_login_module():
    from app import auth

    assert main.current_user is auth.current_user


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
        (SUPERVISOR, {1, 2}),
        (MANAGER, {1, 2}),
        (VP, {3}),
        (CONTRACT_ADMIN, {1, 2, 3}),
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
    assert get_pdf(monkeypatch, CONTRACT_ADMIN, 1).status_code == 404


def test_each_listed_contract_links_to_its_pdf(pdfs, monkeypatch):
    page = home_as(monkeypatch, MANAGER)
    assert 'href="/contracts/1/pdf"' in page and 'href="/contracts/2/pdf"' in page
    assert "/contracts/3/pdf" not in page


VENDORS = "Pinewood|Quartz|Rosewood"


@pytest.fixture
def detailed(db, monkeypatch):
    """The three contracts with the details the list and charts use."""
    for column in ("vendor", "contract_type", "start_date", "end_date"):
        db.execute(f"ALTER TABLE contracts ADD COLUMN {column} TEXT")
    rows = [
        (1, "Pinewood Co", "supplies", "2025-01-01", "2026-01-31", 100),
        (2, "Quartz Co", "consulting", "2025-01-01", "2026-12-20", 200),
        (3, "Rosewood Co", "maintenance", "2025-01-01", "2030-01-01", 300),
    ]
    for contract_id, *values in rows:
        db.execute(
            "UPDATE contracts SET vendor = ?, contract_type = ?,"
            " start_date = ?, end_date = ?, value = ? WHERE contract_id = ?",
            (*values, contract_id),
        )
    db.execute("UPDATE contracts SET status = 'Approved'")  # only approved ones are counted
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


def test_the_home_page_has_no_banner_but_the_other_tabs_keep_theirs(
    detailed, monkeypatch
):
    home = open_page(monkeypatch, MANAGER, "/")
    assert "page-hero" not in home
    assert "easy to find" not in home and "how many days are left" not in home
    for path in ("/contracts", "/dashboard"):
        assert "page-hero" in open_page(monkeypatch, MANAGER, path)


@pytest.mark.parametrize(
    "user,allowed",
    [
        (SUPERVISOR, {"Pinewood", "Quartz"}),
        (MANAGER, {"Pinewood", "Quartz"}),
        (VP, {"Rosewood"}),
        (CONTRACT_ADMIN, {"Pinewood", "Quartz", "Rosewood"}),
        (LEGAL, {"Pinewood", "Quartz", "Rosewood"}),
        (FINANCE, {"Pinewood", "Quartz", "Rosewood"}),
        (USER_ADMIN, set()),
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
        page = open_page(monkeypatch, CONTRACT_ADMIN, "/contracts" + query)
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
    detailed.execute(
        "UPDATE contracts SET status = 'Approved'"
    )  # two charts count approved only
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/dashboard")
    for heading in (
        "Contracts by status",
        "Value by contract type",
        "Contracts ending each year",
        "Biggest contracts",
        "Gifford Contracts Heat Map",
    ):
        assert heading in page
    assert page.count("<svg") >= 3


def test_dashboard_copes_with_one_contract_or_none(detailed, monkeypatch):
    assert "Biggest contracts" in open_page(monkeypatch, VP, "/dashboard")
    nobody = {
        **SUPERVISOR,
        "user_id": 555,
        "department_id": 999,
    }  # a department with no contracts
    page = open_page(monkeypatch, nobody, "/dashboard")
    assert (
        "My department&#39;s contracts" in page and "No spend data" in page
    )  # an empty dashboard, not an error


def test_home_tab_lists_the_contracts_pending_approval(detailed, monkeypatch):
    detailed.execute("UPDATE contracts SET status = 'Draft' WHERE contract_id = 2")
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/")
    waiting = page.split('id="pending-approval"')[1]
    assert (
        "Quartz" in waiting and "Rosewood" not in waiting
    )  # only Quartz is still a Draft


def test_home_tab_has_no_next_to_expire_panel_and_no_role_summary_line(
    detailed, monkeypatch
):
    for user in (CONTRACT_ADMIN, MANAGER, SUPERVISOR):
        page = open_page(monkeypatch, user, "/")
        assert "Next contracts to expire" not in page
        assert "next-to-expire" not in page
        assert "you can:" not in page and "Contracts visible" not in page
    from app.home_summary import build_summary

    assert "upcoming" not in build_summary([])


def test_select_all_only_ticks_the_boxes(detailed, monkeypatch):
    path = "/?department=Radiology+Test"
    page = open_page(monkeypatch, CONTRACT_ADMIN, path)
    assert 'name="select_all"' in page and "Radiology Test" in page
    # The button sends the boxes plus the filter that was last applied.
    after = open_page(
        monkeypatch, CONTRACT_ADMIN, "/?select_all=1&applied=Radiology+Test"
    )
    boxes = re.findall(r'<input[^>]*type="checkbox"[^>]*name="department"[^>]*>', after)
    assert len(boxes) >= 2 and all("checked" in box for box in boxes)
    assert '<details class="position-relative" open>' in after  # menu stays open
    assert re.search(r"Departments:\s+Radiology Test", after)  # nothing was applied
    assert "$600 in total value" not in after


def test_pending_contracts_show_their_workflow_status(detailed, monkeypatch):
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/")
    assert "In progress: Review (Department VP)" in page and "Sample" in page
    assert "Declined by Department VP" in page and "The requestor was notified." in page
    assert "Waiting on IT, Budget / finance" in page
    assert "Pre-contract approval" in page and "Contract workflow" in page


def test_cards_pass_the_chosen_department_on_to_the_contract_list(
    detailed, monkeypatch
):
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/?department=Radiology+Test")
    for href in (
        'href="/contracts?department=Radiology%20Test"',
        'href="/contracts?status=expired&amp;department=Radiology%20Test"',
        'href="/contracts?status=soon&amp;department=Radiology%20Test"',
        'href="/contracts?status=ok&amp;department=Radiology%20Test"',
    ):
        assert href in page


def test_filtered_cards_open_a_list_with_both_the_status_and_the_department(
    detailed, monkeypatch
):
    def rows(query):
        page = open_page(monkeypatch, CONTRACT_ADMIN, "/contracts" + query)
        if "<tbody>" not in page:
            return []
        return re.findall(VENDORS, page.split("<tbody>")[1])

    # Pinewood (expired) and Quartz (coming due) are Cardiology; Rosewood (active) is Radiology.
    assert rows("?status=expired&department=Cardiology+Test") == ["Pinewood"]
    assert rows("?status=expired&department=Radiology+Test") == []
    assert rows("?status=ok&department=Radiology+Test") == ["Rosewood"]
    assert rows("?department=Cardiology+Test") == ["Pinewood", "Quartz"]
    both = "&department=Cardiology+Test&department=Radiology+Test"
    assert rows("?status=expired" + both) == ["Pinewood"]
    assert rows("?" + both[1:]) == ["Pinewood", "Quartz", "Rosewood"]


def test_the_contract_list_keeps_several_chosen_departments(detailed, monkeypatch):
    page = open_page(
        monkeypatch,
        CONTRACT_ADMIN,
        "/contracts?department=Cardiology+Test&department=Radiology+Test",
    )
    assert "Cardiology Test, Radiology Test" in page
    # once in the search form and once in the "show N per page" form
    assert page.count('type="hidden" name="department"') == 4


@pytest.mark.parametrize(
    "user,heading,breakdown",
    [
        (SUPERVISOR, "My department&#39;s contracts", "Spending by contract type"),
        (MANAGER, "My department&#39;s contracts", "Spending by supervisor"),
        ({**VP, "department_ids": [2, 3]}, "My departments&#39; contracts", "Gifford Contracts Heat Map"),
        (CONTRACT_ADMIN, "All contracts", "Gifford Contracts Heat Map"),
        (LEGAL, "All contracts", "Gifford Contracts Heat Map"),
        (FINANCE, "All contracts", "Gifford Contracts Heat Map"),
    ],
)
def test_each_role_gets_its_own_dashboard_view(
    detailed, monkeypatch, user, heading, breakdown
):
    page = open_page(monkeypatch, user, "/dashboard")
    assert heading in page and breakdown in page
    assert "Total contract value" in page and "Coming due within 30 days" in page


def test_manager_dashboard_groups_spending_by_who_loaded_it(detailed, monkeypatch):
    page = open_page(monkeypatch, MANAGER, "/dashboard")
    assert (
        "Sam Supervisor" in page and "Pat Other" in page
    )  # Alpha by user 10, Bravo by user 99


def test_the_department_filter_is_only_for_roles_that_see_several_departments(
    detailed, monkeypatch
):
    assert (
        'name="department"'
        not in open_page(monkeypatch, SUPERVISOR, "/dashboard").split(
            'class="chart-grid"'
        )[0]
    )
    page = open_page(
        monkeypatch, CONTRACT_ADMIN, "/dashboard?department=Cardiology+Test"
    )
    assert "Showing: Cardiology Test." in page
    # a department the person cannot see is ignored, never an error or a leak
    page = open_page(monkeypatch, VP, "/dashboard?department=Cardiology+Test")
    assert "Showing: Cardiology Test." not in page


def test_home_cards_show_counts_and_the_dollar_value_of_each_status(
    detailed, monkeypatch
):
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/")
    assert "Welcome, " in page
    assert "$600 in total value" in page  # 100 + 200 + 300
    assert "$100 ended before today" in page  # Pinewood
    assert "$200 ends within 30 days" in page  # Quartz
    assert "$300 ends later than that" in page  # Rosewood


def test_home_cards_link_to_the_matching_contract_list(detailed, monkeypatch):
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/")
    for href in (
        'href="/contracts"',
        'href="/contracts?status=expired"',
        'href="/contracts?status=soon"',
        'href="/contracts?status=ok"',
    ):
        assert href in page


def test_home_department_filter_narrows_the_numbers(detailed, monkeypatch):
    all_depts = open_page(monkeypatch, CONTRACT_ADMIN, "/")
    assert (
        'name="department"' in all_depts
        and "Departments:" in all_depts
        and "All" in all_depts
    )
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/?department=Radiology+Test")
    assert "$300 in total value" in page  # only Rosewood is in Radiology
    assert "Departments:\n        Radiology Test" in page


def test_every_box_ticked_is_no_filter_and_unknown_names_are_ignored(
    detailed, monkeypatch
):
    both = "/?department=Cardiology+Test&department=Radiology+Test"
    assert "$600 in total value" in open_page(monkeypatch, CONTRACT_ADMIN, both)
    assert "$600 in total value" in open_page(
        monkeypatch, CONTRACT_ADMIN, "/?department=Nope"
    )


def test_the_department_filter_is_hidden_with_one_department(detailed, monkeypatch):
    page = open_page(monkeypatch, VP, "/")  # the VP sees Radiology only
    assert 'name="department"' not in page
    assert "$300 in total value" in page


def test_home_summary_functions():
    from app.home_summary import build_summary, pending_approval

    def row(label, headline, value, status="Approved", end=date(2027, 1, 1)):
        return {
            "contract_id": 1,
            "vendor": "V",
            "title": "T",
            "contract_type": "x",
            "status": status,
            "value": value,
            "start_date": date(2026, 1, 1),
            "end_date": end,
            "state": {"label": label, "headline": headline},
        }

    rows = [
        row("Expired", "Expired 3 days ago", 10, end=date(2026, 1, 2)),
        row("Active", "100 days left", 20, status="Draft"),
        row("Coming due", "5 days left", 30, end=date(2026, 12, 10)),
    ]
    summary = build_summary(rows)
    # The Draft ($20) is waiting for approval, so it is not in the totals.
    assert summary["total"] == 2 and summary["total_value"] == "$40"
    assert summary["status_counts"] == {"Expired": 1, "Coming due": 1, "Active": 0}
    assert pending_approval(rows)["count"] == 1
    assert build_summary([])["total_value"] == "$0"


def test_pending_status_is_a_tracker_with_colours_per_stage(detailed, monkeypatch):
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/")
    assert 'class="tracker"' in page
    assert "tr-step tr-done" in page and "tr-step tr-current" in page
    assert "tr-step tr-waiting" in page and "tr-step tr-declined" in page
    # In a parallel step, reviewers who have not answered are amber.
    assert "tr-member tr-m-pending" in page and "tr-member tr-m-approved" in page


def test_home_shows_the_compliance_and_risk_tiles(detailed, monkeypatch):
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/")
    for label in (
        "Required BAA compliance",
        "Missing required BAAs",
        "Expired insurance certificates",
        "Security reviews pending",
        "High-risk contracts",
        "Contracts without owners",
    ):
        assert label in page
    assert "risk-tile risk-good" in page and "risk-tile risk-bad" in page


def test_expand_and_collapse_all_need_no_reload(detailed, monkeypatch):
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/")
    # [-] is a form reset and [+] is a label for a hidden checkbox: no links, no reload,
    # so the page never jumps.
    assert 'type="reset"' in page and 'aria-label="Collapse all"' in page
    assert 'for="pp1"' in page and "expand=all" not in page
    # every tracker has its own round-0 box, so each can still be opened by hand
    assert page.count('id="wf-x0-') >= 5
    assert "<details" not in page.split('id="pending-approval"')[1].split("</section>")[0]


def test_home_totals_count_approved_contracts_only():
    from app.home_summary import build_summary

    def row(status, value):
        return {
            "contract_id": 1, "vendor": "V", "title": "T", "contract_type": "x",
            "status": status, "value": value, "start_date": date(2026, 1, 1),
            "end_date": date(2028, 1, 1), "state": {"label": "Active", "headline": "x"},
        }

    summary = build_summary([row("Approved", 100), row("Draft", 5000), row("Rejected", 700)])
    assert summary["total"] == 1 and summary["total_value"] == "$100"
    assert summary["pending"]["count"] == 1  # the Draft is still listed as waiting


@pytest.mark.parametrize("user", [SUPERVISOR, MANAGER, VP, CONTRACT_ADMIN])
def test_the_dashboard_shows_each_graph_only_once(detailed, monkeypatch, user):
    detailed.execute("UPDATE contracts SET status = 'Approved'")
    page = open_page(monkeypatch, user, "/dashboard")
    for heading in (
        "Contracts by status",
        "Contracts ending each year",
        "Biggest contracts",
        "Gifford Contracts Heat Map",
    ):
        assert page.count(f">{heading}</h3>") == 1, heading
    for removed in (
        "Contract value by department",
        "Contracts per department",
        "Spend over time by department",
        "Spending by department",
        "Share of each department",
        "Total spending over time",
        "Value in force over time",
        "Needs attention",
    ):
        assert removed not in page, removed
    # A Supervisor's value by contract type is their bars; everyone else gets the pie.
    by_type = page.count(">Spending by contract type</h2>") + page.count(
        ">Value by contract type</h3>"
    )
    assert by_type == 1


def test_there_is_one_dashboard_tab_and_no_statistics_tab(detailed, monkeypatch):
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/dashboard")
    assert 'href="/dashboard"' in page and 'href="/stats"' not in page
    assert ">Statistics<" not in page


def test_the_old_statistics_address_goes_to_the_dashboard():
    response = TestClient(main.app).get("/stats", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/dashboard"


def test_the_department_filter_applies_to_every_chart(detailed, monkeypatch):
    detailed.execute("UPDATE contracts SET status = 'Approved'")
    everything = open_page(monkeypatch, CONTRACT_ADMIN, "/dashboard")
    assert "Cardiology Test" in everything and vendors(everything) == {
        "Pinewood",
        "Quartz",
        "Rosewood",
    }
    narrowed = open_page(
        monkeypatch, CONTRACT_ADMIN, "/dashboard?department=Radiology+Test"
    )
    charts = narrowed.split('action="/dashboard"')[1].split("</form>", 1)[
        1
    ]  # below the filter
    assert "Radiology Test" in charts and "Cardiology Test" not in charts
    assert vendors(charts) == {"Rosewood"}  # biggest contracts and so on
    assert 'class="donut-total" x="90" y="92" text-anchor="middle">1<' in charts


def test_the_department_filter_is_checkboxes(detailed, monkeypatch):
    def boxes(path):
        page = open_page(monkeypatch, CONTRACT_ADMIN, path)
        assert "<select" not in page.split('action="/dashboard"')[1].split("</form>")[0]
        return re.findall(
            r'name="department" value="([^"]+)" id="[^"]+"\s*(checked)?>', page
        )

    assert boxes("/dashboard") == [
        ("Cardiology Test", "checked"),
        ("Radiology Test", "checked"),
    ]
    assert boxes("/dashboard?department=Radiology+Test") == [
        ("Cardiology Test", ""),
        ("Radiology Test", "checked"),
    ]
    both = "/dashboard?department=Cardiology+Test&department=Radiology+Test"
    assert "Showing: All departments." in open_page(monkeypatch, CONTRACT_ADMIN, both)


def test_the_dashboard_has_no_permissions_line(detailed, monkeypatch):
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/dashboard")
    assert "you can:" not in page and "Contracts visible" not in page


def test_graph_descriptions_are_hover_tooltips_not_subtitles(detailed, monkeypatch):
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/dashboard")
    assert "More charts" not in page
    assert "chart-note" not in page and not re.search(r"<figcaption>.*?<p>", page, re.S)
    # one tooltip for each described graph, tied to its title
    ids = re.findall(r'class="tip" role="tooltip" id="([^"]+)"', page)
    assert len(ids) == len(set(ids)) == 5
    for tip in ids:
        assert f'aria-describedby="{tip}"' in page
    assert "How many contracts are active, coming due or expired." in page


def test_tooltips_are_hidden_until_hovered():
    css = (main.APP_DIR / "static" / "css" / "dashboard.css").read_text()
    assert re.search(r"\.tip \{[^}]*visibility: hidden;", css)
    assert ".tip-title:hover + .tip" in css


def test_the_department_filter_is_a_dropdown_of_checkboxes(detailed, monkeypatch):
    def form(path):
        page = open_page(monkeypatch, CONTRACT_ADMIN, path)
        return page.split('action="/dashboard"')[1].split("</form>")[0]

    closed = form("/dashboard")
    assert (
        "<details" in closed
        and "<details open" not in closed
        and "<select" not in closed
    )
    assert (
        closed.index("<summary")
        < closed.index('type="checkbox"')
        < closed.index("</details>")
    )
    summary = closed.split("<summary")[1].split("</summary>")[0]
    assert "Departments:" in summary and "All" in summary
    assert (
        "Radiology Test"
        in form("/dashboard?department=Radiology+Test")
        .split("<summary")[1]
        .split("</summary>")[0]
    )


def test_tooltips_are_sage_with_black_text():
    css = (main.APP_DIR / "static" / "css" / "dashboard.css").read_text()
    tip = re.search(r"\.tip \{([^}]*)\}", css)[1]
    assert "background: var(--tint-strong)" in tip and "color: black;" in tip


def test_only_the_dashboard_title_loses_the_green_box(detailed, monkeypatch):
    assert 'class="page-hero page-hero-plain"' in open_page(
        monkeypatch, CONTRACT_ADMIN, "/dashboard"
    )
    assert "page-hero-plain" not in open_page(monkeypatch, CONTRACT_ADMIN, "/")
    css = (main.APP_DIR / "static" / "css" / "dashboard.css").read_text()
    rule = re.search(r"\.page-hero\.page-hero-plain \{([^}]*)\}", css)[1]
    assert "background: none" in rule and "color: var(--brand)" in rule


def test_the_top_bar_stays_visible_when_scrolling():
    css = (main.APP_DIR / "static" / "css" / "app.css").read_text()
    rule = re.search(r"\n\.app-header \{([^}]*)\}", css)[1]
    assert "position: sticky" in rule and "top: 0" in rule and "z-index" in rule





def test_expired_is_red_on_the_dashboard(detailed, monkeypatch):
    css = (main.APP_DIR / "static" / "css" / "dashboard.css").read_text()
    assert "--lv-expired: var(--bad-line);" in css
    assert ".stat-expired { border-top-color: var(--bad-line); }" in css
    assert "dashboard.css" in open_page(monkeypatch, CONTRACT_ADMIN, "/dashboard")
    for path in ("/", "/contracts"):
        assert "dashboard.css" not in open_page(monkeypatch, CONTRACT_ADMIN, path)


def test_pending_approval_pages_default_to_five_with_a_size_menu():
    from app.home_summary import PENDING_PAGE_SIZES, paginate

    assert PENDING_PAGE_SIZES == ["5", "10", "20", "50", "all"]
    rows = list(range(12))
    assert paginate(rows, 1, "")["rows"] == [0, 1, 2, 3, 4]  # default 5
    assert paginate(rows, 3, "5")["rows"] == [10, 11] and paginate(rows, 3, "5")["pages"] == 3
    assert len(paginate(rows, 1, "10")["rows"]) == 10 and paginate(rows, 2, "10")["rows"] == [10, 11]
    assert paginate(rows, 1, "all")["rows"] == rows and paginate(rows, 1, "all")["pages"] == 1
    # Anything odd falls back to something real instead of an error.
    assert paginate(rows, "x", "7")["page"] == 1 and paginate(rows, "x", "7")["per_page"] == "5"
    assert paginate(rows, 99, "5")["page"] == 3
    empty = paginate([], 1, "5")
    assert empty["pages"] == 1 and empty["first_shown"] == 0 and empty["last_shown"] == 0


def test_pending_approval_pager_sits_above_the_box_and_reuses_the_contracts_pager(
    detailed, monkeypatch
):
    first = open_page(monkeypatch, CONTRACT_ADMIN, "/")
    before_box = first.split('id="pending-approval"')[0]
    # The Contracts page's own pager markup, above the Pending approval box.
    assert 'aria-label="Pending approval pages"' in before_box
    assert 'name="per_page"' in before_box and 'rel="next"' in before_box
    for size in ("5 per page", "10 per page", "20 per page", "50 per page", "All "):
        assert size in before_box
    box = first.split('id="pending-approval"')[1]
    assert box.count('class="pending-item"') == 5
    assert "1&ndash;5 of" in before_box

    second = open_page(monkeypatch, CONTRACT_ADMIN, "/?page=2")
    assert 'rel="prev"' in second.split('id="pending-approval"')[0]

    ten = open_page(monkeypatch, CONTRACT_ADMIN, "/?per_page=10")
    assert ten.split('id="pending-approval"')[1].count('class="pending-item"') > 5
    everything = open_page(monkeypatch, CONTRACT_ADMIN, "/?per_page=all")
    assert 'rel="next"' not in everything.split('id="pending-approval"')[0]


def test_pending_approval_pager_keeps_the_department_filter(detailed, monkeypatch):
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/?department=Radiology+Test&per_page=5")
    pager = page.split('id="pending-approval"')[0]
    assert 'name="department" value="Radiology Test"' in pager


def test_contracts_page_pager_is_unchanged(detailed, monkeypatch):
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/contracts")
    assert 'aria-label="Contract pages"' in page and "10 per page" in page
    assert 'action="/contracts"' in page


def test_the_four_boxes_start_with_total_contract_value(detailed, monkeypatch):
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/dashboard")
    boxes = page.split('aria-label="Contract statistics"')[1].split("</section>")[0]
    assert re.findall(r'class="stat-label">([^<]+)<', boxes) == [
        "Total contract value",
        "Active contracts",
        "Coming due within 30 days",
        "Expired contracts",
    ]
