"""The dashboard page and the SQL behind it. Visibility per role is in test_visibility.py."""

import re
from datetime import date
from decimal import Decimal

import pyodbc
import pytest

from app import main
from db import queries
from tests.helpers import empty_dashboard, logged_in_client, make_dashboard

DEPARTMENTS = [
    {"department_id": 1, "name": "Synthetic Cardiology"},
    {"department_id": 2, "name": "Synthetic Radiology"},
]
SUMMARIES = [
    {"department_id": 1, "name": "Synthetic Cardiology", "total": 5, "active": 3, "coming_due": 1,
     "expired": 1, "in_force_value": Decimal("120000.00")},
    {"department_id": 2, "name": "Synthetic Radiology", "total": 7, "active": 5, "coming_due": 1,
     "expired": 1, "in_force_value": Decimal("880000.50")},
]


def _get(monkeypatch, dashboard=None, departments=DEPARTMENTS, summaries=SUMMARIES, key="admin",
         url="/"):
    # Fake the query functions so the tests need no SQL Server. A callable is used as
    # given, so a test can pass one that raises.
    def as_fn(value):
        return value if callable(value) else (lambda user, *a: value)

    client = logged_in_client(monkeypatch, key)
    monkeypatch.setattr(main, "get_dashboard", as_fn(dashboard or make_dashboard()))
    monkeypatch.setattr(main, "list_departments", as_fn(departments))
    monkeypatch.setattr(main, "list_department_summaries", as_fn(summaries))
    return client.get(url)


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


def test_home_page_shows_welcome_name_and_the_scope_as_the_title(monkeypatch):
    response = _get(monkeypatch)

    assert response.status_code == 200
    assert "Welcome, Synthetic Admin" in response.text
    assert '<h1 class="page-title mb-1">All departments</h1>' in response.text


def test_database_connected_message_is_gone(monkeypatch):
    assert "Database connected" not in _get(monkeypatch).text


def test_home_page_shows_counts_on_cards(monkeypatch):
    html = _get(monkeypatch).text

    for label in ("Total", "Active", "Coming Due", "Expired"):
        assert label in html
    assert _card_number(html, "card-total") == 12
    assert _card_number(html, "card-active") == 7
    assert _card_number(html, "card-expired") == 3
    assert _card_number(html, "card-coming-due") == 2


def test_home_page_shows_zero_counts_and_empty_states(monkeypatch):
    html = _get(monkeypatch, dashboard=empty_dashboard()).text

    assert _card_number(html, "card-active") == 0
    assert "No contracts end in the next 90 days." in html
    assert "No cancel-by dates in the next 90 days, and none missed." in html
    assert html.count("No contracts in force.") == 2
    assert "$0.00" in html


def test_cards_link_to_filtered_lists(monkeypatch):
    html = _get(monkeypatch).text

    for category in ("active", "expired", "coming_due"):
        assert f'href="/contracts?category={category}"' in html
    assert 'href="/contracts?category=in_force"' in html


def test_links_keep_the_chosen_department(monkeypatch):
    html = _get(monkeypatch, url="/?department=2").text

    assert 'href="/contracts?category=active&amp;department=2"' in html
    assert 'href="/contracts?ending=30&amp;department=2"' in html
    assert 'href="/contracts?notice=missed&amp;department=2"' in html
    assert 'href="/contracts?department=2"' in html  # the Total card


def test_money_section(monkeypatch):
    html = _get(monkeypatch).text

    assert 'id="money-in-force">$900,000.00<' in html
    assert 'id="money-yearly">$400,000.00<' in html
    assert 'id="money-ending">$55,000.00<' in html


def test_ending_soon_list_with_day_badges(monkeypatch):
    html = _get(monkeypatch).text
    section = html[html.index('id="ending-soon"') : html.index('id="cancel-by"')]

    assert "<strong>1</strong> within 30 days" in section
    assert "<strong>2</strong> within 90 days" in section
    assert 'href="/contracts/31">Soon Co.</a>' in section and "Synthetic Cardiology" in section
    assert 'due-30">12 days<' in section
    assert 'due-60">58 days<' in section
    assert "ends Jan 5, 2027" in section


def test_cancel_by_list_shows_missed_and_upcoming_differently(monkeypatch):
    html = _get(monkeypatch).text
    section = html[html.index('id="cancel-by"') : html.index('id="breakdown"')]

    assert "<strong>1</strong> missed" in section
    assert 'due-missed" title="Cancel-by date was Nov 20, 2026">Missed Nov 20, 2026<' in section
    assert "Cancel by Dec 20, 2026" in section and "renews Jan 20, 2027" in section
    assert "will renew" in section


def test_one_day_left_is_singular(monkeypatch):
    rows = [dict(make_dashboard()["ending_soon"][0], days_left=1)]

    html = _get(monkeypatch, dashboard=make_dashboard(ending_soon=rows)).text

    assert 'due-30">1 day<' in html


def test_breakdown_tables_link_to_filtered_lists_and_scale_the_bars(monkeypatch):
    html = _get(monkeypatch).text
    by_type = html[html.index('id="by-type"') : html.index('id="top-counterparties"')]

    assert 'href="/contracts?category=in_force&amp;type=supplies"' in by_type
    assert 'value="600000.00" max="600000.00"' in by_type
    assert 'value="300000.00" max="600000.00"' in by_type
    assert "$600,000.00" in by_type
    assert 'counterparty=Big%20Supplier%20Inc."' in html


