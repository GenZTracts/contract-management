from datetime import date
from decimal import Decimal

import pyodbc
from fastapi.testclient import TestClient

from app import main
from db import queries

SAMPLE = [
    {
        "counterparty": "Pinegrove Meridian Corp.",
        "contract_type": "equipment lease",
        "start_date": date(2024, 12, 1),
        "end_date": date(2026, 11, 30),
        "value": Decimal("81600.00"),
        "department": "Synthetic Cardiology",
        "department_id": 1,
    },
    {
        "counterparty": "Kestrel Hollow LLC",
        "contract_type": "supplies",
        "start_date": date(2026, 10, 1),
        "end_date": date(2031, 9, 30),
        "value": Decimal("2400000.00"),
        "department": "Synthetic Radiology",
        "department_id": 2,
    },
]


def get(monkeypatch, contracts):
    monkeypatch.setattr(main, "get_contract_list", lambda *a, **k: contracts)
    return TestClient(main.app).get("/contracts")


def test_page_lists_only_the_five_columns(monkeypatch):
    html = get(monkeypatch, SAMPLE).text
    for header in (
        "Counterparty",
        "Contract type",
        "End date",
        "Status",
        "Action",
        "Value",
        "Department",
    ):
        assert f">{header}</span>" in html
    table_head = html.split('class="contracts-table"')[1].split("</thead>")[0]
    assert table_head.count("<th ") == 7
    assert "Pinegrove Meridian Corp." in html
    assert "Equipment Lease" in html
    assert "Nov 30, 2026" in html
    assert "$81,600" in html


def test_chart_totals_by_department_with_scaled_bars(monkeypatch):
    monkeypatch.setattr(main, "today", lambda: AS_OF)
    html = get(monkeypatch, SAMPLE).text
    assert "width: 100.0%" in html  # Radiology, the longest bar
    assert "width: 3.4%" in html  # Cardiology: 81,600 of 2,400,000
    assert "$2,400,000" in html
    assert "1 contract</small>" in html


def with_status(contracts):
    return [
        {**c, "status": main.contract_status(c["start_date"], c["end_date"], AS_OF)}
        for c in contracts
    ]


def test_value_by_department_sums_and_sorts():
    rows = main.value_by_department(with_status(SAMPLE + [SAMPLE[0]]))
    assert [r["department"] for r in rows] == [
        "Synthetic Radiology",
        "Synthetic Cardiology",
    ]
    assert rows[1]["total"] == 163200.0
    assert rows[1]["count"] == 2


def test_chart_splits_each_bar_by_status():
    coming_due = {
        **SAMPLE[1],
        "end_date": date(2026, 12, 20),
        "value": Decimal("600000.00"),
    }
    rows = main.value_by_department(with_status(SAMPLE + [coming_due]))
    radiology = rows[0]
    assert radiology["count"] == 2
    assert [(g["label"], g["count"]) for g in radiology["segments"]] == [
        ("Active", 1),
        ("Coming due", 1),
    ]
    # Segments add up to the department total and to the bar length.
    assert sum(g["value"] for g in radiology["segments"]) == radiology["total"]
    assert sum(g["width"] for g in radiology["segments"]) == 100.0
    cardiology = rows[1]
    assert [g["label"] for g in cardiology["segments"]] == ["Expired"]


def test_chart_page_shows_legend_and_segment_tooltips(monkeypatch):
    monkeypatch.setattr(main, "today", lambda: AS_OF)
    html = get(monkeypatch, SAMPLE).text
    assert "Coming due</li>" in html
    assert 'class="bar-seg seg-expired"' in html
    assert 'class="bar-seg seg-ok"' in html
    assert 'title="Expired: 1 contract, $81,600"' in html


def test_empty_and_database_error_states(monkeypatch):
    assert "No contracts yet" in get(monkeypatch, []).text

    def boom(*args, **kwargs):
        raise pyodbc.Error("down")

    monkeypatch.setattr(main, "get_contract_list", boom)
    response = TestClient(main.app).get("/contracts")
    assert response.status_code == 503
    assert "Cannot load contracts" in response.text


