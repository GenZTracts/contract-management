from datetime import date, timedelta
from decimal import Decimal

import pyodbc
from fastapi.testclient import TestClient

from app import main
from db import queries

TABLE = "/aditi-load-contracts/contracts"
LANDING = "/dashboard/aditi-load-contracts/contracts"
CALENDAR = "/calendar/aditi-load-contracts/contracts"

BASE = {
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
        {
            **BASE,
            "vendor": "Old Vendor",
            "start_date": today - timedelta(days=400),
            "end_date": today - timedelta(days=5),
        },
        {
            **BASE,
            "vendor": "Soon Vendor",
            "start_date": today - timedelta(days=300),
            "end_date": today + timedelta(days=10),
            "auto_renew": True,
            "notice_period_days": 20,
        },
        {
            **BASE,
            "vendor": "Later Vendor",
            "department": "Synthetic Radiology",
            "contract_type": "supplies",
            "start_date": today - timedelta(days=100),
            "end_date": today + timedelta(days=200),
        },
    ]


def _get(monkeypatch, url, rows=None, **params):
    data = _rows() if rows is None else rows
    monkeypatch.setattr(queries, "get_contract_list", lambda s, d: list(data))
    return TestClient(main.app).get(url, params=params)


def _vendors(html):
    body = html.split("<tbody>")[1].split("</tbody>")[0]
    return [v for v in ("Old", "Soon", "Later") if f"{v} Vendor" in body]


# --- Dashboard ---


def test_landing_has_new_dashboard_panels(monkeypatch):
    html = _get(monkeypatch, LANDING).text
    for text in (
        "Contracts expiring over the next 12 months",
        "Value expiring by month",
        "Top vendors by value",
        "Status by department",
        "Automatic renewal",
    ):
        assert text in html
    assert html.count("col-item") >= 24  # 12 months in each of two charts
    text = " ".join(html.split())
    assert "<strong>1</strong> of 3 contracts renew automatically" in text


def test_landing_numbers_count_up_but_keep_real_text(monkeypatch):
    html = _get(monkeypatch, LANDING).text
    assert 'class="kpi-value count-up" style="--to: 3"' in html
    assert 'count-real">3<' in html


def test_landing_links_to_calendar(monkeypatch):
    assert f'href="{CALENDAR}"' in _get(monkeypatch, LANDING).text


# --- Table: search, filters, chips, tags, term bar, density ---


def test_table_has_search_form_with_options(monkeypatch):
    html = _get(monkeypatch, TABLE).text
    assert 'type="search"' in html and 'name="q"' in html
    assert "Synthetic Radiology" in html and "supplies" in html
    assert "All departments" in html and "All types" in html


def test_search_matches_vendor_type_or_department(monkeypatch):
    for text in ("later", "SUPPLIES", "radiology"):
        assert _vendors(_get(monkeypatch, TABLE, q=text).text) == ["Later"]


def test_department_and_type_filters(monkeypatch):
    html = _get(monkeypatch, TABLE, department="Synthetic Radiology").text
    assert _vendors(html) == ["Later"]
    assert _vendors(_get(monkeypatch, TABLE, type="supplies").text) == ["Later"]


def test_unknown_department_or_type_is_ignored(monkeypatch):
    html = _get(monkeypatch, TABLE, department="Nope", type="Nope").text
    assert _vendors(html) == ["Old", "Soon", "Later"]
    assert 'class="chips"' not in html


def test_search_text_is_escaped_in_page(monkeypatch):
    html = _get(monkeypatch, TABLE, q="<script>alert(1)</script>").text
    assert "<script>alert" not in html
    assert "No contracts match your search" in html


def test_chips_show_active_filters_and_can_remove_them(monkeypatch):
    html = _get(monkeypatch, TABLE, q="vendor", status="due").text
    chips = html.split('class="chips"')[1].split("</div>")[0]
    assert "Status: Coming Due" in chips and "Search: vendor" in chips
    assert 'href="?sort=end_date&amp;direction=asc&amp;q=vendor"' in chips
    assert 'href="?sort=end_date&amp;direction=asc&amp;status=due"' in chips
    assert "Clear all" in chips


def test_tab_counts_follow_the_search(monkeypatch):
    html = _get(monkeypatch, TABLE, q="later").text
    tabs = html.split('class="status-tabs"')[1].split("</nav>")[0]
    assert 'tab-count">1<' in tabs and 'tab-count">0<' in tabs


def test_sorting_keeps_search_and_filters(monkeypatch):
    html = _get(monkeypatch, TABLE, q="vendor", department="Synthetic Cardiology").text
    expected = (
        "sort=vendor&amp;direction=asc&amp;q=vendor&amp;department=Synthetic+Cardiology"
    )
    assert expected in html


def test_renews_automatically_and_notice_tags(monkeypatch):
    body = _get(monkeypatch, TABLE).text.split("<tbody>")[1]
    soon = body.split("Soon Vendor")[1].split("</tr>")[0]
    assert "Renews automatically" in soon
    assert "Notice window passed" in soon  # deadline was 10 days minus 20 ago
    old = body.split("Old Vendor")[1].split("</tr>")[0]
    assert "Renews automatically" not in old


def test_term_progress_bar_is_shown(monkeypatch):
    html = _get(monkeypatch, TABLE).text
    assert html.count('class="term-fill') == 3
    assert "% of the contract term has passed" in html


