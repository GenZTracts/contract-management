"""Tests for the /contracts page and db.queries.list_contracts. No SQL Server needed."""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import re

import pyodbc
import pytest
from fastapi.testclient import TestClient

import db.queries as queries
from app import main

ROWS = [
    {
        "counterparty": "Thistledown Co.",
        "start_date": date(2024, 1, 1),
        "end_date": date(2026, 12, 31),
        "value": Decimal("415000.00"),
        "contract_type": "maintenance",
        "department": "Synthetic Pharmacy",
    },
    {
        "counterparty": "Pinegrove Meridian Corp.",
        "start_date": date(2024, 12, 1),
        "end_date": date(2026, 11, 30),
        "value": Decimal("81600.00"),
        "contract_type": "equipment lease",
        "department": "Synthetic Cardiology",
    },
    {
        "counterparty": "Kestrel Hollow LLC",
        "start_date": date(2026, 10, 1),
        "end_date": date(2031, 9, 30),
        "value": Decimal("2400000.00"),
        "contract_type": "supplies",
        "department": "Synthetic Radiology",
    },
]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(main, "list_contracts", lambda: [dict(r) for r in ROWS])
    monkeypatch.setattr(main, "today", lambda: date(2026, 12, 5))
    return TestClient(main.app)


def order_of(html: str, names: list[str]) -> list[str]:
    return sorted(names, key=html.index)


def test_contracts_page_title_and_heading(client):
    html = client.get("/contracts").text
    assert "<title>Gifford Health Care Contracts</title>" in html
    assert (
        '<h1 class="h2 mb-3 text-center fw-bold">Gifford Health Care Contracts</h1>'
        in html
    )


def test_contracts_page_shows_the_six_columns_in_order(client):
    html = client.get("/contracts").text
    start = html.index("contracts-table")
    table = html[start : html.index("</table>", start)]
    assert table.count('<th scope="col"') == 6
    labels = [
        "Counterparty",
        "End date",
        "Value",
        "Contract type",
        "Department",
        "Status",
    ]
    assert order_of(table, labels) == labels


def test_contracts_page_formats_values(client):
    html = client.get("/contracts").text
    assert "Pinegrove Meridian Corp." in html
    assert "Nov 30, 2026" in html
    assert "$81,600.00" in html
    assert "$2,400,000.00" in html
    assert "Equipment lease" in html
    assert "Synthetic Cardiology" in html


def test_contracts_page_shows_no_other_contract_fields(client):
    html = client.get("/contracts").text
    for hidden in ["Services", "Start date", "Auto renew", "Notice", "Approved", "PDF"]:
        assert hidden not in html


def test_default_sort_is_value_highest_first(client):
    html = client.get("/contracts").text
    names = ["Thistledown Co.", "Pinegrove Meridian Corp.", "Kestrel Hollow LLC"]
    assert order_of(html, names) == [
        "Kestrel Hollow LLC",
        "Thistledown Co.",
        "Pinegrove Meridian Corp.",
    ]
    assert "sorted by value (highest first)" in html
    # Clicking Value again flips to lowest first.
    assert '<a href="/contracts?sort=value&amp;order=asc">' in html


def test_sort_by_value_ascending(client):
    html = client.get("/contracts?sort=value&order=asc").text
    names = ["Thistledown Co.", "Pinegrove Meridian Corp.", "Kestrel Hollow LLC"]
    assert order_of(html, names) == [
        "Pinegrove Meridian Corp.",
        "Thistledown Co.",
        "Kestrel Hollow LLC",
    ]
    assert 'aria-sort="ascending"' in html


def test_value_heading_sorts_highest_first_from_another_column(client):
    html = client.get("/contracts?sort=counterparty&order=asc").text
    assert '<a href="/contracts?sort=value&amp;order=desc">' in html
    assert '<a href="/contracts?sort=department&amp;order=asc">' in html


