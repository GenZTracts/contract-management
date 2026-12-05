import re

import pytest

from app import main
from db import queries
from tests import helpers
from tests.helpers import CARDIOLOGY, RADIOLOGY, USERS, logged_in_client


def _user(key):
    return {k: v for k, v in USERS[key].items()}


# --- The rule itself ----------------------------------------------------------


@pytest.mark.parametrize("role", ["Admin", "Legal", "Finance"])
@pytest.mark.parametrize("department_id", [None, CARDIOLOGY])
def test_global_roles_see_everything(role, department_id):
    user = {"role": role, "department_id": department_id}

    assert queries.visibility_condition(user) == ("1 = 1", ())


@pytest.mark.parametrize("role", ["Department Head", "Employee"])
def test_department_roles_see_only_their_department(role):
    user = {"role": role, "department_id": RADIOLOGY}

    assert queries.visibility_condition(user) == ("c.department_id = ?", (RADIOLOGY,))
    assert queries.visibility_condition(user, "d.department_id") == (
        "d.department_id = ?",
        (RADIOLOGY,),
    )


@pytest.mark.parametrize(
    "user",
    [
        {"role": "Employee", "department_id": None},
        {"role": "Department Head", "department_id": None},
        {"role": "Janitor", "department_id": CARDIOLOGY},
        {"role": None, "department_id": CARDIOLOGY},
        {},
        None,
    ],
)
def test_everyone_else_sees_nothing(user):
    assert queries.visibility_condition(user) == ("1 = 0", ())


def test_department_id_is_a_parameter_never_in_the_sql():
    sql, params = queries.visibility_condition({"role": "Employee", "department_id": 42})

    assert "42" not in sql
    assert params == (42,)


def test_column_must_be_a_known_constant():
    with pytest.raises(ValueError):
        queries.visibility_condition({"role": "Admin"}, "1; DROP TABLE contracts;--")


# --- Every contract query uses it ----------------------------------------------


class _Cursor:
    def __init__(self, log):
        self.log = log

    def execute(self, sql, *params):
        self.log.append((" ".join(sql.split()), params))
        return self

    def fetchone(self):
        return None

    def fetchall(self):
        return []


class _Conn:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return _Cursor(self.log)


EMPLOYEE = {"role": "Employee", "department_id": 7}
ADMIN = {"role": "Admin", "department_id": None}


@pytest.mark.parametrize(
    "call,expected_params",
    [
        (lambda: queries.list_contracts(EMPLOYEE), (7,)),
        (lambda: queries.list_contracts(EMPLOYEE, "expired"), (7,)),
        (lambda: queries.get_contract(EMPLOYEE, 5), (5, 7)),
        (lambda: queries.get_contract_pdf_path(EMPLOYEE, 5), (5, 7)),
        (lambda: queries.list_departments_with_counts(EMPLOYEE), (7,)),
    ],
)
def test_scoped_queries_bind_the_department_as_a_parameter(monkeypatch, call, expected_params):
    log = []
    monkeypatch.setattr(queries, "get_connection", lambda: _Conn(log))

    call()

    sql, params = log[0]
    assert "department_id = ?" in sql
    assert params == expected_params
    assert "7" not in sql


def test_counts_query_is_scoped_and_still_uses_database_date(monkeypatch):
    log = []
    monkeypatch.setattr(queries, "get_connection", lambda: _Conn(log))
    monkeypatch.setattr(_Cursor, "fetchone", lambda self: helpers.Row(active=0, expired=0, coming_due=0))

    queries.get_contract_counts(EMPLOYEE)

    sql, params = log[0]
    assert "WHERE c.department_id = ?" in sql
    assert "GETDATE()" in sql
    assert params == (7,)


def test_category_filter_is_combined_with_visibility(monkeypatch):
    log = []
    monkeypatch.setattr(queries, "get_connection", lambda: _Conn(log))

    queries.list_contracts(EMPLOYEE, "coming_due")

    sql, _ = log[0]
    assert "WHERE c.department_id = ? AND c.end_date >=" in sql


def test_global_role_queries_have_no_department_parameter(monkeypatch):
    log = []
    monkeypatch.setattr(queries, "get_connection", lambda: _Conn(log))

    queries.list_contracts(ADMIN)
    queries.get_contract(ADMIN, 5)

    assert log[0][1] == ()
    assert log[1][1] == (5,)


# --- Through the real routes and queries (fake contracts table) ------------------


