"""Editing an approved contract: Admin only, validated, recorded, safe against stale forms."""

from datetime import date, datetime
from decimal import Decimal

import pyodbc
import pytest

from app import main
from db import queries
from tests import helpers
from tests.helpers import CARDIOLOGY, RADIOLOGY, csrf_from, logged_in_client

CONTRACT = {
    "contract_id": 10, "title": "Cardio Test Co., supplies", "department_id": CARDIOLOGY,
    "department": "Synthetic Cardiology", "state": "Active", "counterparty": "Cardio Test Co.",
    "contract_type": "supplies", "services": "Synthetic supplies", "start_date": date(2026, 1, 1),
    "end_date": date(2027, 1, 1), "auto_renew": True, "notice_period_days": 60,
    "value": Decimal("1000.00"), "pdf_path": "cardio.pdf", "version": 3, "days_left": 40,
    "cancel_by": date(2026, 11, 2), "cancel_days_left": 5, "yearly_cost": Decimal("1000.00"),
    "upload_id": None, "uploaded_by_name": None, "uploaded_at": None,
    "reviewed_by_name": None, "reviewed_at": None,
}
GOOD = {
    "title": "Cardio Test Co., supplies", "counterparty": "Cardio Test Co.", "contract_type": "supplies",
    "services": "Synthetic supplies", "start_date": "2026-01-01", "end_date": "2027-01-01",
    "auto_renew": "yes", "notice_period_days": "60", "value": "1000.00", "version": "3",
}


@pytest.fixture
def edit(monkeypatch):
    """A client factory with a fake contract and update_contract; `calls` records updates."""
    calls = []
    state = {"contract": CONTRACT, "result": [{"field": "value", "old": "1000.00", "new": "1200.00"}]}
    monkeypatch.setattr(queries, "get_contract", lambda user, cid: state["contract"] if cid == 10 else None)

    def update(user, cid, version, fields):
        calls.append((user["user_id"], cid, version, fields))
        if isinstance(state["result"], Exception):
            raise state["result"]
        return state["result"]

    monkeypatch.setattr(queries, "update_contract", update)

    def make(key="admin"):
        return logged_in_client(monkeypatch, key)

    make.calls, make.state = calls, state
    return make


def _post(client, url="/contracts/10/edit", csrf=True, **overrides):
    data = {**GOOD, **overrides}
    if csrf:
        data["csrf_token"] = csrf_from(client.get("/contracts/10/edit").text)
    return client.post(url, data=data, follow_redirects=False)


# --- Who may edit --------------------------------------------------------------------------------


@pytest.mark.parametrize("role, allowed", [
    ("Admin", True), ("Legal", False), ("Finance", False), ("Department Head", False), ("Employee", False),
])
def test_only_an_admin_may_edit(role, allowed):
    assert queries.can_edit_contract({"role": role}) is allowed
    assert queries.can_edit_contract(None) is False and queries.can_edit_contract({}) is False


def test_admin_sees_the_form_prefilled_without_a_department_choice(edit):
    html = edit("admin").get("/contracts/10/edit").text

    assert 'value="Cardio Test Co."' in html and 'value="1000.00"' in html and 'value="2027-01-01"' in html
    assert 'name="version" value="3"' in html
    assert 'name="department_id"' not in html and "cannot be changed here" in html


@pytest.mark.parametrize("key", ["legal", "finance", "head", "employee"])
def test_everyone_else_gets_403_on_the_form_and_on_save(edit, key):
    client = edit(key)
    page = client.get("/contracts/10/edit")
    response = client.post("/contracts/10/edit", data={**GOOD, "csrf_token": csrf_from(client.get("/").text)})

    assert page.status_code == 403 and response.status_code == 403
    assert edit.calls == []


def test_a_contract_that_does_not_exist_is_404(edit):
    assert edit("admin").get("/contracts/999/edit").status_code == 404


def test_a_contract_the_user_cannot_see_is_404_not_403(monkeypatch):
    helpers.install_fake_contracts(monkeypatch)
    client = logged_in_client(monkeypatch, "employee")

    assert client.get("/contracts/20/edit").status_code == 404  # Radiology, not theirs
    assert client.get("/contracts/10/edit").status_code == 403  # theirs, but not an Admin


def test_edit_needs_login(edit):
    from fastapi.testclient import TestClient

    response = TestClient(main.app).get("/contracts/10/edit", follow_redirects=False)

    assert response.status_code == 303 and response.headers["location"].startswith("/login")


def test_save_needs_a_csrf_token(edit):
    assert _post(edit("admin"), csrf=False).status_code == 403
    assert edit.calls == []


def test_edit_button_is_shown_to_admin_only(monkeypatch, edit):
    monkeypatch.setattr(main, "get_contract", lambda user, cid: CONTRACT)

    assert 'id="edit-contract" href="/contracts/10/edit"' in edit("admin").get("/contracts/10").text
    for key in ("legal", "finance", "head", "employee"):
        assert "edit-contract" not in edit(key).get("/contracts/10").text