def test_sort_by_value_descending(client):
    html = client.get("/contracts?sort=value&order=desc").text
    names = ["Thistledown Co.", "Pinegrove Meridian Corp.", "Kestrel Hollow LLC"]
    assert order_of(html, names) == [
        "Kestrel Hollow LLC",
        "Thistledown Co.",
        "Pinegrove Meridian Corp.",
    ]
    assert 'aria-sort="descending"' in html


def test_sort_by_counterparty(client):
    html = client.get("/contracts?sort=counterparty").text
    names = ["Thistledown Co.", "Pinegrove Meridian Corp.", "Kestrel Hollow LLC"]
    assert order_of(html, names) == sorted(names)


def test_unknown_sort_and_order_fall_back_to_defaults(client):
    response = client.get(
        "/contracts?sort=services;DROP TABLE contracts&order=sideways"
    )
    assert response.status_code == 200
    assert 'aria-sort="descending"' in response.text
    assert "sorted by value (highest first)" in response.text


# --- "Sort by" dropdown -------------------------------------------------------

NAMES = ["Thistledown Co.", "Pinegrove Meridian Corp.", "Kestrel Hollow LLC"]


def option_values(html: str) -> list[str]:
    return re.findall(r'<option value="([^"]+)"', html)


def test_sort_by_dropdown_offers_both_directions_for_every_column(client):
    html = client.get("/contracts").text
    assert option_values(html) == [
        "counterparty-asc",
        "counterparty-desc",
        "end_date-asc",
        "end_date-desc",
        "value-desc",
        "value-asc",
        "contract_type-asc",
        "contract_type-desc",
        "department-asc",
        "department-desc",
        "state-asc",
        "state-desc",
    ]
    for label in [
        "Counterparty (A to Z)",
        "Counterparty (Z to A)",
        "End date (earliest first)",
        "End date (latest first)",
        "Value (highest first)",
        "Value (lowest first)",
        "Contract type (A to Z)",
        "Contract type (Z to A)",
        "Department (A to Z)",
        "Department (Z to A)",
        "Status (active first)",
        "Status (expired first)",
    ]:
        assert f">{label}</option>" in html


def test_sort_by_dropdown_is_a_get_form_with_a_button(client):
    html = client.get("/contracts").text
    assert 'method="get" action="/contracts"' in html
    assert '<select class="form-select w-auto" id="sort_by" name="sort_by">' in html
    assert '<button class="btn site-button" type="submit">Sort</button>' in html
    assert "<script" not in html


def test_sort_by_dropdown_marks_current_choice(client):
    html = client.get("/contracts").text
    assert re.search(r'value="value-desc"\s+selected>', html)
    html = client.get("/contracts?sort_by=end_date-desc").text
    assert re.search(r'value="end_date-desc"\s+selected>', html)
    assert html.count("selected>") == 1


@pytest.mark.parametrize(
    "sort_by, expected",
    [
        (
            "value-desc",
            ["Kestrel Hollow LLC", "Thistledown Co.", "Pinegrove Meridian Corp."],
        ),
        (
            "value-asc",
            ["Pinegrove Meridian Corp.", "Thistledown Co.", "Kestrel Hollow LLC"],
        ),
        (
            "end_date-asc",
            ["Pinegrove Meridian Corp.", "Thistledown Co.", "Kestrel Hollow LLC"],
        ),
        (
            "end_date-desc",
            ["Kestrel Hollow LLC", "Thistledown Co.", "Pinegrove Meridian Corp."],
        ),
        (
            "counterparty-asc",
            ["Kestrel Hollow LLC", "Pinegrove Meridian Corp.", "Thistledown Co."],
        ),
        (
            "counterparty-desc",
            ["Thistledown Co.", "Pinegrove Meridian Corp.", "Kestrel Hollow LLC"],
        ),
        (
            "contract_type-asc",
            ["Pinegrove Meridian Corp.", "Thistledown Co.", "Kestrel Hollow LLC"],
        ),
        (
            "contract_type-desc",
            ["Kestrel Hollow LLC", "Thistledown Co.", "Pinegrove Meridian Corp."],
        ),
        (
            "department-asc",
            ["Pinegrove Meridian Corp.", "Thistledown Co.", "Kestrel Hollow LLC"],
        ),
        (
            "department-desc",
            ["Kestrel Hollow LLC", "Thistledown Co.", "Pinegrove Meridian Corp."],
        ),
        (
            "state-asc",
            ["Kestrel Hollow LLC", "Thistledown Co.", "Pinegrove Meridian Corp."],
        ),
        (
            "state-desc",
            ["Pinegrove Meridian Corp.", "Thistledown Co.", "Kestrel Hollow LLC"],
        ),
    ],
)
def test_sort_by_dropdown_sorts_rows(client, sort_by, expected):
    html = client.get(f"/contracts?sort_by={sort_by}").text
    assert order_of(html, NAMES) == expected


