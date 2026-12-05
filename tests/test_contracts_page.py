import re
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pyodbc
from fastapi.testclient import TestClient

from app import main
from db import queries

URL = "/aditi-load-contracts/contracts"

ROW = {
    "contract_id": 1,
    "vendor": "Synthetic Vendor Inc.",
    "contract_type": "consulting",
    "start_date": date(2025, 1, 1),
    "end_date": date(2026, 12, 31),
    "auto_renew": False,
    "notice_period_days": None,
    "value": Decimal("81600"),
    "department": "Synthetic Cardiology",
}


def _client(monkeypatch, rows=(ROW,), calls=None):
    def fake(sort, direction):
        if calls is not None:
            calls.append((sort, direction))
        return list(rows)

    monkeypatch.setattr(queries, "get_contract_list", fake)
    return TestClient(main.app)


def test_url_ends_with_branch_and_contracts():
    assert URL.endswith("aditi-load-contracts/contracts")
    assert any(r.path == URL for r in main.app.routes)


def test_page_shows_renamed_columns_and_row(monkeypatch):
    html = _client(monkeypatch).get(URL).text
    for header in ("Vendor", "Contract Type", "End Date", "Value", "Department"):
        assert header in html
    assert "Counterparty" not in html
    assert "Synthetic Vendor Inc." in html
    assert "$81,600.00" in html
    assert "2026-12-31" in html


def test_no_javascript(monkeypatch):
    assert "<script" not in _client(monkeypatch).get(URL).text


def test_default_headers_link_to_ascending_except_active_column(monkeypatch):
    html = _client(monkeypatch).get(URL).text
    assert 'href="?sort=vendor&amp;direction=asc"' in html
    # Default sort is end date ascending, so clicking it again goes descending.
    assert 'href="?sort=end_date&amp;direction=desc"' in html


def test_clicking_sorted_column_flips_direction(monkeypatch):
    html = (
        _client(monkeypatch)
        .get(URL, params={"sort": "value", "direction": "desc"})
        .text
    )
    assert 'href="?sort=value&amp;direction=asc"' in html
    assert "▼" in html


def test_rows_are_colored_by_expiry(monkeypatch):
    today = date.today()
    rows = [
        {**ROW, "vendor": "Old Vendor", "end_date": today - timedelta(days=5)},
        {**ROW, "vendor": "Soon Vendor", "end_date": today + timedelta(days=10)},
        {**ROW, "vendor": "Later Vendor", "end_date": today + timedelta(days=200)},
    ]
    html = _client(monkeypatch, rows=rows).get(URL).text
    for vendor, tone in (("Old", "expired"), ("Soon", "due"), ("Later", "active")):
        row = html.split("<tbody>")[1].split(f"{vendor} Vendor")[0].rsplit("<tr", 1)[1]
        assert f"row-{tone}" in row


def test_sort_params_are_passed_through(monkeypatch):
    calls = []
    _client(monkeypatch, calls=calls).get(
        URL, params={"sort": "value", "direction": "desc"}
    )
    assert calls == [("value", "desc")]


def test_invalid_sort_params_fall_back_to_defaults(monkeypatch):
    calls = []
    _client(monkeypatch, calls=calls).get(
        URL, params={"sort": "1; DROP TABLE contracts", "direction": "sideways"}
    )
    assert calls == [("end_date", "asc")]


def test_empty_state(monkeypatch):
    html = _client(monkeypatch, rows=()).get(URL).text
    assert "No contracts found" in html


def test_database_error_returns_503(monkeypatch):
    def boom(sort, direction):
        raise pyodbc.Error("down")

    monkeypatch.setattr(queries, "get_contract_list", boom)
    response = TestClient(main.app).get(URL)
    assert response.status_code == 503
    assert "Cannot load contracts" in response.text


# --- the query itself, with a fake connection ---


class FakeCursor:
    def __init__(self):
        self.sql = None

    def execute(self, sql, *params):
        self.sql = sql
        return self

    def fetchall(self):
        return [
            SimpleNamespace(
                contract_id=1,
                counterparty="V",
                contract_type="t",
                start_date=date(2025, 1, 1),
                end_date=date(2026, 1, 1),
                auto_renew=0,
                notice_period_days=None,
                value=Decimal("1"),
                department="D",
            )
        ]


class FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self._cursor


def _sql_for(monkeypatch, sort, direction):
    cursor = FakeCursor()
    monkeypatch.setattr(queries, "get_connection", lambda: FakeConnection(cursor))
    queries.get_contract_list(sort, direction)
    return cursor.sql


def test_query_orders_by_allowed_column(monkeypatch):
    sql = _sql_for(monkeypatch, "department", "desc")
    assert "ORDER BY d.name DESC" in sql
    assert "JOIN departments" in sql


def test_query_never_uses_unknown_sort_text(monkeypatch):
    sql = _sql_for(monkeypatch, "x; DROP TABLE contracts", "desc; --")
    assert "DROP" not in sql
    assert "ORDER BY c.end_date ASC" in sql


def test_query_maps_vendor_to_counterparty(monkeypatch):
    sql = _sql_for(monkeypatch, "vendor", "asc")
    assert "ORDER BY c.counterparty ASC" in sql


def test_status_column_shows_days_metric(monkeypatch):
    today = date.today()
    rows = [
        {**ROW, "vendor": "Old Vendor", "end_date": today - timedelta(days=5)},
        {**ROW, "vendor": "Soon Vendor", "end_date": today + timedelta(days=10)},
    ]
    html = _client(monkeypatch, rows=rows).get(URL).text
    assert "Expired 5 days ago" in html
    assert "Expires in 10 days" in html


def test_page_links_theme_stylesheet(monkeypatch):
    assert "css/app.css" in _client(monkeypatch).get(URL).text


def test_days_metric_has_its_own_column(monkeypatch):
    html = _client(monkeypatch).get(URL).text
    assert "Days to Expiry" in html
    assert 'class="days-cell' in html


def test_every_cell_in_a_row_gets_the_row_color():
    css = (main.APP_DIR / "static" / "css" / "app.css").read_text(encoding="utf-8")
    for tone in ("expired", "due", "active"):
        pattern = rf"tr\.row-{tone}\s+> td \{{ background-color: var\(--{tone}-soft\)"
        assert re.search(pattern, css)


def test_theme_uses_gifford_palette():
    css = (main.APP_DIR / "static" / "css" / "app.css").read_text(encoding="utf-8")
    for color in ("#005f2f", "#98c043", "#f1f9e5", "#e8f2dd", "#3c4442"):
        assert color in css
    assert "http" not in css.replace("https://", "")  # no external resources
    assert "@import" not in css and "fonts.googleapis" not in css
