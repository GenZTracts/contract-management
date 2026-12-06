import re

import pyodbc
import pytest

from app import main
from db import queries
from tests.helpers import logged_in_client

COUNTS = {"active": 7, "expired": 3, "coming_due": 2}
DEPARTMENTS = [
    {"name": "Synthetic Cardiology", "contract_count": 5},
    {"name": "Synthetic Pharmacy", "contract_count": 0},
    {"name": "Synthetic Radiology", "contract_count": 7},
]


def _get(monkeypatch, counts=COUNTS, departments=DEPARTMENTS):
    # Fake the query functions so the tests need no SQL Server. They take the
    # signed-in user. A callable is used as given, so a test can pass one that raises.
    def as_fn(value):
        return value if callable(value) else (lambda user: value)

    client = logged_in_client(monkeypatch)  # signs in as the synthetic Admin
    monkeypatch.setattr(main, "get_contract_counts", as_fn(counts))
    monkeypatch.setattr(main, "list_departments_with_counts", as_fn(departments))
    return client.get("/")


def _card_number(html, card_id):
    match = re.search(rf'id="{card_id}".*?display-6">(\d+)<', html, re.S)
    assert match, f"card {card_id} not found"
    return int(match.group(1))


def test_home_page_shows_app_name_in_navbar_and_title(monkeypatch):
    html = _get(monkeypatch).text

    assert main.APP_NAME == "Gifford HealthCare Contract Management System"
    assert f"<title>Dashboard | {main.APP_NAME}</title>" in html
    assert 'class="app-brand" href="/">Contract Management System</a>' in html
    assert "Gifford HealthCare Contract" not in html.split("</header>")[0].split("</title>")[1]


def test_home_page_shows_welcome_name(monkeypatch):
    response = _get(monkeypatch)

    assert response.status_code == 200
    assert "Welcome, Synthetic Admin" in response.text


def test_database_connected_message_is_gone(monkeypatch):
    response = _get(monkeypatch)

    assert "Database connected" not in response.text


def test_home_page_lists_departments_with_counts(monkeypatch):
    html = _get(monkeypatch).text

    assert "Departments" in html
    rows = re.findall(
        r'<span>(.*?)</span>\s*<span class="dept-count">(\d+)</span>', html, re.S
    )
    assert rows == [
        ("Synthetic Cardiology", "5"),
        ("Synthetic Pharmacy", "0"),
        ("Synthetic Radiology", "7"),
    ]


def test_departments_are_not_links(monkeypatch):
    html = _get(monkeypatch).text
    section = html[html.index('id="departments"') :]

    assert "<a " not in section


def test_home_page_with_no_departments(monkeypatch):
    response = _get(monkeypatch, departments=[])

    assert response.status_code == 200
    assert "No departments yet." in response.text
    assert _card_number(response.text, "card-active") == 7


def test_home_page_shows_counts_on_cards(monkeypatch):
    response = _get(monkeypatch)

    assert response.status_code == 200
    for label in ("Active", "Expired", "Coming Due"):
        assert label in response.text
    assert _card_number(response.text, "card-active") == 7
    assert _card_number(response.text, "card-expired") == 3
    assert _card_number(response.text, "card-coming-due") == 2


def test_home_page_shows_zero_counts(monkeypatch):
    zeros = {"active": 0, "expired": 0, "coming_due": 0}
    response = _get(monkeypatch, counts=zeros)

    assert response.status_code == 200
    assert _card_number(response.text, "card-active") == 0


def test_cards_link_to_filtered_lists(monkeypatch):
    response = _get(monkeypatch)

    for category in ("active", "expired", "coming_due"):
        assert f'href="/contracts?category={category}"' in response.text


@pytest.mark.parametrize("failing", ["counts", "departments"])
@pytest.mark.parametrize(
    "error", [pyodbc.Error("db down"), RuntimeError("no conn string")]
)
def test_home_page_database_error_gives_503(monkeypatch, failing, error):
    def broken(user):
        raise error

    response = _get(monkeypatch, **{failing: broken})

    assert response.status_code == 503
    assert "Cannot reach the database" in response.text
    assert "card-active" not in response.text
    assert APP_NAME_IN_TITLE in response.text


APP_NAME_IN_TITLE = f"| {main.APP_NAME}</title>"


# --- Query tests (no database: only the SQL text and a fake connection) ------


class _FakeCursor:
    def __init__(self, rows, log):
        self.rows, self.log = rows, log

    def execute(self, sql, *params):
        self.log.append((sql, params))
        return self

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class _FakeConn:
    def __init__(self, rows, log):
        self.rows, self.log = rows, log

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return _FakeCursor(self.rows, self.log)


class _Row:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def _fake_connection(monkeypatch, rows):
    log = []
    monkeypatch.setattr(queries, "get_connection", lambda: _FakeConn(rows, log))
    return log


def test_departments_sql_keeps_empty_departments_and_sorts_by_name():
    sql = " ".join(queries.build_departments_sql("1 = 1").split())

    assert "LEFT JOIN contracts" in sql
    assert "WHERE 1 = 1" in sql
    assert sql.endswith("ORDER BY d.name")


def test_list_departments_with_counts_returns_dicts(monkeypatch):
    rows = [_Row(name="A", contract_count=0), _Row(name="B", contract_count=4)]
    log = _fake_connection(monkeypatch, rows)

    result = queries.list_departments_with_counts({"role": "Admin"})

    assert result == [
        {"name": "A", "contract_count": 0},
        {"name": "B", "contract_count": 4},
    ]
    assert log[0][1] == ()


def test_counts_sql_uses_database_date_and_case():
    sql = queries.CONTRACT_COUNTS_SQL

    assert "CAST(GETDATE() AS DATE)" in sql
    assert "DATEADD(DAY, 90" in sql
    assert "CASE" in sql


def test_counts_and_list_share_category_conditions():
    for name, condition in queries.CATEGORY_CONDITIONS.items():
        assert condition in queries.CONTRACT_COUNTS_SQL
        assert condition in queries.build_list_sql("1 = 1", name)


def test_list_sql_rejects_unknown_category():
    with pytest.raises(ValueError):
        queries.build_list_sql("1 = 1", "bogus'; DROP TABLE contracts;--")
