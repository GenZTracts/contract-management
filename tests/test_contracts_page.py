from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app import contracts_view, main


@pytest.fixture(autouse=True)
def _as_logged_in_user(logged_in_client):
    """These tests are about the page, not login (see tests/test_login.py)."""


TODAY = date(2026, 12, 5)


def make(
    name, end, status, value=1000, ctype="consulting", dept="Synthetic Cardiology"
):
    return {
        "contract_id": 0,
        "counterparty": name,
        "contract_type": ctype,
        "department": dept,
        "end_date": end,
        "value": Decimal(value),
        "status": status,
    }


# Same status rules as db/queries.py, so the fake data matches real output.
SAMPLE = [
    make("Bravo", date(2027, 6, 1), "Ongoing", 500, "supplies", "Synthetic Radiology"),
    make("Alpha", date(2026, 11, 30), "Expired", 900, "equipment lease"),
    make("Delta", date(2026, 12, 31), "Due for renewal", 100, "maintenance"),
    make(
        "Charlie",
        date(2026, 2, 28),
        "Expired",
        300,
        "consulting",
        "Synthetic Emergency",
    ),
    make(
        "echo",
        date(2028, 1, 1),
        "Ongoing",
        70,
        "staffing agency",
        "Synthetic Laboratory",
    ),
]


def names(view):
    return [r["counterparty"] for r in view["rows"]]


def test_default_order_expired_newest_first_then_due_then_ongoing():
    view = contracts_view.build_view(SAMPLE, TODAY)
    assert names(view) == ["Alpha", "Charlie", "Delta", "Bravo", "echo"]


def test_text_sort_ignores_case_and_desc_reverses():
    asc = contracts_view.build_view(SAMPLE, TODAY, "vendor", "asc")
    desc = contracts_view.build_view(SAMPLE, TODAY, "vendor", "desc")
    assert names(asc) == ["Alpha", "Bravo", "Charlie", "Delta", "echo"]
    assert names(desc) == list(reversed(names(asc)))


def test_value_sorts_as_a_number_not_text():
    view = contracts_view.build_view(SAMPLE, TODAY, "value", "asc")
    assert [r["value"] for r in view["rows"]] == [70, 100, 300, 500, 900]


def test_end_date_and_status_sorts():
    by_date = contracts_view.build_view(SAMPLE, TODAY, "end_date", "asc")
    assert names(by_date)[0] == "Charlie"
    by_status = contracts_view.build_view(SAMPLE, TODAY, "status", "desc")
    assert {r["status"] for r in by_status["rows"][:2]} == {"Ongoing"}


def test_ties_keep_default_order():
    view = contracts_view.build_view(SAMPLE, TODAY, "status", "asc")
    assert names(view)[:2] == ["Alpha", "Charlie"]  # both Expired, default order


def test_invalid_options_fall_back_to_default():
    default = names(contracts_view.build_view(SAMPLE, TODAY))
    for sort, direction, flt in [
        ("'; DROP TABLE contracts;--", "desc", None),
        ("vendor", "sideways", None),
        ("vendor", None, "nonsense"),
    ]:
        view = contracts_view.build_view(SAMPLE, TODAY, sort, direction, flt)
        assert names(view) == default
        assert not view["filtered"]


def test_header_click_cycle_is_desc_then_asc_then_default():
    first = contracts_view.build_view(SAMPLE, TODAY)
    h = {x["key"]: x for x in first["headers"]}
    assert h["vendor"]["url"] == "/contracts?sort=vendor&dir=desc"
    assert h["vendor"]["arrow"] == "⇅"

    second = contracts_view.build_view(SAMPLE, TODAY, "vendor", "desc")
    h = {x["key"]: x for x in second["headers"]}
    assert h["vendor"]["url"] == "/contracts?sort=vendor&dir=asc"
    assert h["vendor"]["arrow"] == "▼"
    assert (
        h["value"]["url"] == "/contracts?sort=value&dir=desc"
    )  # other column restarts

    third = contracts_view.build_view(SAMPLE, TODAY, "vendor", "asc")
    h = {x["key"]: x for x in third["headers"]}
    assert h["vendor"]["url"] == "/contracts"
    assert h["vendor"]["arrow"] == "▲"


def test_filter_shows_only_that_status_and_counts_stay_fixed():
    view = contracts_view.build_view(SAMPLE, TODAY, status_filter="expired")
    assert names(view) == ["Alpha", "Charlie"]
    assert view["shown"] == 2 and view["total"] == 5
    assert [t["count"] for t in view["tiles"]] == [2, 1, 2]


def test_tile_links_toggle_filter_and_keep_sort():
    view = contracts_view.build_view(SAMPLE, TODAY, "value", "asc", "due")
    tiles = {t["label"]: t for t in view["tiles"]}
    assert tiles["Due for renewal"]["active"]
    assert tiles["Due for renewal"]["url"] == "/contracts?sort=value&dir=asc"  # clears
    assert tiles["Expired"]["url"] == "/contracts?sort=value&dir=asc&filter=expired"


def test_sort_links_keep_the_filter():
    view = contracts_view.build_view(SAMPLE, TODAY, status_filter="ongoing")
    h = {x["key"]: x for x in view["headers"]}
    assert h["vendor"]["url"] == "/contracts?sort=vendor&dir=desc&filter=ongoing"


def test_pill_text_counts_days():
    view = contracts_view.build_view(SAMPLE, TODAY)
    pills = {r["counterparty"]: r["pill"] for r in view["rows"]}
    assert pills["Alpha"] == "Expired 5 days ago"
    assert pills["Delta"] == "Due in 26 days"
    assert pills["Bravo"] == "Ongoing"


def _client(monkeypatch, rows=SAMPLE):
    monkeypatch.setattr(main, "get_contracts_overview", lambda today: rows)
    return TestClient(main.app)


def test_page_renders_rows_colors_arrows_and_no_script(monkeypatch):
    html = _client(monkeypatch).get("/contracts?sort=value&dir=desc").text
    assert "Alpha" in html and "$900" in html
    assert (
        "table-danger" in html and "table-warning" in html and "table-success" in html
    )
    assert "▼" in html
    assert "<script" not in html.lower()


def test_page_filter_hides_other_contracts(monkeypatch):
    html = _client(monkeypatch).get("/contracts?filter=due").text
    assert "Delta" in html and "Alpha" not in html
    assert "Showing 1 of 5 contracts" in html


def test_page_shows_error_banner_when_database_is_down(monkeypatch):
    def boom(today):
        raise RuntimeError("no db")

    monkeypatch.setattr(main, "get_contracts_overview", boom)
    response = TestClient(main.app).get("/contracts")
    assert response.status_code == 503
    assert "Cannot reach the database" in response.text