def test_all_zero_values_do_not_break_the_bars(monkeypatch):
    by_type = [{"contract_type": "supplies", "count": 1, "value": Decimal("0.00")}]

    html = _get(monkeypatch, dashboard=make_dashboard(by_type=by_type)).text

    assert 'value="0.00" max="1"' in html


def test_department_table_for_a_user_with_several_departments(monkeypatch):
    html = _get(monkeypatch).text
    section = html[html.index('id="departments"') :]

    assert 'href="/?department=1">Synthetic Cardiology</a>' in section
    assert 'href="/?department=2">Synthetic Radiology</a>' in section
    assert "$880,000.50" in section


def test_department_picker_marks_the_chosen_department(monkeypatch):
    html = _get(monkeypatch, url="/?department=2").text

    assert '<option value="2" selected>Synthetic Radiology</option>' in html
    assert '<h1 class="page-title mb-1">Synthetic Radiology</h1>' in html
    assert 'id="departments"' not in html  # a single department: no table of departments


def test_single_department_user_gets_no_picker_and_their_department_as_title(monkeypatch):
    html = _get(monkeypatch, departments=DEPARTMENTS[:1], summaries=[], key="employee").text

    assert '<h1 class="page-title mb-1">Synthetic Cardiology</h1>' in html
    assert 'id="department"' not in html and 'id="departments"' not in html


@pytest.mark.parametrize("raw", ["abc", "99", "-1", "1.5", "1;DROP TABLE contracts"])
def test_bad_or_unknown_department_is_404(monkeypatch, raw):
    response = _get(monkeypatch, url=f"/?department={raw}")

    assert response.status_code == 404


def test_blank_department_means_all(monkeypatch):
    assert _get(monkeypatch, url="/?department=").status_code == 200


def test_the_chosen_department_is_passed_to_the_query(monkeypatch):
    seen = []
    _get(monkeypatch, dashboard=lambda user, department_id=None: seen.append(department_id) or make_dashboard(),
         url="/?department=2")

    assert seen == [2]


@pytest.mark.parametrize("failing", ["dashboard", "departments"])
@pytest.mark.parametrize("error", [pyodbc.Error("db down"), RuntimeError("no conn string")])
def test_home_page_database_error_gives_503(monkeypatch, failing, error):
    def broken(user, *args):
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


def test_department_summaries_keep_empty_departments_and_sort_by_name(monkeypatch):
    rows = [
        _Row(department_id=1, name="A", total=0, active=0, coming_due=0, expired=0, in_force_value=0),
        _Row(department_id=2, name="B", total=4, active=2, coming_due=1, expired=1,
             in_force_value=Decimal("10.5")),
    ]
    log = _fake_connection(monkeypatch, rows)

    result = queries.list_department_summaries({"role": "Admin"})

    sql = " ".join(log[0][0].split())
    assert "LEFT JOIN contracts" in sql and "WHERE 1 = 1" in sql and sql.endswith("ORDER BY d.name")
    assert result[0] == {"department_id": 1, "name": "A", "total": 0, "active": 0, "coming_due": 0,
                         "expired": 0, "in_force_value": Decimal("0.00")}
    assert result[1]["in_force_value"] == Decimal("10.50")


def test_counts_sql_uses_database_date_and_case():
    sql = queries.DASHBOARD_TOTALS_SQL

    assert "CAST(GETDATE() AS DATE)" in sql
    assert "DATEADD(DAY, 90" in sql


def test_yearly_cost_is_never_spread_over_less_than_one_year():
    sql = " ".join(queries.YEARLY_COST.split())

    assert "<= 365 THEN c.value ELSE c.value * 365.0 /" in sql


def test_cancel_by_is_end_date_minus_notice_days_for_auto_renewing_contracts_only():
    assert queries.CANCEL_BY == "DATEADD(DAY, -c.notice_period_days, c.end_date)"
    for condition in queries.NOTICE_CONDITIONS.values():
        assert "c.auto_renew = 1" in condition and "c.notice_period_days IS NOT NULL" in condition
        assert queries.IN_FORCE in condition  # an ended contract has no cancel-by date to act on


def test_dashboard_converts_rows_and_rounds_money(monkeypatch):
    totals = _Row(total=3, active=1, coming_due=1, expired=1, ending_30=0, ending_60=1, ending_90=1,
                  in_force_value=Decimal("1000.005"), yearly_cost=Decimal("333.3333333"),
                  ending_value=None, notice_missed=1, notice_upcoming=0)
    log = []
    results = [[totals], [], [], [], []]

    class Cursor(_FakeCursor):
        def execute(self, sql, *params):
            self.log.append((sql, params))
            self._next = results[len(self.log) - 1]
            return self

        def fetchone(self):
            return self._next[0]

        def fetchall(self):
            return self._next

    class Conn(_FakeConn):
        def cursor(self):
            return Cursor(None, self.log)

    monkeypatch.setattr(queries, "get_connection", lambda: Conn(None, log))

    d = queries.get_dashboard({"role": "Admin"})

    assert d["money"] == {"in_force_value": Decimal("1000.00"), "yearly_cost": Decimal("333.33"),
                          "ending_value": Decimal("0.00")}
    assert d["ending"] == {"d30": 0, "d60": 1, "d90": 1}
    assert d["notice"]["missed"] == 1 and d["by_type"] == [] and d["ending_soon"] == []
    assert date.today() and len(log) == 5
