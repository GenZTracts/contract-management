"""db.auth_queries.create_user and list_users, with a fake connection (no SQL Server)."""

from datetime import datetime
from types import SimpleNamespace

import pytest

from db import auth_queries as aq


class FakeCursor:
    def __init__(self, log, rows=()):
        self.log, self.rows = log, rows
        self.rowcount = 1

    def execute(self, sql, *params):
        self.log.append((sql, params))
        return self

    def fetchone(self):
        return SimpleNamespace(user_id=7)

    def fetchall(self):
        # The first query returns the users; the department look-ups find nothing.
        return self.rows if len(self.log) == 1 else []


class FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self._cursor


@pytest.fixture
def log(monkeypatch):
    calls = []
    cursor = FakeCursor(calls)
    monkeypatch.setattr(aq, "get_connection", lambda: FakeConn(cursor))
    return calls


def test_create_user_without_names_does_not_touch_the_name_columns(log):
    assert aq.create_user("a@example.test", "Manager", [1], "hash") is True
    sql, params = log[0]
    assert "first_name" not in sql  # works before migration 020
    assert params[:5] == ("a@example.test", "a@example.test", "Manager", 1, "hash")


def test_create_user_stores_the_name_parts_and_builds_the_display_name(log):
    aq.create_user(
        "a@example.test", "Supervisor", [2], "hash", "Ada", "Marie", "Lovelace"
    )
    sql, params = log[0]
    assert "first_name, middle_name, last_name" in sql
    assert params == (
        "a@example.test", "Ada Lovelace", "Supervisor", 2, "hash",
        "Ada", "Marie", "Lovelace", "a@example.test",
    )  # fmt: skip


def test_middle_name_may_be_empty(log):
    aq.create_user("a@example.test", "Supervisor", [2], "hash", "Ada", None, "Lovelace")
    assert log[0][1][6] is None


def test_every_value_is_a_parameter_never_part_of_the_sql(log):
    aq.create_user(
        "x@example.test",
        "VP",
        [1, 2],
        "hash",
        "Rob'; DROP TABLE users;--",
        None,
        "Tables",
    )
    for sql, params in log:
        assert "DROP" not in sql and "x@example.test" not in sql
        assert sql.count("?") == len(params)
    assert len(log) == 3  # the user, their core group, then the extra VP department


def test_list_users_returns_names_added_date_and_status(monkeypatch):
    row = SimpleNamespace(
        user_id=1, email="a@example.test", display_name="Ada Lovelace", role="Manager",
        is_active=1, department_id=None, department_name=None,
        first_name="Ada", middle_name=None, last_name="Lovelace",
        created_at=datetime(2026, 12, 9, 8, 30),
    )  # fmt: skip
    calls = []
    monkeypatch.setattr(
        aq, "get_connection", lambda: FakeConn(FakeCursor(calls, [row]))
    )
    (user,) = aq.list_users()
    assert (user["first_name"], user["middle_name"], user["last_name"]) == (
        "Ada",
        None,
        "Lovelace",
    )
    assert (
        user["created_at"] == datetime(2026, 12, 9, 8, 30) and user["is_active"] is True
    )
    assert "first_name" in calls[0][0] and "?" not in calls[0][0]
