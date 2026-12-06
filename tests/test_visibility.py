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
        (lambda: queries.list_contracts(EMPLOYEE), (7, 0, queries.PAGE_SIZE)),
        (lambda: queries.list_contracts(EMPLOYEE, "expired"), (7, 0, queries.PAGE_SIZE)),
        (lambda: queries.get_contract(EMPLOYEE, 5), (5, 7)),
        (lambda: queries.get_contract_pdf_path(EMPLOYEE, 5), (5, 7)),
        (lambda: queries.list_department_summaries(EMPLOYEE), (7,)),
        (lambda: queries.list_contracts(EMPLOYEE, department_id=7), (7, 7, 0, queries.PAGE_SIZE)),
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


def test_dashboard_queries_are_all_scoped_and_use_database_date(monkeypatch):
    log = []
    monkeypatch.setattr(queries, "get_connection", lambda: _Conn(log))
    row = helpers.Row(**{k: 0 for k in (
        "total", "active", "coming_due", "expired", "ending_30", "ending_60", "ending_90",
        "in_force_value", "yearly_cost", "ending_value", "notice_missed", "notice_upcoming")})
    monkeypatch.setattr(_Cursor, "fetchone", lambda self: row)
    monkeypatch.setattr(_Cursor, "fetchall", lambda self: [])

    queries.get_dashboard(EMPLOYEE)

    assert len(log) == 5  # totals, ending soon, cancel-by, by type, counterparties
    for sql, params in log:
        assert "WHERE c.department_id = ?" in sql
        assert "GETDATE()" in sql or "GROUP BY" in sql
        assert params == (7,)
        assert "= 7" not in sql


def test_dashboard_department_choice_is_a_parameter_and_ands_with_visibility(monkeypatch):
    log = []
    monkeypatch.setattr(queries, "get_connection", lambda: _Conn(log))
    row = helpers.Row(**{k: 0 for k in (
        "total", "active", "coming_due", "expired", "ending_30", "ending_60", "ending_90",
        "in_force_value", "yearly_cost", "ending_value", "notice_missed", "notice_upcoming")})
    monkeypatch.setattr(_Cursor, "fetchone", lambda self: row)
    monkeypatch.setattr(_Cursor, "fetchall", lambda self: [])

    queries.get_dashboard(EMPLOYEE, 9)

    for sql, params in log:
        assert "c.department_id = ? AND c.department_id = ?" in sql
        assert params == (7, 9)  # the employee's own department AND the chosen one: no rows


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

    assert log[0][1] == (0, queries.PAGE_SIZE)  # only the paging parameters
    assert log[1][1] == (5,)


# --- Through the real routes and queries (fake contracts table) ------------------


@pytest.fixture
def as_user(monkeypatch):
    helpers.install_fake_contracts(monkeypatch)

    def make(key):
        return logged_in_client(monkeypatch, key)

    return make


def _in_force(html):
    """The big number on the 'Contracts in force' card."""
    return re.search(r'id="card-in-force".*?display-6"><a[^>]*>(\d+)<', html, re.S).group(1)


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

    assert 'id="card-in-force"' in html
    active = _in_force(html)
    assert active == "2"  # Cardiology has 2 contracts; Radiology's 1 is not counted


def test_employee_dashboard_is_their_department_with_no_picker_or_department_table(as_user):
    html = as_user("employee").get("/").text

    assert '<h1 class="page-title mb-0">Synthetic Cardiology</h1>' in html
    assert 'id="department"' not in html and 'id="departments"' not in html
    assert "Synthetic Radiology" not in html and "Synthetic Pharmacy" not in html


def test_employee_asking_for_another_departments_dashboard_gets_404(as_user):
    client = as_user("employee")

    assert client.get("/?department=2").status_code == 404
    assert client.get("/?department=2").text == client.get("/?department=9999").text
    assert client.get("/?department=1").status_code == 200  # their own is fine


def test_employee_cannot_filter_the_list_to_another_department(as_user):
    client = as_user("employee")

    assert client.get("/contracts?department=2").status_code == 404
    assert _list_ids(client.get("/contracts?department=1").text) == [10, 11]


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
    assert 'id="card-in-force"' in html
    assert _in_force(html) == "3"
    assert '<h1 class="page-title mb-0">All departments</h1>' in html
    picker = html[html.index('id="department"') : html.index("</select>")]
    section = html[html.index('id="departments"') :]
    for name in ("Synthetic Cardiology", "Synthetic Radiology", "Synthetic Pharmacy"):
        assert name in picker and name in section