def test_sort_by_caption_uses_plain_words(client):
    html = client.get("/contracts?sort_by=end_date-asc").text
    assert "sorted by end date (earliest first)" in html


@pytest.mark.parametrize("junk", ["services-asc", "value-sideways", "-", "value"])
def test_unknown_sort_by_falls_back_safely(client, junk):
    response = client.get(f"/contracts?sort_by={junk}")
    assert response.status_code == 200
    if junk == "services-asc":
        assert "sorted by value (highest first)" in response.text


# --- Row colors ------------------------------------------------------------


def row_for(html: str, name: str) -> str:
    end = html.index(name)
    return html[html.rindex("<tr", 0, end) : html.index("</tr>", end)]


def test_rows_are_colored_by_end_date(client):
    # Today is pinned to Dec 5, 2026.
    html = client.get("/contracts").text
    pinegrove = row_for(html, "Pinegrove Meridian Corp.")  # ended Nov 30, 2026
    thistledown = row_for(html, "Thistledown Co.")  # ends Dec 31, 2026
    kestrel = row_for(html, "Kestrel Hollow LLC")  # ends Sep 30, 2031
    assert pinegrove.startswith('<tr class="row-expired">')
    assert thistledown.startswith('<tr class="row-due_soon">')
    assert kestrel.startswith('<tr class="row-active">')


def test_status_column_says_state_in_words(client):
    html = client.get("/contracts").text
    status = '<td class="text-nowrap"><span class="row-state">{}</span></td>'
    assert status.format("Expired") in row_for(html, "Pinegrove")
    assert status.format("Due soon") in row_for(html, "Thistledown")
    assert status.format("Active") in row_for(html, "Kestrel")
    # Status is the last cell in each row.
    row = row_for(html, "Kestrel")
    assert row.rstrip().endswith(status.format("Active"))


def test_color_key_is_above_the_table(client):
    html = client.get("/contracts").text
    key = html.index('aria-label="Row colors"')
    assert key < html.index("contracts-table")
    for text in [
        "Active (more than 30 days left)",
        "Due soon (ends within 30 days)",
        "Expired",
    ]:
        assert text in html[key:]


def test_row_colors_stay_with_rows_when_sorted(client):
    html = client.get("/contracts?sort_by=counterparty-desc").text
    assert row_for(html, "Pinegrove").startswith('<tr class="row-expired">')


# --- Total spending per year ---------------------------------------------------


def trend_section(html: str) -> str:
    start = html.index('aria-labelledby="trend-heading"')
    return html[start : html.index("</section>", start)]


def test_trend_chart_totals_by_start_year(client):
    # Thistledown 2024 ($415,000) + Pinegrove 2024 ($81,600); Kestrel 2026.
    section = trend_section(client.get("/contracts").text)
    assert "<title>2024: $496,600</title>" in section
    assert "<title>2025: $0</title>" in section
    assert "<title>2026: $2,400,000</title>" in section
    assert section.count('<circle class="trend-dot"') == 3
    assert "<polyline" in section


