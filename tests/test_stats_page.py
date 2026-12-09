from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app import main, stats_view


@pytest.fixture(autouse=True)
def _as_logged_in_user(logged_in_client):
    """These tests are about the page, not login (see tests/test_login.py)."""


TODAY = date(2026, 12, 5)


def row(dept, start, end, value):
    return {
        "department": dept,
        "start_date": start,
        "end_date": end,
        "value": Decimal(value),
    }


ROWS = [
    row("Cardiology", date(2025, 1, 1), date(2025, 12, 31), 365000),
    row("Cardiology", date(2026, 1, 1), date(2026, 6, 30), 181000),
    row("Radiology", date(2025, 7, 1), date(2027, 6, 30), 730000),
    row("Pharmacy", date(2026, 3, 1), date(2026, 5, 31), 92000),
]


def test_department_shares_add_up_to_100():
    depts = stats_view.department_stats(ROWS)
    assert sum(d["count_pct"] for d in depts) == 100
    assert abs(sum(d["spend_pct"] for d in depts) - 100) < 1e-9
    by = {d["name"]: d for d in depts}
    assert by["Cardiology"]["count"] == 2
    assert by["Cardiology"]["count_pct"] == 50
    assert by["Cardiology"]["spend"] == Decimal(546000)


def test_departments_sorted_with_stable_colors():
    depts = stats_view.department_stats(ROWS)
    assert [d["name"] for d in depts] == ["Cardiology", "Pharmacy", "Radiology"]
    assert [d["index"] for d in depts] == [0, 1, 2]


def test_quarterly_spend_adds_up_to_each_contract_value():
    quarters, spend = stats_view.quarterly_spend(ROWS)
    for dept in ("Cardiology", "Radiology", "Pharmacy"):
        total = sum(v["value"] for v in ROWS if v["department"] == dept)
        assert abs(sum(spend[dept]) - total) < Decimal("0.0001")
    # First quarter is 2025 Q1, last is 2027 Q2.
    assert quarters[0] == 2025 * 4 and quarters[-1] == 2027 * 4 + 1


def test_quarterly_spread_known_example():
    # One non-leap year, $365,000: exactly $1,000 per day.
    one = [row("A", date(2025, 1, 1), date(2025, 12, 31), 365000)]
    _, spend = stats_view.quarterly_spend(one)
    assert spend["A"][0] == Decimal(90000)  # Jan-Mar: 90 days
    assert spend["A"][1] == Decimal(91000)  # Apr-Jun: 91 days


def test_pie_slices_follow_metric():
    depts = stats_view.department_stats(ROWS)
    count = stats_view.pie_slices(depts, "count")["slices"]
    spend = stats_view.pie_slices(depts, "spend")["slices"]
    assert [round(s["pct"]) for s in count] == [50, 25, 25]
    assert round(spend[2]["pct"]) == 53  # Radiology: 730k of 1,368k
    assert all(s["path"].startswith("M ") for s in count)


def test_pie_single_department_is_a_full_circle():
    depts = stats_view.department_stats([ROWS[0]])
    pie = stats_view.pie_slices(depts, "count")
    assert pie["slices"] == [] and pie["full"]["name"] == "Cardiology"


def test_unknown_metric_falls_back_to_count():
    assert stats_view.clean_metric("nonsense") == "count"
    assert stats_view.clean_metric(None) == "count"
    assert stats_view.clean_metric("spend") == "spend"


def test_toggle_links():
    view = stats_view.build_stats(ROWS, TODAY, "spend")
    assert [(t["url"], t["active"]) for t in view["toggle"]] == [
        ("/stats?metric=count", False),
        ("/stats?metric=spend", True),
    ]


def test_bar_chart_uses_whole_number_ticks():
    bars = stats_view.bar_chart(stats_view.department_stats(ROWS))
    assert [g["label"] for g in bars["grid"]] == ["0", "1", "2"]
    assert bars["bars"][0]["count"] == 2


def test_today_marker_inside_range_only():
    depts = stats_view.department_stats(ROWS)
    assert stats_view.line_chart(ROWS, depts, TODAY)["today_x"] is not None
    assert stats_view.line_chart(ROWS, depts, date(2040, 1, 1))["today_x"] is None


def test_money_short_and_nice_ticks():
    assert stats_view.money_short(2_400_000) == "$2.4M"
    assert stats_view.money_short(1_000_000) == "$1M"
    assert stats_view.money_short(150_000) == "$150k"
    assert stats_view.nice_ticks(290_000) == [0, 100_000, 200_000, 300_000]


def _client(monkeypatch, rows=ROWS):
    monkeypatch.setattr(main, "get_contracts_for_stats", lambda: rows)
    return TestClient(main.app)


def test_page_has_three_charts_no_script_and_no_outside_links(monkeypatch):
    html = _client(monkeypatch).get("/stats").text
    assert html.count("<svg") == 3
    assert "<polyline" in html and "<rect" in html and "<path" in html
    assert "<script" not in html.lower()
    # Only the app's own stylesheet links (served as http://testserver) may appear.
    outside = html.replace("http://testserver", "")
    assert "http://" not in outside and "https://" not in outside
    assert "Share of each department" in html


def test_page_toggle_switches_legend_to_dollars(monkeypatch):
    client = _client(monkeypatch)
    assert "$730,000" in client.get("/stats?metric=spend").text
    assert "$730,000" not in client.get("/stats").text


def test_page_with_no_contracts_shows_message(monkeypatch):
    html = _client(monkeypatch, rows=[]).get("/stats").text
    assert "nothing to chart" in html
    assert "<svg" not in html


def test_page_shows_error_banner_when_database_is_down(monkeypatch):
    def boom():
        raise RuntimeError("no db")

    monkeypatch.setattr(main, "get_contracts_for_stats", boom)
    response = TestClient(main.app).get("/stats")
    assert response.status_code == 503
    assert "Cannot reach the database" in response.text