# --- Saving -------------------------------------------------------------------------------------


def test_a_valid_edit_is_saved_and_redirects_with_the_change_count(edit):
    response = _post(edit("admin"), value="1,200.00")

    assert response.status_code == 303 and response.headers["location"] == "/contracts/10?saved=1"
    user_id, cid, version, fields = edit.calls[0]
    assert (cid, version) == (10, 3) and fields["value"] == Decimal("1200.00")
    assert set(fields) >= set(queries.EDIT_FIELDS)
    assert fields["start_date"] == date(2026, 1, 1) and fields["auto_renew"] is True


def test_the_department_cannot_be_changed_through_the_form(edit):
    _post(edit("admin"), department_id=str(RADIOLOGY))

    assert "department_id" not in edit.calls[0][3]


def test_no_notice_period_is_kept_when_the_contract_does_not_renew(edit):
    _post(edit("admin"), auto_renew="no", notice_period_days="60")

    assert edit.calls[0][3]["auto_renew"] is False and edit.calls[0][3]["notice_period_days"] is None


def test_a_blank_title_is_rebuilt_from_counterparty_and_type(edit):
    _post(edit("admin"), title="")

    assert edit.calls[0][3]["title"] == "Cardio Test Co., supplies"


def test_saving_with_nothing_changed_redirects_without_a_banner(edit):
    edit.state["result"] = []

    response = _post(edit("admin"))

    assert response.headers["location"] == "/contracts/10?saved=0"


@pytest.mark.parametrize("overrides, field", [
    ({"end_date": "2025-12-31"}, "end_date"),
    ({"value": "-5"}, "value"),
    ({"value": "12.345"}, "value"),
    ({"value": "abc"}, "value"),
    ({"contract_type": "bogus"}, "contract_type"),
    ({"notice_period_days": "-3"}, "notice_period_days"),
    ({"notice_period_days": "99999"}, "notice_period_days"),
    ({"counterparty": ""}, "counterparty"),
    ({"services": ""}, "services"),
    ({"start_date": "not-a-date"}, "start_date"),
    ({"auto_renew": ""}, "auto_renew"),
    ({"counterparty": "x" * 201}, "counterparty"),
])
def test_invalid_input_gives_400_keeps_the_input_and_saves_nothing(edit, overrides, field):
    response = _post(edit("admin"), **overrides)

    anchor = 'id="renew-yes"' if field == "auto_renew" else f'id="{field}"'  # radios have no single id
    assert response.status_code == 400 and anchor in response.text
    assert 'class="field-error"' in response.text
    assert edit.calls == []


def test_the_form_keeps_what_was_typed_when_it_is_refused(edit):
    html = _post(edit("admin"), value="oops", services="My typed services").text

    assert 'value="oops"' in html and "My typed services" in html and 'name="version" value="3"' in html


@pytest.mark.parametrize("version", ["", "abc", "-1"])
def test_a_missing_or_bad_version_is_400(edit, version):
    response = _post(edit("admin"), version=version)

    assert response.status_code == 400 and edit.calls == []


def test_a_stale_form_gives_409_and_shows_the_current_values(edit):
    edit.state["result"] = None

    response = _post(edit("admin"), value="9999")

    assert response.status_code == 409 and "changed by someone else" in response.text
    assert 'value="1000.00"' in response.text  # the current values, not the stale typing


def test_a_database_error_gives_503(edit):
    edit.state["result"] = pyodbc.Error("down")

    assert _post(edit("admin")).status_code == 503


# --- The detail page shows the history ----------------------------------------------------------


def _changes():
    return [
        {"field": "value", "label": "Value", "old": "12000.00", "new": "120000.00",
         "changed_at": datetime(2026, 12, 7, 9, 0), "changed_by_name": "Dev Admin"},
        {"field": "notice_period_days", "label": "Notice period (days)", "old": None, "new": "30",
         "changed_at": datetime(2026, 12, 6, 9, 0), "changed_by_name": "Dev Admin"},
    ]


def test_history_is_shown_to_anyone_who_can_see_the_contract(monkeypatch, edit):
    monkeypatch.setattr(main, "get_contract", lambda user, cid: CONTRACT)
    monkeypatch.setattr(main, "list_contract_changes", lambda user, cid: _changes())

    for key in ("admin", "employee"):
        html = edit(key).get("/contracts/10?saved=2").text
        assert 'id="history"' in html and "Dev Admin" in html and "12000.00" in html and "120000.00" in html
        assert "(empty)" in html and "Dec 7, 2026" in html
    assert "Saved. 2 fields changed." in html


def test_no_history_section_for_an_untouched_contract(monkeypatch, edit):
    monkeypatch.setattr(main, "get_contract", lambda user, cid: CONTRACT)

    assert "Change history" not in edit("admin").get("/contracts/10").text


# --- The SQL ------------------------------------------------------------------------------------