def test_rows_are_always_compact_with_no_density_option(monkeypatch):
    for params in ({}, {"density": "comfortable"}, {"density": "compact"}):
        html = _get(monkeypatch, TABLE, **params).text
        assert "density-compact" in html
        assert "Comfortable rows" not in html and "Compact rows" not in html
        assert "density-toggle" not in html
    # No link or form on the page offers a density choice.
    assert "density=" not in _get(monkeypatch, TABLE).text


def test_tags_are_neutral_and_never_use_status_colors(monkeypatch):
    html = _get(monkeypatch, TABLE).text
    body = html.split("<tbody>")[1]
    assert 'class="tag tag-renew"' in body and 'class="tag tag-notice"' in body
    assert "tag-expired" not in body and "tag-due" not in body
    css = (main.APP_DIR / "static" / "css" / "refine.css").read_text(encoding="utf-8")
    rule = css.split(".tag-renew, .tag-notice {")[1].split("}")[0]
    for status_color in ("var(--expired)", "var(--due)", "var(--active)", "#c0392b"):
        assert status_color not in rule


def test_dashboard_notice_tag_is_neutral_too(monkeypatch):
    html = _get(monkeypatch, LANDING).text
    assert "need notice attention" in html
    assert "tag-due" not in html and "tag-expired" not in html


def test_table_and_calendar_headers_are_green():
    css = (main.APP_DIR / "static" / "css" / "refine.css").read_text(encoding="utf-8")
    assert ".contracts-table thead th, .cal-weekday { background: #005f2f; }" in css
    assert "#2f3a36" not in css


def test_header_is_sticky_and_print_rules_exist():
    css = (main.APP_DIR / "static" / "css" / "features.css").read_text(encoding="utf-8")
    assert "position: sticky" in css
    assert "@media print" in css


# --- Calendar ---


def test_calendar_url_ends_with_branch_and_contracts():
    assert CALENDAR.endswith("aditi-load-contracts/contracts")
    assert CALENDAR in {r.path for r in main.app.routes}


def test_calendar_shows_contract_on_its_end_day(monkeypatch):
    rows = [{**BASE, "vendor": "Cal Vendor", "end_date": date(2027, 3, 15)}]
    html = _get(monkeypatch, CALENDAR, rows, month="2027-03").text
    assert "March 2027" in html
    assert "Cal Vendor" in html and "cal-event" in html
    assert "1 contract ending this month" in " ".join(html.split())
    assert "?month=2027-02" in html and "?month=2027-04" in html


def test_calendar_other_month_has_no_events(monkeypatch):
    rows = [{**BASE, "vendor": "Cal Vendor", "end_date": date(2027, 3, 15)}]
    html = _get(monkeypatch, CALENDAR, rows, month="2027-04").text
    assert "Cal Vendor" not in html
    assert "0 contracts ending this month" in " ".join(html.split())


def test_calendar_bad_month_falls_back_to_this_month(monkeypatch):
    html = _get(monkeypatch, CALENDAR, [BASE], month="garbage").text
    assert date.today().strftime("%B %Y") in html


def test_calendar_database_error_returns_503(monkeypatch):
    def boom(sort, direction):
        raise pyodbc.Error("down")

    monkeypatch.setattr(queries, "get_contract_list", boom)
    assert TestClient(main.app).get(CALENDAR).status_code == 503


# --- Dark mode, navigation, motion ---


def test_light_theme_by_default_with_toggle(monkeypatch):
    html = _get(monkeypatch, TABLE).text
    assert 'data-theme="light"' in html and 'data-bs-theme="light"' in html
    assert "Dark mode" in html and "theme=dark" in html


def test_dark_theme_from_query_sets_cookie_and_page(monkeypatch):
    response = _get(monkeypatch, TABLE, theme="dark")
    assert 'data-theme="dark"' in response.text
    assert "Light mode" in response.text
    assert "theme=dark" in response.headers.get("set-cookie", "")


def test_dark_theme_is_remembered_by_cookie(monkeypatch):
    monkeypatch.setattr(queries, "get_contract_list", lambda s, d: list(_rows()))
    client = TestClient(main.app)
    client.get(TABLE, params={"theme": "dark"})
    assert 'data-theme="dark"' in client.get(LANDING).text


def test_unknown_theme_is_ignored(monkeypatch):
    response = _get(monkeypatch, TABLE, theme="neon")
    assert 'data-theme="light"' in response.text
    assert "set-cookie" not in response.headers


def test_theme_toggle_keeps_the_other_query_parameters(monkeypatch):
    html = _get(monkeypatch, TABLE, status="due").text
    toggle = html.split('class="theme-toggle"')[1].split(">")[0]
    assert "status=due" in toggle


def test_navigation_links_on_every_page(monkeypatch):
    for url in (LANDING, TABLE, CALENDAR):
        html = _get(monkeypatch, url).text
        nav = html.split('class="app-nav-links"')[1].split("</nav>")[0]
        for target in (LANDING, TABLE, CALENDAR):
            assert f'href="{target}"' in nav


def test_dark_and_motion_rules_exist():
    css = (main.APP_DIR / "static" / "css" / "features.css").read_text(encoding="utf-8")
    assert '[data-theme="dark"]' in css
    assert "prefers-reduced-motion: reduce" in css
    assert "http" not in css.replace("https://", "")
