from datetime import date
from decimal import Decimal

import pyodbc
import pytest

from app import main
from tests.helpers import logged_in_client

FAKE_ROWS = [
    {
        "contract_id": 1,
        "counterparty": "Alpha Test Co.",
        "contract_type": "supplies",
        "department": "Synthetic Cardiology",
        "end_date": date(2026, 12, 31),
        "value": Decimal("1234567.5"),
        "state": "Active",
        "cancel_by": None,
    },
    {
        "contract_id": 2,
        "counterparty": "Beta Test Co.",
        "contract_type": "consulting",
        "department": "Synthetic Pharmacy",
        "end_date": date(2027, 6, 30),
        "value": Decimal("500"),
        "state": "Expired",
        "cancel_by": None,
    },
]


def _get(monkeypatch, fake, url="/contracts"):
    # Fake the query function so the test needs no SQL Server.
    monkeypatch.setattr(main, "list_contracts", fake)
    return logged_in_client(monkeypatch).get(url)


def test_contracts_page_shows_rows(monkeypatch):
    response = _get(monkeypatch, lambda user, category=None, **kw: FAKE_ROWS)

    assert response.status_code == 200
    for text in (
        "Alpha Test Co.",
        "supplies",
        "Synthetic Cardiology",
        "Dec 31, 2026",
        "Active",
    ):
        assert text in response.text
    assert "$1,234,567.50" in response.text
    assert "$500.00" in response.text
    assert "Jun 30, 2027" in response.text
    assert "2026-12-31" not in response.text


def test_display_date_filter():
    assert main.display_date(date(2026, 12, 31)) == "Dec 31, 2026"
    assert main.display_date(date(2027, 1, 5)) == "Jan 5, 2027"
    assert main.display_date(None) == ""


def test_contracts_page_keeps_query_order(monkeypatch):
    response = _get(monkeypatch, lambda user, category=None, **kw: FAKE_ROWS)

    assert response.text.index("Alpha Test Co.") < response.text.index("Beta Test Co.")


def test_contracts_page_empty_state(monkeypatch):
    response = _get(monkeypatch, lambda user, category=None, **kw: [])

    assert response.status_code == 200
    assert "No contracts found." in response.text


def test_contracts_page_database_error_gives_503(monkeypatch):
    def broken(user, category=None, **kw):
        raise pyodbc.Error("db down")

    response = _get(monkeypatch, broken)

    assert response.status_code == 503
    assert "database is unavailable" in response.text


def test_navbar_links_to_contracts(monkeypatch):
    response = _get(monkeypatch, lambda user, category=None, **kw: [])

    assert 'href="/contracts"' in response.text


def test_heading_shows_all_and_row_count(monkeypatch):
    response = _get(monkeypatch, lambda user, category=None, **kw: FAKE_ROWS)

    assert "All contracts (2)" in response.text


def test_category_is_passed_and_shown_in_heading(monkeypatch):
    seen = []

    def fake(user, category=None, **kw):
        seen.append(category)
        return FAKE_ROWS[:1]

    response = _get(monkeypatch, fake, "/contracts?category=coming_due")

    assert response.status_code == 200
    assert seen == ["coming_due"]
    assert "Coming due contracts (1)" in response.text


def test_invalid_category_gives_404(monkeypatch):
    def must_not_run(user, category=None, **kw):
        raise AssertionError("database should not be queried")

    response = _get(monkeypatch, must_not_run, "/contracts?category=bogus")

    assert response.status_code == 404
    assert "Not found" in response.text


def test_rows_link_to_detail_pages(monkeypatch):
    response = _get(monkeypatch, lambda user, category=None, **kw: FAKE_ROWS)

    assert 'href="/contracts/1"' in response.text
    assert 'href="/contracts/2"' in response.text


# --- Filters from the dashboard ---------------------------------------------------------------