# --- Sorting -----------------------------------------------------------------


def test_sort_choice_reaches_the_query(monkeypatch):
    seen = {}

    def fake(sort, direction):
        seen["args"] = (sort, direction)
        return SAMPLE

    monkeypatch.setattr(main, "get_contract_list", fake)
    html = TestClient(main.app).get("/contracts?sort=value&dir=desc").text
    assert seen["args"] == ("value", "desc")
    assert 'aria-sort="descending"' in html
    assert "<form" not in html


def test_unknown_sort_falls_back_to_default(monkeypatch):
    seen = {}

    def fake(sort, direction):
        seen["args"] = (sort, direction)
        return SAMPLE

    monkeypatch.setattr(main, "get_contract_list", fake)
    TestClient(main.app).get("/contracts?sort=x;DROP TABLE contracts&dir=sideways")
    assert seen["args"] == ("end_date", "asc")


def test_every_column_has_ascending_and_descending_arrows(monkeypatch):
    html = get(monkeypatch, SAMPLE).text
    for key in (
        "counterparty",
        "contract_type",
        "end_date",
        "status",
        "action",
        "value",
        "department",
    ):
        assert f"/contracts?sort={key}&amp;dir=asc" in html
        assert f"/contracts?sort={key}&amp;dir=desc" in html
    assert html.count('title="Ascending"') == 7
    assert html.count('title="Descending"') == 7


def test_current_sort_arrow_is_highlighted(monkeypatch):
    monkeypatch.setattr(main, "get_contract_list", lambda *a, **k: SAMPLE)
    html = TestClient(main.app).get("/contracts?sort=value&dir=desc").text
    assert html.count('class="on"') == 1
    on_link = html.split('class="on"')[0].rsplit("<a ", 1)[1]
    assert "sort=value&amp;dir=desc" in on_link


class FakeCursor:
    def __init__(self, row=None):
        self.sql = None
        self.params = None
        self.row = row

    def execute(self, sql, *params):
        self.sql = sql
        self.params = params
        return self

    def fetchall(self):
        return []

    def fetchone(self):
        return self.row


class FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self._cursor


def run_query(monkeypatch, sort, direction):
    cursor = FakeCursor()
    monkeypatch.setattr(queries, "get_connection", lambda: FakeConn(cursor))
    queries.get_contract_list(sort, direction)
    return cursor.sql


def test_query_orders_by_whitelisted_column(monkeypatch):
    sql = run_query(monkeypatch, "value", "desc")
    assert "ORDER BY c.value DESC, c.counterparty ASC" in sql
    assert "ORDER BY d.name ASC" in run_query(monkeypatch, "department", None)


def test_query_never_contains_user_input(monkeypatch):
    sql = run_query(monkeypatch, "end_date; DROP TABLE contracts--", "desc; --")
    assert "DROP" not in sql
    assert "ORDER BY c.end_date ASC" in sql


def test_no_sort_column_is_listed_twice_in_order_by(monkeypatch):
    for key in queries.SORT_COLUMNS:
        for direction in ("asc", "desc"):
            sql = run_query(monkeypatch, key, direction)
            order_by = sql.split("ORDER BY")[1]
            columns = [part.split()[0] for part in order_by.split(",")]
            assert len(columns) == len(set(columns)), (key, direction, order_by)


def test_counterparty_sort_has_no_tie_breaker(monkeypatch):
    sql = run_query(monkeypatch, "counterparty", "desc")
    assert sql.split("ORDER BY")[1].strip() == "c.counterparty DESC"


# --- Status badge and Action details -----------------------------------------

AS_OF = date(2026, 12, 4)


def status(start, end):
    return main.contract_status(start, end, AS_OF)


def test_expired_contract_shows_days_expired_and_days_it_was_active():
    s = status(date(2024, 12, 1), date(2026, 11, 30))
    assert s["label"] == "Expired"
    assert s["level"] == "expired"
    assert s["headline"] == "Expired 4 days ago"
    assert s["detail"] == "Was active 730 days"  # Dec 1 2024 to Nov 30 2026, inclusive


