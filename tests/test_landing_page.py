from datetime import date, timedelta
from decimal import Decimal

import pyodbc
from fastapi.testclient import TestClient

from app import main
from db import queries

TABLE = "/aditi-load-contracts/contracts"
LANDING = "/dashboard/aditi-load-contracts/contracts"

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


def _rows():
    today = date.today()
    return [
        {**ROW, "vendor": "Old Vendor", "end_date": today - timedelta(days=5)},
        {**ROW, "vendor": "Soon Vendor", "end_date": today + timedelta(days=10)},
        {**ROW, "vendor": "Later Vendor", "end_date": today + timedelta(days=200)},
    ]


def _get(monkeypatch, url, rows, **params):
    monkeypatch.setattr(queries, "get_contract_list", lambda s, d: list(rows))
    return TestClient(main.app).get(url, params=params)


def _table_vendors(html):
    body = html.split("<tbody>")[1].split("</tbody>")[0]
    return [v for v in ("Old", "Soon", "Later") if f"{v} Vendor" in body]


# --- URLs ---


def test_every_new_url_ends_with_branch_and_contracts():
    assert LANDING.endswith("aditi-load-contracts/contracts")
    paths = {r.path for r in main.app.routes}
    assert LANDING in paths and TABLE in paths
    assert main.LANDING_URL == LANDING and main.TABLE_URL == TABLE


# --- Landing page ---


def test_landing_shows_labeled_status_boxes_linking_to_table(monkeypatch):
    html = _get(monkeypatch, LANDING, _rows()).text
    for label in ("Expired", "Coming Due", "Active"):
        assert f'kpi-label">{label}<' in html
    for key in ("expired", "due", "active"):
        assert f'href="{TABLE}?status={key}"' in html
    assert f'href="{TABLE}"' in html


def test_landing_has_dashboard_and_two_pies(monkeypatch):
    html = _get(monkeypatch, LANDING, _rows()).text
    for text in (
        "All Contracts",
        "Contracts by status",
        "Next contracts to expire",
        "Contract value by department",
        "Contract value by type",
    ):
        assert text in html
    assert html.count('class="pie"') == 2
    assert "pie-legend" in html
    assert "<script" not in html


def test_landing_status_counts(monkeypatch):
    html = _get(monkeypatch, LANDING, _rows()).text
    assert html.count('count-real">1<') == 3  # one expired, one due, one active
    assert 'count-real">3<' in html  # total


def test_landing_database_error_returns_503(monkeypatch):
    def boom(sort, direction):
        raise pyodbc.Error("down")

    monkeypatch.setattr(queries, "get_contract_list", boom)
    response = TestClient(main.app).get(LANDING)
    assert response.status_code == 503
    assert "Cannot load contracts" in response.text


def test_landing_empty_state(monkeypatch):
    html = _get(monkeypatch, LANDING, ()).text
    assert "No contracts found" in html
    assert "Contracts by status" not in html


def test_home_links_to_landing_and_table(monkeypatch):
    monkeypatch.setattr(main, "get_first_department", lambda: None)
    html = TestClient(main.app).get("/").text
    assert f'href="{LANDING}"' in html and f'href="{TABLE}"' in html
    assert "<title>Home - Contract Management</title>" in html


# --- Table page ---


def test_table_page_no_longer_has_the_dashboard(monkeypatch):
    html = _get(monkeypatch, TABLE, _rows()).text
    for text in ("Contracts by status", "Next contracts to expire", "Total value"):
        assert text not in html
    assert "<svg" not in html


def test_table_page_links_back_to_dashboard(monkeypatch):
    assert f'href="{LANDING}"' in _get(monkeypatch, TABLE, _rows()).text


def test_no_filter_shows_every_contract(monkeypatch):
    html = _get(monkeypatch, TABLE, _rows()).text
    assert _table_vendors(html) == ["Old", "Soon", "Later"]


def test_each_status_filter_shows_only_that_category(monkeypatch):
    cases = (("expired", ["Old"]), ("due", ["Soon"]), ("active", ["Later"]))
    for key, expected in cases:
        html = _get(monkeypatch, TABLE, _rows(), status=key).text
        assert _table_vendors(html) == expected