def _filtered(monkeypatch, url, key="admin"):
    from tests.helpers import logged_in_client as login_as

    seen = {}

    def fake(user, category=None, **kw):
        seen.update(category=category, **kw)
        return FAKE_ROWS[:1]

    monkeypatch.setattr(main, "list_contracts", fake)
    monkeypatch.setattr(main, "list_departments", lambda user: [{"department_id": 2, "name": "Synthetic Radiology"}])
    return login_as(monkeypatch, key).get(url), seen


def test_filters_are_passed_to_the_query(monkeypatch):
    response, seen = _filtered(
        monkeypatch,
        "/contracts?category=in_force&department=2&type=supplies&counterparty=Alpha%20Co.&ending=30&notice=missed",
    )

    assert response.status_code == 200
    assert seen == {"category": "in_force", "department_id": 2, "contract_type": "supplies",
                    "counterparty": "Alpha Co.", "ending_within": 30, "notice": "missed"}


def test_no_filters_pass_none(monkeypatch):
    _, seen = _filtered(monkeypatch, "/contracts")

    assert seen == {"category": None, "department_id": None, "contract_type": None,
                    "counterparty": None, "ending_within": None, "notice": None}


@pytest.mark.parametrize("url", [
    "/contracts?ending=45", "/contracts?ending=abc", "/contracts?ending=", "/contracts?notice=soon",
    "/contracts?department=abc", "/contracts?department=99", "/contracts?category=bogus",
])
def test_bad_filter_values_give_404_without_querying(monkeypatch, url):
    def must_not_run(user, category=None, **kw):
        raise AssertionError("database should not be queried")

    monkeypatch.setattr(main, "list_contracts", must_not_run)
    monkeypatch.setattr(main, "list_departments", lambda user: [{"department_id": 2, "name": "Synthetic Radiology"}])

    assert logged_in_client(monkeypatch).get(url).status_code == 404


def test_chips_show_each_filter_and_remove_only_that_one(monkeypatch):
    response, _ = _filtered(monkeypatch, "/contracts?category=coming_due&department=2&ending=60")
    html = response.text

    assert "Coming due" in html and "Synthetic Radiology" in html and "Ends within 60 days" in html
    assert 'href="/contracts?department=2&amp;ending=60"' in html       # without the category chip
    assert 'href="/contracts?category=coming_due&amp;ending=60"' in html  # without the department chip
    assert 'href="/contracts?category=coming_due&amp;department=2"' in html
    assert 'class="chip-clear" href="/contracts"' in html


def test_no_chips_without_filters(monkeypatch):
    response, _ = _filtered(monkeypatch, "/contracts")

    assert "filter-chips" not in response.text


def test_cancel_by_column_only_with_the_notice_filter(monkeypatch):
    with_notice, _ = _filtered(monkeypatch, "/contracts?notice=upcoming")
    without, _ = _filtered(monkeypatch, "/contracts")

    assert "<th>Cancel by</th>" in with_notice.text
    assert "Cancel by" not in without.text
    assert "Cancel-by date within 90 days" in with_notice.text


def test_a_filter_value_with_markup_is_escaped_in_the_chip(monkeypatch):
    response, _ = _filtered(monkeypatch, "/contracts?type=%3Cscript%3Ealert(1)%3C/script%3E")

    assert "<script>alert(1)</script>" not in response.text
    assert "&lt;script&gt;" in response.text


# --- Derived state instead of the stored status -------------------------------------------------


def test_list_shows_a_state_badge_not_the_stored_approved_status(monkeypatch):
    html = _get(monkeypatch, lambda user, category=None, **kw: FAKE_ROWS).text

    assert '<span class="status-badge status-active">Active</span>' in html
    assert '<span class="status-badge status-expired">Expired</span>' in html
    assert "Approved" not in html


def test_coming_due_state_gets_its_own_badge_class(monkeypatch):
    rows = [dict(FAKE_ROWS[0], state="Coming due")]

    html = _get(monkeypatch, lambda user, category=None, **kw: rows).text

    assert '<span class="status-badge status-coming-due">Coming due</span>' in html