class Row:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class Recorder:
    """A connection whose single contracts row is `row`; records every statement."""

    def __init__(self, row, fail_on=None):
        self.row, self.log, self.fail_on = row, [], fail_on

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return self

    def execute(self, sql, *params):
        sql = " ".join(sql.split())
        self.log.append((sql, params))
        if self.fail_on and sql.startswith(self.fail_on):
            raise pyodbc.Error("boom")
        return self

    def fetchone(self):
        return self.row

    def commit(self):
        self.log.append("commit")

    def rollback(self):
        self.log.append("rollback")


def _row(**kw):
    base = dict(title="T", counterparty="C", contract_type="supplies", services="S",
                start_date=date(2026, 1, 1), end_date=date(2027, 1, 1), auto_renew=True,
                notice_period_days=60, value=Decimal("1000.00"), version=3)
    return Row(**{**base, **kw})


def _fields(**kw):
    return {**{"title": "T", "counterparty": "C", "contract_type": "supplies", "services": "S",
               "start_date": date(2026, 1, 1), "end_date": date(2027, 1, 1), "auto_renew": True,
               "notice_period_days": 60, "value": Decimal("1000.00")}, **kw}


def _run(monkeypatch, conn, **kw):
    monkeypatch.setattr(queries, "get_connection", lambda: conn)
    return queries.update_contract({"user_id": 1}, 10, kw.pop("version", 3), _fields(**kw))


def test_update_writes_only_the_changed_fields_and_one_history_row_each(monkeypatch):
    conn = Recorder(_row())

    changes = _run(monkeypatch, conn, value=Decimal("1200"), notice_period_days=None, counterparty="New Co.")

    assert [c["field"] for c in changes] == ["counterparty", "notice_period_days", "value"]
    update = next(e for e in conn.log if isinstance(e, tuple) and e[0].startswith("UPDATE contracts"))
    assert update[0] == ("UPDATE contracts SET counterparty = ?, notice_period_days = ?, value = ?, "
                         "version = version + 1, updated_at = SYSUTCDATETIME() WHERE contract_id = ?")
    assert update[1] == ("New Co.", None, Decimal("1200"), 10)
    history = [e for e in conn.log if isinstance(e, tuple) and e[0].startswith("INSERT INTO contract_changes")]
    assert [h[1] for h in history] == [
        (10, 1, "counterparty", "C", "New Co."), (10, 1, "notice_period_days", "60", None),
        (10, 1, "value", "1000.00", "1200.00"),
    ]
    assert conn.log[-1] == "commit"


def test_update_with_a_stale_version_changes_nothing(monkeypatch):
    conn = Recorder(_row(version=4))

    assert _run(monkeypatch, conn, value=Decimal("5")) is None
    assert not any(isinstance(e, tuple) and e[0].startswith(("UPDATE", "INSERT")) for e in conn.log)
    assert "commit" not in conn.log


def test_update_of_a_missing_contract_returns_none(monkeypatch):
    assert _run(monkeypatch, Recorder(None)) is None


def test_update_with_no_differences_writes_nothing_and_keeps_the_version(monkeypatch):
    conn = Recorder(_row())

    assert _run(monkeypatch, conn) == []
    assert not any(isinstance(e, tuple) and e[0].startswith(("UPDATE", "INSERT")) for e in conn.log)


def test_a_failure_part_way_rolls_everything_back(monkeypatch):
    conn = Recorder(_row(), fail_on="INSERT INTO contract_changes")

    with pytest.raises(pyodbc.Error):
        _run(monkeypatch, conn, value=Decimal("1200"))

    assert "rollback" in conn.log and "commit" not in conn.log


def test_update_never_builds_sql_from_the_values_or_extra_keys(monkeypatch):
    conn = Recorder(_row())
    fields = {**_fields(counterparty="x'; DROP TABLE contracts;--"), "department_id": 99, "file_sha256": "z"}
    monkeypatch.setattr(queries, "get_connection", lambda: conn)

    queries.update_contract({"user_id": 1}, 10, 3, fields)

    sql = " ".join(e[0] for e in conn.log if isinstance(e, tuple))
    assert "DROP" not in sql and "department_id" not in sql.split("UPDATE")[1] and "file_sha256" not in sql


def test_the_history_query_uses_the_visibility_condition(monkeypatch):
    conn = Recorder(None)
    conn.fetchall = lambda: []
    monkeypatch.setattr(queries, "get_connection", lambda: conn)

    queries.list_contract_changes({"role": "Employee", "department_id": 7}, 10)

    sql, params = conn.log[0]
    assert "department_id = ?" in sql and params == (10, 7)


def test_migration_008_adds_version_and_an_append_only_history():
    sql = (helpers.__file__ and __import__("pathlib").Path(helpers.__file__).parent.parent
           / "db" / "migrations" / "008_contract_edit_history.sql").read_text()

    assert "ADD" in sql and "version" in sql and "DEFAULT 1" in sql and "updated_at" in sql
    for column in ("changed_by", "changed_at", "field", "old_value", "new_value"):
        assert column in sql
    assert "CREATE TABLE contract_changes" in sql
