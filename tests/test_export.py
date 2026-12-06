"""CSV export of the contracts list: same visibility and filters, safe for Excel."""

import csv
import io
from datetime import date
from decimal import Decimal

import pytest

from app import main
from db import queries
from tests import helpers
from tests.helpers import logged_in_client

ROW = {
    "contract_id": 5, "counterparty": "Alpha, Test \"Co.\"", "contract_type": "supplies",
    "department": "Synthetic Cardiology", "title": "T", "services": "Line one\nLine two",
    "start_date": date(2026, 1, 1), "end_date": date(2027, 1, 1), "state": "Active",
    "days_left": 40, "auto_renew": True, "notice_period_days": 30, "cancel_by": date(2026, 12, 2),
    "value": Decimal("1000.50"), "yearly_cost": Decimal("1000.50"),
}


def _parse(response):
    return list(csv.reader(io.StringIO(response.text.lstrip("﻿"))))


def _export(monkeypatch, url="/contracts/export.csv", rows=(ROW,), key="admin"):
    seen = {}

    def fake(user, category=None, **kw):
        seen.update(category=category, **kw)
        return list(rows)

    monkeypatch.setattr(main, "export_contracts", fake)
    return logged_in_client(monkeypatch, key).get(url), seen


def test_download_headers_and_columns(monkeypatch):
    response, _ = _export(monkeypatch)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert response.headers["content-disposition"] == f'attachment; filename="contracts-{date.today().isoformat()}.csv"'
    assert response.text.startswith("﻿")  # so Excel reads it as UTF-8
    header, data = _parse(response)
    assert header[:3] == ["Contract ID", "Counterparty", "Contract type"] and len(header) == 15
    assert data[1] == 'Alpha, Test "Co."'  # commas and quotes survive
    assert data[5] == "Line one\nLine two"
    assert data[6:8] == ["2026-01-01", "2027-01-01"] and data[10] == "Yes" and data[14] == "1000.50"


def test_empty_values_are_blank_not_none(monkeypatch):
    response, _ = _export(monkeypatch, rows=[{**ROW, "cancel_by": None, "notice_period_days": None, "auto_renew": False}])

    data = _parse(response)[1]
    assert data[10] == "No" and data[11] == "" and data[12] == "" and "None" not in response.text


@pytest.mark.parametrize("text", ["=1+1", "+cmd", "-2", "@SUM(A1)", "\tx", "\rx"])
def test_text_that_would_run_as_a_formula_is_neutralised(monkeypatch, text):
    response, _ = _export(monkeypatch, rows=[{**ROW, "counterparty": text}])

    assert _parse(response)[1][1] == "'" + text


def test_a_negative_number_is_not_mangled(monkeypatch):
    response, _ = _export(monkeypatch, rows=[{**ROW, "days_left": -5}])

    assert _parse(response)[1][9] == "-5"


def test_filters_and_sort_are_passed_like_the_list(monkeypatch):
    _, seen = _export(
        monkeypatch,
        "/contracts/export.csv?category=in_force&department=2&type=supplies&counterparty=A&ending=30&notice=missed&q=lease+x&sort=value&dir=desc",
    )

    assert seen == {"category": "in_force", "department_id": 2, "contract_type": "supplies",
                    "counterparty": "A", "ending_within": 30, "notice": "missed", "search": "lease x",
                    "sort": "value", "direction": "desc"}


@pytest.mark.parametrize("url", ["?ending=45", "?notice=soon", "?category=bogus", "?department=abc", "?sort=x", "?dir=up"])
def test_bad_values_give_404_without_querying(monkeypatch, url):
    def must_not_run(user, category=None, **kw):
        raise AssertionError("should not query")

    monkeypatch.setattr(main, "export_contracts", must_not_run)

    assert logged_in_client(monkeypatch).get("/contracts/export.csv" + url).status_code == 404


def test_export_needs_login(monkeypatch):
    helpers.install_fake_users(monkeypatch)
    from fastapi.testclient import TestClient

    response = TestClient(main.app).get("/contracts/export.csv", follow_redirects=False)

    assert response.status_code == 303 and response.headers["location"].startswith("/login")


def test_a_database_error_gives_503(monkeypatch):
    import pyodbc

    def broken(user, category=None, **kw):
        raise pyodbc.Error("down")

    monkeypatch.setattr(main, "export_contracts", broken)

    assert logged_in_client(monkeypatch).get("/contracts/export.csv").status_code == 503


def test_the_list_page_links_to_an_export_with_the_same_filters(monkeypatch):
    monkeypatch.setattr(main, "list_contracts", lambda user, category=None, **kw: [{
        "contract_id": 1, "counterparty": "A", "contract_type": "t", "department": "D",
        "end_date": date(2027, 1, 1), "value": Decimal("1"), "state": "Active", "cancel_by": None}])

    html = logged_in_client(monkeypatch).get("/contracts?q=lease&sort=value&dir=desc&page=1").text

    assert 'id="export-csv" href="/contracts/export.csv?q=lease&amp;sort=value&amp;dir=desc"' in html
    assert "Export CSV (1)" in html