@pytest.fixture
def as_user(monkeypatch):
    helpers.install_fake_contracts(monkeypatch)

    def make(key):
        return logged_in_client(monkeypatch, key)

    return make


def _list_ids(html):
    return sorted(int(i) for i in re.findall(r'href="/contracts/(\d+)"', html))


def test_employee_list_shows_only_own_department(as_user):
    html = as_user("employee").get("/contracts").text

    assert _list_ids(html) == [10, 11]
    assert "Radio Test Co." not in html
    assert "All contracts (2)" in html


def test_employee_cannot_open_other_departments_detail_page(as_user):
    client = as_user("employee")

    assert client.get("/contracts/10").status_code == 200
    other = client.get("/contracts/20")

    assert other.status_code == 404
    assert "Radio Test Co." not in other.text


def test_forbidden_contract_looks_exactly_like_a_missing_one(as_user):
    client = as_user("employee")

    forbidden = client.get("/contracts/20")
    missing = client.get("/contracts/9999")

    assert forbidden.status_code == missing.status_code == 404
    assert forbidden.text == missing.text


def test_employee_cannot_fetch_other_departments_pdf(as_user, tmp_path, monkeypatch):
    base = tmp_path / "share"
    base.mkdir()
    for name in ("cardio.pdf", "radio.pdf"):
        (base / name).write_bytes(b"%PDF-1.4 synthetic")
    monkeypatch.setenv("PDF_BASE_DIR", str(base))
    client = as_user("employee")

    assert client.get("/contracts/10/pdf").status_code == 200
    assert client.get("/contracts/20/pdf").status_code == 404
    assert client.get("/contracts/20/pdf").text == client.get("/contracts/9999/pdf").text


def test_employee_counts_only_cover_own_department(as_user):
    html = as_user("employee").get("/").text

    assert 'id="card-active"' in html
    active = re.search(r'id="card-active".*?display-6">(\d+)<', html, re.S).group(1)
    assert active == "2"  # Cardiology has 2 contracts; Radiology's 1 is not counted


def test_departments_card_shows_only_own_department(as_user):
    html = as_user("employee").get("/").text
    section = html[html.index('id="departments"') :]

    assert "Synthetic Cardiology" in section
    assert "Synthetic Radiology" not in section
    assert "Synthetic Pharmacy" not in section


def test_second_department_employee_sees_the_other_one(as_user):
    client = as_user("employee_rad")

    assert _list_ids(client.get("/contracts").text) == [20]
    assert client.get("/contracts/10").status_code == 404
    assert client.get("/contracts/20").status_code == 200


def test_department_head_sees_the_same_as_an_employee_for_now(as_user):
    assert _list_ids(as_user("head").get("/contracts").text) == [10, 11]
    assert as_user("head").get("/contracts/20").status_code == 404


@pytest.mark.parametrize("key", ["admin", "legal", "finance"])
def test_global_roles_see_all_contracts(as_user, key):
    client = as_user(key)

    assert _list_ids(client.get("/contracts").text) == [10, 11, 20]
    assert client.get("/contracts/10").status_code == 200
    assert client.get("/contracts/20").status_code == 200
    html = client.get("/").text
    assert 'id="card-active"' in html
    assert re.search(r'id="card-active".*?display-6">3<', html, re.S)
    section = html[html.index('id="departments"') :]
    for name in ("Synthetic Cardiology", "Synthetic Radiology", "Synthetic Pharmacy"):
        assert name in section


def test_user_with_no_department_and_no_global_role_sees_nothing(as_user):
    client = as_user("nodept")

    assert "No contracts found." in client.get("/contracts").text
    assert client.get("/contracts/10").status_code == 404
    assert client.get("/contracts/20/pdf").status_code == 404
    html = client.get("/").text
    assert "No departments yet." in html
    assert re.search(r'id="card-active".*?display-6">0<', html, re.S)


def test_filtered_list_is_also_scoped(as_user):
    client = as_user("employee")

    response = client.get("/contracts?category=active")

    assert response.status_code == 200
    assert "Radio Test Co." not in response.text


def test_main_routes_pass_the_session_user_to_the_queries(monkeypatch):
    client = logged_in_client(monkeypatch, "employee")
    seen = []
    monkeypatch.setattr(main, "get_contract", lambda user, cid: seen.append(user) or None)

    client.get("/contracts/10")

    assert seen[0]["user_id"] == USERS["employee"]["user_id"]
    assert "password_hash" not in seen[0]