def test_trend_chart_has_a_data_table_for_screen_readers(client):
    section = trend_section(client.get("/contracts").text)
    assert '<table class="visually-hidden">' in section
    assert '<tr><th scope="row">2024</th><td>$496,600</td></tr>' in section


def test_trend_chart_labels_only_the_latest_year(client):
    section = trend_section(client.get("/contracts").text)
    assert section.count('class="trend-value-label"') == 1


def test_trend_chart_ignores_sorting_and_chart_switch(client):
    def get(url):
        return trend_section(client.get(url).text)

    assert get("/contracts") == get("/contracts?sort_by=end_date-asc&chart=list")


# --- Charts under the summary boxes ------------------------------------------


def columns(html: str) -> list[str]:
    """The four summary columns, each a box with its chart under it."""
    section = html[
        html.index('aria-label="Contract summary"') : html.index("</section>")
    ]
    parts = section.split('<div class="col d-flex flex-column gap-3">')[1:]
    assert len(parts) == 4
    return parts


def test_each_box_has_its_chart_underneath(client):
    cols = columns(client.get("/contracts").text)
    expected = [
        ("Active", "Spending Percentages per Department", "spending-pie"),
        ("Expired", "Spending per Department", "spending-list"),
        ("Due soon", "Total Spending over Time", "trend-chart"),
        ("Total spending", "Spending per Department", "spending-bars"),
    ]
    for col, (box, title, chart_class) in zip(cols, expected):
        assert col.index(f'<h2 class="stat-label">{box}</h2>') < col.index(title)
        assert f">{title}</h3>" in col
        assert chart_class in col


def test_each_chart_appears_once(client):
    html = client.get("/contracts").text
    for chart_class in [
        "spending-pie",
        "spending-list",
        "trend-chart",
        "spending-bars",
    ]:
        assert len(re.findall(rf'class="{chart_class}[ "]', html)) == 1, chart_class


def test_old_chart_switch_and_side_panel_are_gone(client):
    html = client.get("/contracts").text
    assert "chart-switch" not in html
    assert "<aside" not in html
    assert "chart=" not in html
    assert "Total spending per year" not in html


def test_charts_come_before_the_table(client):
    html = client.get("/contracts").text
    assert html.index("</section>") < html.index("contracts-table")
    assert html.index("Gifford Health Care Contracts</h1>") < html.index("spending-pie")


def test_list_shows_percents_and_amounts(client):
    col = columns(client.get("/contracts").text)[1]
    for text in ["Synthetic Radiology", "82.9%", "$2,400,000", "2.8%", "$2,896,600"]:
        assert text in col


def test_bar_chart_shows_percents_and_scaled_bars(client):
    col = columns(client.get("/contracts").text)[3]
    assert col.index("Synthetic Radiology") < col.index("Synthetic Pharmacy")
    assert "82.9%" in col and "14.3%" in col and "2.8%" in col
    # Largest bar fills the track; others are scaled to it (415,000 / 2,400,000).
    assert "width: 100.00%" in col
    assert "width: 17.29%" in col


def test_pie_legend_shows_share_only(client):
    col = columns(client.get("/contracts").text)[0]
    assert '<th scope="col" class="text-end">Share</th>' in col
    assert "Value</th>" not in col


# --- Summary boxes -----------------------------------------------------------


def stat(html: str, label: str) -> str:
    match = re.search(
        rf'<h2 class="stat-label">{label}</h2>\s*<p class="stat-value[^"]*">([^<]*)</p>',
        html,
    )
    assert match, label
    return match.group(1)


def test_summary_boxes_show_counts_and_spending(client):
    # Today is pinned to Dec 5, 2026: Pinegrove ended Nov 30 (expired),
    # Thistledown ends Dec 31 (active and due soon), Kestrel ends 2031 (active).
    html = client.get("/contracts").text
    assert stat(html, "Active") == "2"
    assert stat(html, "Expired") == "1"
    assert stat(html, "Due soon") == "1"
    assert stat(html, "Total spending") == "$2,896,600"


