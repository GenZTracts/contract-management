import re

import pytest
from fastapi.testclient import TestClient

from app import main

C01 = "c01_equipment_lease_pinegrove"


@pytest.fixture
def client(fake_db):
    uid = fake_db.add_user("a@example.test", "Synthetic Admin", role="Admin")
    c = TestClient(main.app, follow_redirects=False)
    c.cookies.set("session", fake_db.start_session(uid))
    return c


def tabs(html):
    nav = re.search(r'<nav class="tabs".*?</nav>', html, re.S)
    assert nav, "no tab strip"
    return re.findall(r'<a href="(/[a-z]+)" class="tab( tab-active)?"', nav.group(0))


def test_dashboard_tab_has_the_visuals_and_no_table(client):
    text = client.get("/dashboard").text
    for title in (
        "Contract status summary",
        "Contract spend by department",
        "Spend by contract type",
        "Value vs. time to expiry",
        "Auto-renew notice alerts",
    ):
        assert title in text
    assert 'class="bank-table"' not in text
    assert "vendor-link" not in text


def test_contracts_tab_has_the_table_and_no_charts(client):
    text = client.get("/contracts?per_page=100").text
    assert 'class="bank-table"' in text and text.count('class="vendor-link"') == 20
    for chart in (
        "Contract status summary",
        "Contract spend by department",
        "Spend by contract type",
        "Value vs. time to expiry",
        "<svg",
    ):
        assert chart not in text


@pytest.mark.parametrize(
    "path,active",
    [
        ("/dashboard", "/dashboard"),
        ("/contracts", "/contracts"),
        (f"/contracts/{C01}", "/contracts"),
    ],
)
def test_three_tabs_in_order_and_the_right_one_is_active(client, path, active):
    found = tabs(client.get(path).text)
    assert [href for href, _ in found] == ["/about", "/dashboard", "/contracts"]
    assert [href for href, is_active in found if is_active] == [active]
    nav = re.search(r'<nav class="tabs".*?</nav>', client.get(path).text, re.S).group(0)
    assert nav.count('aria-current="page"') == 1  # the pager has its own current page


def test_tab_labels(client):
    nav = re.search(
        r'<nav class="tabs".*?</nav>', client.get("/dashboard").text, re.S
    ).group(0)
    assert re.findall(r">(Dashboard|Contracts|About)</a>", nav) == [
        "About",
        "Dashboard",
        "Contracts",
    ]


def test_dashboard_needs_login_and_signed_out_pages_have_no_tabs(fake_db):
    anon = TestClient(main.app, follow_redirects=False)
    r = anon.get("/dashboard")
    assert r.status_code == 303 and r.headers["location"] == "/login"
    for path in ("/login", "/request-access"):
        assert 'class="tabs"' not in anon.get(path).text


def test_not_found_page_has_no_tab_highlight_problem(client):
    r = client.get("/contracts/nope")
    assert r.status_code == 404 and "Contract not found" in r.text


def test_both_tabs_are_plain_html(client):
    for path in ("/dashboard", "/contracts"):
        assert "<script" not in client.get(path).text.lower()