def test_filter_note_shows_counts_and_show_all_link(monkeypatch):
    html = _get(monkeypatch, TABLE, _rows(), status="expired").text
    assert "Showing only" in html and "1 of 3" in html
    assert 'href="?sort=end_date&amp;direction=asc"' in html


def test_sorting_keeps_the_status_filter(monkeypatch):
    html = _get(monkeypatch, TABLE, _rows(), status="due").text
    assert 'href="?sort=vendor&amp;direction=asc&amp;status=due"' in html


def test_unknown_status_is_ignored(monkeypatch):
    html = _get(monkeypatch, TABLE, _rows(), status="bogus").text
    assert _table_vendors(html) == ["Old", "Soon", "Later"]
    assert "Showing only" not in html


def test_filter_with_no_matches_says_so(monkeypatch):
    rows = [{**ROW, "end_date": date.today() + timedelta(days=200)}]
    html = _get(monkeypatch, TABLE, rows, status="expired").text
    assert "No expired contracts" in html


def test_landing_has_no_total_value_header(monkeypatch):
    html = _get(monkeypatch, LANDING, _rows()).text
    assert "Total value" not in html and "total-value" not in html
    # The dollar total still shows inside the All Contracts box.
    assert "$244,800" in html.split('kpi-label">Expired<')[0]


def test_pie_svg_is_a_full_circle(monkeypatch):
    html = _get(monkeypatch, LANDING, _rows()).text
    # Slice radius (r + half of stroke) must fit inside the viewBox so it is not cropped.
    assert 'viewBox="0 0 32 32"' in html
    assert 'cx="16" cy="16"' in html
    assert 7.9577 + 15.9155 / 2 <= 16


def test_pie_panels_span_full_width(monkeypatch):
    html = _get(monkeypatch, LANDING, _rows()).text
    assert html.count("panel-wide") >= 2


def test_table_page_has_four_header_tabs_with_counts(monkeypatch):
    html = _get(monkeypatch, TABLE, _rows()).text
    tabs = html.split('class="status-tabs"')[1].split("</nav>")[0]
    for label in ("All Contracts", "Expired", "Coming Due", "Active"):
        assert label in tabs
    assert tabs.index("All Contracts") < tabs.index("Expired")
    assert tabs.index("Expired") < tabs.index("Coming Due") < tabs.index("Active")
    assert 'tab-count">3<' in tabs
    assert tabs.count('tab-count">1<') == 3


def test_tabs_filter_and_mark_the_selected_one(monkeypatch):
    html = _get(monkeypatch, TABLE, _rows(), status="due").text
    tabs = html.split('class="status-tabs"')[1].split("</nav>")[0]
    assert 'href="?sort=end_date&amp;direction=asc&amp;status=expired"' in tabs
    assert 'href="?sort=end_date&amp;direction=asc"' in tabs  # All Contracts
    assert tabs.count("tab-selected") == 1
    assert 'aria-current="page"' in tabs
    assert "Coming Due" in tabs.split("tab-selected")[1]


def test_landing_has_banner_and_status_icons(monkeypatch):
    html = _get(monkeypatch, LANDING, _rows()).text
    assert 'class="hero"' in html and "Contract Dashboard" in html
    assert html.count("kpi-icon-svg") == 4
    assert "<script" not in html


def test_motion_is_disabled_for_reduced_motion_users():
    css = (main.APP_DIR / "static" / "css" / "app.css").read_text(encoding="utf-8")
    assert "prefers-reduced-motion: reduce" in css


def test_font_is_inter_and_self_hosted():
    css = (main.APP_DIR / "static" / "css" / "app.css").read_text(encoding="utf-8")
    assert 'font-family: "Inter"' in css
    assert "fonts.googleapis" not in css and "http" not in css.replace("https://", "")
    for weight in (300, 400, 500, 600):
        assert f"inter-latin-{weight}-normal.woff2" in css
        font = main.APP_DIR / "static" / "fonts" / f"inter-latin-{weight}-normal.woff2"
        assert font.read_bytes()[:4] == b"wOF2"
    assert (main.APP_DIR / "static" / "fonts" / "Inter-LICENSE.txt").exists()


def test_font_files_are_served(monkeypatch):
    response = TestClient(main.app).get("/static/fonts/inter-latin-400-normal.woff2")
    assert response.status_code == 200 and response.content[:4] == b"wOF2"