def test_summary_numbers_have_their_own_colors(client):
    html = client.get("/contracts").text
    assert '<p class="stat-value stat-value-active">2</p>' in html
    assert '<p class="stat-value stat-value-expired">1</p>' in html
    assert '<p class="stat-value stat-value-due-soon">1</p>' in html
    # Total spending, the labels and the boxes keep their usual style.
    assert '<p class="stat-value">$2,896,600</p>' in html
    assert html.count('<div class="site-panel stat-tile p-3">') == 4
    assert html.count('<h2 class="stat-label">') == 4


def test_summary_boxes_order_and_position(client):
    html = client.get("/contracts").text
    labels = re.findall(r'<h2 class="stat-label">([^<]*)</h2>', html)
    assert labels == ["Active", "Expired", "Due soon", "Total spending"]
    heading = html.index("Gifford Health Care Contracts</h1>")
    assert heading < html.index("Contract summary") < html.index("contracts-table")


def test_summary_boxes_ignore_sorting(client):
    def section(url):
        html = client.get(url).text
        return html[html.index("Contract summary") : html.index("</section>")]

    assert section("/contracts") == section("/contracts?sort_by=department-desc")


# --- Spending by department pie ---------------------------------------------


def test_pie_has_one_slice_per_department_with_percents(client):
    html = client.get("/contracts").text
    start = html.index('<svg class="spending-pie')
    svg = html[start : html.index("</svg>", start)]
    assert svg.count("<path ") == 3
    # 415,000 + 81,600 + 2,400,000 = 2,896,600
    assert "Synthetic Radiology: 82.9% ($2,400,000.00)" in svg
    assert "Synthetic Pharmacy: 14.3% ($415,000.00)" in svg
    assert "Synthetic Cardiology: 2.8% ($81,600.00)" in svg
    # Labels only on slices big enough to hold them.
    assert ">83%</text>" in svg
    assert ">14%</text>" in svg
    assert ">3%</text>" not in svg


def test_pie_legend_lists_every_department_and_total(client):
    html = client.get("/contracts").text
    legend = html[html.index("spending-legend") :]
    for text in [
        "Synthetic Radiology",
        "82.9%",
        "$2,400,000",
        "Synthetic Cardiology",
        "2.8%",
        "$81,600",
        "$2,896,600",
    ]:
        assert text in legend


def test_pie_does_not_change_when_table_is_resorted(client):
    def svg(url):
        html = client.get(url).text
        start = html.index('<svg class="spending-pie')
        return html[start : html.index("</svg>", start)]

    assert svg("/contracts") == svg("/contracts?sort_by=counterparty-asc")


def test_empty_table_shows_loader_hint(monkeypatch):
    monkeypatch.setattr(main, "list_contracts", lambda: [])
    html = TestClient(main.app).get("/contracts").text
    assert "python -m scripts.load_sample_contracts" in html


def test_database_error_returns_503(monkeypatch):
    def fail():
        raise pyodbc.Error("simulated")

    monkeypatch.setattr(main, "list_contracts", fail)
    response = TestClient(main.app).get("/contracts")
    assert response.status_code == 503
    assert "Cannot load contracts" in response.text


def test_nav_marks_contracts_as_current_page(client):
    html = client.get("/contracts").text
    assert '<a href="/contracts" aria-current="page">' in html


# --- list_contracts --------------------------------------------------------


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows
        self.sql = None

    def execute(self, sql, *params):
        self.sql, self.params = sql, params
        return self

    def fetchall(self):
        return self.rows


class FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_list_contracts_returns_the_page_fields(monkeypatch):
    row = SimpleNamespace(**ROWS[0])
    cursor = FakeCursor([row])
    monkeypatch.setattr(queries, "get_connection", lambda: FakeConnection(cursor))

    result = queries.list_contracts()

    assert result == [ROWS[0]]
    assert cursor.params == ()
    assert "JOIN departments" in cursor.sql