def test_expired_yesterday_uses_singular_wording():
    s = status(date(2026, 12, 2), date(2026, 12, 3))
    assert s["headline"] == "Expired 1 day ago"
    assert s["detail"] == "Was active 2 days"


def test_active_contract_shows_days_left_and_days_active_so_far():
    s = status(date(2026, 10, 1), date(2031, 9, 30))
    assert s["label"] == "Active"
    assert s["level"] == "ok"
    assert s["headline"] == "1761 days left"
    assert s["detail"] == "Active for 65 days so far"


def test_coming_due_covers_today_through_thirty_days_out():
    assert status(date(2026, 1, 1), date(2026, 12, 4))["headline"] == "Expires today"
    assert status(date(2026, 1, 1), date(2026, 12, 4))["label"] == "Coming due"
    assert status(date(2026, 1, 1), date(2026, 12, 5))["headline"] == "1 day left"
    assert status(date(2026, 1, 1), date(2027, 1, 3))["label"] == "Coming due"  # 30
    assert status(date(2026, 1, 1), date(2027, 1, 4))["label"] == "Active"  # 31
    assert status(date(2026, 1, 1), date(2026, 12, 3))["label"] == "Expired"  # -1


def test_contract_that_has_not_started_says_when_it_starts():
    s = status(date(2027, 1, 1), date(2028, 1, 1))
    assert s["detail"] == "Starts in 28 days"


def test_coming_due_window_matches_the_sql_rule():
    assert main.COMING_DUE_DAYS == 30


def test_page_shows_status_and_action_columns(monkeypatch):
    monkeypatch.setattr(main, "today", lambda: AS_OF)
    html = get(monkeypatch, SAMPLE).text
    assert ">Status</span>" in html and ">Action</span>" in html
    assert "status-expired" in html and ">Expired</span>" in html
    assert "Expired 4 days ago" in html
    assert "Was active 730 days" in html
    assert "status-ok" in html and ">Active</span>" in html
    assert "1761 days left" in html
    assert "Active for 65 days so far" in html


def test_status_and_action_sort_by_end_date(monkeypatch):
    for key in ("status", "action"):
        sql = run_query(monkeypatch, key, "asc")
        assert "ORDER BY c.end_date ASC, c.counterparty ASC" in sql


def test_query_selects_start_date(monkeypatch):
    assert "c.start_date" in run_query(monkeypatch, None, None)


# --- Clickable departments and the department page --------------------------

DEPT_CONTRACTS = [
    {
        "counterparty": "Harrowgate Solutions Inc.",
        "contract_type": "staffing agency",
        "start_date": date(2024, 7, 1),
        "end_date": date(2026, 6, 30),
        "value": Decimal("148800.00"),
    },
    {
        "counterparty": "Galewind Enterprises LLC",
        "contract_type": "supplies",
        "start_date": date(2026, 3, 1),
        "end_date": date(2026, 12, 20),
        "value": Decimal("252000.00"),
    },
    {
        "counterparty": "Kestrel Hollow LLC",
        "contract_type": "supplies",
        "start_date": date(2026, 10, 1),
        "end_date": date(2031, 9, 30),
        "value": Decimal("2400000.00"),
    },
]


def dept_page(monkeypatch, department_id=2, department=None, contracts=None):
    monkeypatch.setattr(main, "today", lambda: AS_OF)
    dept = {"department_id": 2, "name": "Synthetic Radiology"}
    monkeypatch.setattr(
        main, "get_department", lambda i: dept if department is None else department
    )
    monkeypatch.setattr(
        main,
        "get_contracts_for_department",
        lambda i: DEPT_CONTRACTS if contracts is None else contracts,
    )
    return TestClient(main.app).get(f"/departments/{department_id}")