@pytest.mark.parametrize("key", ["admin", "legal", "finance"])
def test_global_roles_can_pick_a_department(as_user, key):
    client = as_user(key)

    html = client.get("/?department=2").text

    assert '<h1 class="page-title mb-0">Synthetic Radiology</h1>' in html
    assert _in_force(html) == "1"
    assert 'id="departments"' not in html  # one department: no department table
    assert _list_ids(client.get("/contracts?department=2").text) == [20]


def test_user_with_no_department_and_no_global_role_sees_nothing(as_user):
    client = as_user("nodept")

    assert "No contracts found." in client.get("/contracts").text
    assert client.get("/contracts/10").status_code == 404
    assert client.get("/contracts/20/pdf").status_code == 404
    html = client.get("/").text
    assert 'id="departments"' not in html and 'id="department"' not in html
    assert _in_force(html) == "0"
    assert client.get("/?department=1").status_code == 404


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


def test_list_filters_are_bound_as_parameters_after_the_visibility_params(monkeypatch):
    log = []
    monkeypatch.setattr(queries, "get_connection", lambda: _Conn(log))

    queries.list_contracts(
        EMPLOYEE, "in_force", department_id=7, contract_type="x'; DROP TABLE contracts;--",
        counterparty="Acme", ending_within=30, notice="missed",
    )

    sql, params = log[0]
    assert "department_id = ? AND c.department_id = ?" in sql
    assert params == (7, 7, "x'; DROP TABLE contracts;--", "Acme", 30, 0, queries.PAGE_SIZE)
    assert "DROP TABLE" not in sql and "Acme" not in sql


@pytest.mark.parametrize("kwargs", [{"ending_within": 45}, {"notice": "never"}])
def test_list_rejects_values_outside_the_fixed_lists(kwargs):
    with pytest.raises(ValueError):
        queries.list_contracts(ADMIN, **kwargs)


def test_the_state_is_derived_from_the_end_date_with_the_category_rules(monkeypatch):
    log = []
    monkeypatch.setattr(queries, "get_connection", lambda: _Conn(log))

    queries.list_contracts(ADMIN)

    sql = " ".join(log[0][0].split())
    assert queries.STATE_SQL in sql
    assert "THEN 'Expired'" in queries.STATE_SQL and "THEN 'Coming due'" in queries.STATE_SQL
    # the same date conditions the dashboard counts use, so list and dashboard agree
    assert queries.CATEGORY_CONDITIONS["expired"] in queries.STATE_SQL
    assert queries.CATEGORY_CONDITIONS["coming_due"] in queries.STATE_SQL
    assert "c.status" not in sql  # the stored status is not selected for the list


def test_search_words_are_bound_escaped_and_each_must_match(monkeypatch):
    log = []
    monkeypatch.setattr(queries, "get_connection", lambda: _Conn(log))

    queries.list_contracts(EMPLOYEE, search="50%_ x'; DROP TABLE contracts;--")
    try:
        queries.count_contracts(EMPLOYEE, search="50%")
    except AttributeError:
        pass  # the recording cursor returns no row; only the SQL and parameters matter here

    sql, params = log[0]
    assert sql.count("LIKE ? ESCAPE") == 4 * 5 and "DROP TABLE" not in sql
    assert params[0] == 7 and params[1] == "%50\\%\\_%" and params[-2:] == (0, queries.PAGE_SIZE)
    assert log[1][1] == (7,) + ("%50\\%%",) * 4  # the count uses the same filters


def test_search_text_is_capped_to_five_words():
    assert queries.search_words("a b c d e f g") == ["a", "b", "c", "d", "e"]
    assert queries.search_words(None) == [] and queries.search_words("   ") == []


@pytest.mark.parametrize("sort, direction", [("value; DROP", "asc"), ("end_date", "sideways"), ("", "asc")])
def test_sort_is_limited_to_the_fixed_columns_and_directions(sort, direction):
    with pytest.raises(ValueError):
        queries.list_contracts(ADMIN, sort=sort, direction=direction)


def test_every_sort_column_builds_an_order_by_with_a_stable_tiebreak(monkeypatch):
    for key in queries.SORT_COLUMNS:
        text = queries._order_by(key, "desc")
        assert text.startswith(" ORDER BY") and text.endswith("DESC, c.contract_id")
    assert "IS NULL THEN 1" in queries._order_by("cancel_by", "desc")  # empty values last either way


def test_paging_uses_offset_and_fetch(monkeypatch):
    log = []
    monkeypatch.setattr(queries, "get_connection", lambda: _Conn(log))

    queries.list_contracts(ADMIN, page=3, page_size=10)

    assert "OFFSET ? ROWS FETCH NEXT ? ROWS ONLY" in log[0][0] and log[0][1] == (20, 10)
    with pytest.raises(ValueError):
        queries.list_contracts(ADMIN, page=0)