def test_the_export_link_has_no_page_number(monkeypatch):
    monkeypatch.setattr(main, "list_contracts", lambda user, category=None, **kw: [{
        "contract_id": 1, "counterparty": "A", "contract_type": "t", "department": "D",
        "end_date": date(2027, 1, 1), "value": Decimal("1"), "state": "Active", "cancel_by": None}] * 10)
    monkeypatch.setattr(main, "count_contracts", lambda user, category=None, **kw: 25)

    html = logged_in_client(monkeypatch).get("/contracts?page=2").text

    assert 'href="/contracts/export.csv"' in html and "Export CSV (25)" in html


# --- Visibility: the export follows the same rules as the list ----------------------------------


@pytest.fixture
def as_user(monkeypatch):
    helpers.install_fake_contracts(monkeypatch)
    return lambda key: logged_in_client(monkeypatch, key)


def _ids(response):
    return [int(r[0]) for r in _parse(response)[1:]]


def test_employee_exports_only_their_department(as_user):
    assert _ids(as_user("employee").get("/contracts/export.csv")) == [10, 11]


def test_employee_cannot_export_another_department_by_asking_for_it(as_user):
    response = as_user("employee").get("/contracts/export.csv?department=%d" % helpers.RADIOLOGY)

    assert response.status_code == 404 and "Radio Test" not in response.text


def test_user_with_no_department_exports_nothing(as_user):
    assert _ids(as_user("nodept").get("/contracts/export.csv")) == []


@pytest.mark.parametrize("key", ["admin", "legal", "finance"])
def test_global_roles_export_everything(as_user, key):
    assert _ids(as_user(key).get("/contracts/export.csv")) == [10, 11, 20]


def test_global_role_can_export_one_department(as_user):
    assert _ids(as_user("admin").get("/contracts/export.csv?department=%d" % helpers.RADIOLOGY)) == [20]


def test_the_export_query_scopes_by_department_and_has_no_paging(monkeypatch):
    log = []

    class Cur:
        def execute(self, sql, *params):
            log.append((" ".join(sql.split()), params))
            return self

        def fetchall(self):
            return []

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def cursor(self):
            return Cur()

    monkeypatch.setattr(queries, "get_connection", lambda: Conn())

    queries.export_contracts({"role": "Employee", "department_id": 7}, search="x'; DROP--")

    sql, params = log[0]
    assert f"SELECT TOP ({queries.EXPORT_LIMIT}) c.contract_id" in sql
    assert "department_id = ?" in sql and params[0] == 7 and "OFFSET" not in sql
    assert "DROP" not in sql and "ORDER BY" in sql


# --- The audit log -------------------------------------------------------------------------------


def test_every_export_is_logged_with_user_row_count_and_filters(monkeypatch):
    logged = []
    monkeypatch.setattr(main, "log_export", lambda user, n, filters: logged.append((user["user_id"], n, filters)))

    response, _ = _export(monkeypatch, "/contracts/export.csv?q=lease&sort=value&dir=desc", rows=[ROW, ROW])

    assert response.status_code == 200
    assert logged == [(helpers.USERS["admin"]["user_id"], 2, "q=lease&sort=value&dir=desc")]


def test_an_export_with_no_filters_logs_an_empty_filter_text(monkeypatch):
    logged = []
    monkeypatch.setattr(main, "log_export", lambda user, n, filters: logged.append(filters))

    _export(monkeypatch)

    assert logged == [""]


def test_if_the_log_cannot_be_written_nothing_is_downloaded(monkeypatch):
    import pyodbc

    def broken(user, n, filters):
        raise pyodbc.Error("down")

    monkeypatch.setattr(main, "log_export", broken)

    response, _ = _export(monkeypatch)

    assert response.status_code == 503 and "Alpha" not in response.text


def test_a_refused_export_is_not_logged(monkeypatch):
    logged = []
    monkeypatch.setattr(main, "log_export", lambda *a: logged.append(a))

    _export(monkeypatch, "/contracts/export.csv?ending=45")

    assert logged == []


def test_log_export_inserts_a_bound_row_and_commits(monkeypatch):
    calls = []

    class Cur:
        def execute(self, sql, *params):
            calls.append((" ".join(sql.split()), params))

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def cursor(self):
            return Cur()

        def commit(self):
            calls.append("commit")

    monkeypatch.setattr(queries, "get_connection", lambda: Conn())

    queries.log_export({"user_id": 4}, 3, "q=x'; DROP TABLE users;--" + "y" * 600)

    sql, params = calls[0]
    assert sql == "INSERT INTO export_log (user_id, row_count, filters) VALUES (?, ?, ?)"
    assert params[:2] == (4, 3) and len(params[2]) == 500 and "DROP" not in sql
    assert calls[1] == "commit"