def test_chart_and_table_link_each_department_to_its_page(monkeypatch):
    html = get(monkeypatch, SAMPLE).text
    assert 'href="/departments/2"' in html  # Radiology
    assert 'href="/departments/1"' in html  # Cardiology
    assert html.count('href="/departments/2"') == 2  # chart label and table cell


def test_chart_rows_carry_the_department_id():
    rows = main.value_by_department(with_status(SAMPLE))
    assert {r["department"]: r["department_id"] for r in rows} == {
        "Synthetic Radiology": 2,
        "Synthetic Cardiology": 1,
    }


def test_department_page_shows_one_bar_per_contract_with_status(monkeypatch):
    response = dept_page(monkeypatch)
    html = response.text
    assert response.status_code == 200
    assert "Synthetic Radiology" in html
    for name in ("Harrowgate Solutions Inc.", "Galewind", "Kestrel Hollow LLC"):
        assert name in html
    # status of each: expired, coming due, active
    assert "Expired 157 days ago" in html and "status-expired" in html
    assert "16 days left" in html and "status-soon" in html
    assert "1761 days left" in html and "status-ok" in html
    assert html.count('class="bar-seg seg-') == 3
    assert "width: 100.0%" in html  # Kestrel is the largest
    assert "width: 6.2%" in html  # 148,800 of 2,400,000 is 6.2%
    assert "$2,400,000" in html


def test_department_page_summary_counts_and_total(monkeypatch):
    html = dept_page(monkeypatch).text
    assert "3 contracts" in html
    assert "$2,800,800 total value" in html
    assert "<strong>1</strong> Active" in html
    assert "<strong>1</strong> Coming due" in html
    assert "<strong>1</strong> Expired" in html
    assert 'href="/contracts"' in html


def test_department_page_unknown_department_is_404(monkeypatch):
    monkeypatch.setattr(main, "get_department", lambda i: None)
    response = TestClient(main.app).get("/departments/999")
    assert response.status_code == 404
    assert "could not find that department" in response.text


def test_department_page_with_no_contracts(monkeypatch):
    html = dept_page(monkeypatch, contracts=[]).text
    assert "no contracts yet" in html


def test_department_page_database_error_is_503(monkeypatch):
    def boom(*args):
        raise pyodbc.Error("down")

    monkeypatch.setattr(main, "get_department", boom)
    response = TestClient(main.app).get("/departments/2")
    assert response.status_code == 503
    assert "Cannot load this department" in response.text


def test_department_id_must_be_a_number(monkeypatch):
    assert TestClient(main.app).get("/departments/abc").status_code == 422


def test_department_queries_use_a_parameter(monkeypatch):
    cursor = FakeCursor(row=None)
    monkeypatch.setattr(queries, "get_connection", lambda: FakeConn(cursor))

    assert queries.get_department(5) is None
    assert "WHERE department_id = ?" in cursor.sql and cursor.params == (5,)

    assert queries.get_contracts_for_department(7) == []
    assert "WHERE department_id = ?" in cursor.sql and cursor.params == (7,)
    assert "7" not in cursor.sql


def test_department_query_returns_a_row_as_a_dict(monkeypatch):
    class Row:
        department_id = 2
        name = "Synthetic Radiology"

    cursor = FakeCursor(row=Row())
    monkeypatch.setattr(queries, "get_connection", lambda: FakeConn(cursor))
    assert queries.get_department(2) == {
        "department_id": 2,
        "name": "Synthetic Radiology",
    }


# --- Dashboard on the page ----------------------------------------------------


def test_page_draws_every_chart_without_javascript(monkeypatch):
    monkeypatch.setattr(main, "today", lambda: AS_OF)
    html = get(monkeypatch, SAMPLE).text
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
        assert heading in html
    assert html.count("<svg") >= 8
    assert "<script" not in html
    assert html.count("View as table") >= 6
    assert 'class="kpi"' in html


def test_dashboard_is_hidden_when_there_are_no_contracts(monkeypatch):
    html = get(monkeypatch, []).text
    assert "Dashboard" not in html and "No contracts yet" in html
