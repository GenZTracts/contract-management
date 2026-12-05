import re

import pytest
from fastapi.testclient import TestClient

from app import main
from app.paging import (
    DEFAULT_PER_PAGE,
    PER_PAGE_OPTIONS,
    clean_page,
    clean_per_page,
    page_window,
    paginate,
)
from db.queries import contract_status_counts, list_contracts_for_table

# --- the helpers --------------------------------------------------------------


def test_clean_per_page_accepts_only_the_allowed_sizes():
    for n in PER_PAGE_OPTIONS:
        assert clean_per_page(n) == n and clean_per_page(str(n)) == n
    for junk in (None, "", "abc", "7", "-5", "0", "1000", "10.5", "10; DROP", " 25 "):
        assert clean_per_page(junk) == (25 if junk == " 25 " else DEFAULT_PER_PAGE)


def test_clean_page_never_goes_below_one():
    assert [clean_page(v) for v in ("3", 7, " 2 ")] == [3, 7, 2]
    for junk in (None, "", "abc", "0", "-4", "1.5"):
        assert clean_page(junk) == 1


def test_paginate_cuts_the_list_and_reports_where_you_are():
    items = list(range(23))
    p1 = paginate(items, 1, 10)
    assert p1["items"] == list(range(10)) and p1["pages"] == 3 and p1["total"] == 23
    assert (
        (p1["first"], p1["last"]) == (1, 10) and p1["has_next"] and not p1["has_prev"]
    )
    p3 = paginate(items, 3, 10)
    assert p3["items"] == [20, 21, 22] and (p3["first"], p3["last"]) == (21, 23)
    assert p3["has_prev"] and not p3["has_next"]


def test_paginate_clamps_and_handles_empty():
    items = list(range(23))
    assert paginate(items, 99, 10)["page"] == 3  # past the end -> last page
    assert paginate(items, 0, 10)["page"] == 1
    empty = paginate([], 5, 10)
    assert empty["items"] == [] and empty["pages"] == 1 and empty["page"] == 1
    assert (empty["first"], empty["last"], empty["total"]) == (0, 0, 0)
    assert paginate(list(range(10)), 1, 10)["pages"] == 1  # exactly one full page
    assert paginate(list(range(11)), 1, 10)["pages"] == 2


def test_pages_cover_every_item_exactly_once():
    items = list(range(53))
    seen = []
    for page in range(1, paginate(items, 1, 5)["pages"] + 1):
        seen += paginate(items, page, 5)["items"]
    assert seen == items


def test_page_window_shows_neighbours_and_gaps():
    assert page_window(1, 1) == [1]
    assert page_window(1, 3) == [1, 2, 3]
    assert page_window(1, 20) == [1, 2, None, 20]
    assert page_window(10, 20) == [1, None, 9, 10, 11, None, 20]
    assert page_window(20, 20) == [1, None, 19, 20]
    assert page_window(3, 5) == [1, 2, 3, 4, 5]


# --- the page -----------------------------------------------------------------


@pytest.fixture
def client(fake_db):
    uid = fake_db.add_user("a@example.test", "Synthetic Admin", role="Admin")
    c = TestClient(main.app, follow_redirects=False)
    c.cookies.set("session", fake_db.start_session(uid))
    return c


def vendors(html):
    return re.findall(r'class="vendor-link" href="[^"]*">([^<]+)<', html)


def info(html):
    return re.search(r"Showing (\d+)&ndash;(\d+) of (\d+)", html).groups()


def test_default_is_ten_per_page_with_a_pager(client):
    html = client.get("/contracts").text
    assert len(vendors(html)) == 10
    assert info(html) == ("1", "10", "20")
    assert 'class="pager-nav"' in html and 'rel="next"' in html
    assert 'class="page-btn page-off" aria-disabled="true">&larr; Previous' in html


def test_page_two_has_the_other_ten_with_no_overlap(client):
    one = vendors(client.get("/contracts").text)
    two_html = client.get("/contracts?page=2").text
    two = vendors(two_html)
    assert len(two) == 10 and not set(one) & set(two)
    assert len(set(one) | set(two)) == 20
    assert info(two_html) == ("11", "20", "20")
    assert 'rel="prev"' in two_html and "Next &rarr;</span>" in two_html


def test_sorting_is_across_all_pages_not_within_one_page(client):
    everything = [
        c["vendor"] for c in list_contracts_for_table(sort="vendor", order="desc")
    ]
    page1 = vendors(client.get("/contracts?sort=vendor&order=desc").text)
    page2 = vendors(client.get("/contracts?sort=vendor&order=desc&page=2").text)
    assert page1 + page2 == everything


@pytest.mark.parametrize("n,pages", [(5, 4), (10, 2), (25, 1), (50, 1), (100, 1)])
def test_every_page_size_gives_the_right_number_of_pages(client, n, pages):
    html = client.get(f"/contracts?per_page={n}").text
    assert len(vendors(html)) == min(n, 20)
    assert ('class="pager-nav"' in html) is (pages > 1)
    total = 0
    for page in range(1, pages + 1):
        total += len(vendors(client.get(f"/contracts?per_page={n}&page={page}").text))
    assert total == 20


def test_bad_values_fall_back_safely(client):
    for q in ("per_page=7", "per_page=abc", "per_page=-1", "per_page=999999"):
        assert len(vendors(client.get(f"/contracts?{q}").text)) == 10
    for q in ("page=0", "page=-3", "page=abc", "page=1.5"):
        assert info(client.get(f"/contracts?{q}").text)[0] == "1"
    last = client.get("/contracts?page=999")
    assert last.status_code == 200 and info(last.text) == ("11", "20", "20")
    hostile = client.get("/contracts?page=%3Cscript%3E&per_page=%3Cb%3E")
    assert hostile.status_code == 200 and "<script>" not in hostile.text


def test_status_category_is_paged_and_counts_stay_right(client):
    active = contract_status_counts()["active"]  # 13 with the sample data
    seen = 0
    pages = -(-active // 5)
    for page in range(1, pages + 1):
        html = client.get(f"/contracts?status=active&per_page=5&page={page}").text
        assert info(html)[2] == str(active)
        seen += len(vendors(html))
    assert seen == active
    assert (
        "chip-n" in html
        and f'>All <span class="chip-n">{sum(contract_status_counts().values())}<'
        in html
    )


def test_links_keep_sort_status_and_size_and_new_choices_go_back_to_page_one(client):
    html = client.get(
        "/contracts?sort=value&order=desc&status=active&per_page=5&page=2"
    ).text
    base = "/contracts?sort=value&amp;order=desc&amp;status=active&amp;per_page=5"
    assert f'href="{base}"' in html  # previous page is page 1: no page=1 in the link
    assert f'href="{base}&amp;page=3"' in html
    assert 'aria-current="page">2<' in html
    # changing the page size, category or sort restarts at page 1
    assert (
        'href="/contracts?sort=value&amp;order=desc&amp;status=active&amp;per_page=25"'
        in html
    )
    assert (
        'href="/contracts?sort=value&amp;order=desc&amp;per_page=5"' in html
    )  # "All" chip
    assert re.search(
        r'href="/contracts\?sort=department&amp;order=asc&amp;status=active&amp;per_page=5"',
        html,
    )
    assert "&amp;page=2" not in re.search(r"<thead>.*?</thead>", html, re.S).group(0)


def test_default_size_is_left_out_of_links_and_options_are_shown(client):
    html = client.get("/contracts").text
    assert not re.search(
        r"per_page=10(?!\d)", html
    )  # default size is not repeated in links
    nav = re.search(r'<nav class="per-page".*?</nav>', html, re.S).group(0)
    assert re.findall(r">(\d+)</a>", nav) == [str(n) for n in PER_PAGE_OPTIONS]
    assert nav.count("chip-on") == 1 and re.search(
        r'chip-on"[^>]*aria-current="true"[^>]*>10</a>', nav
    )
    assert "per_page=5" in nav and "per_page=100" in nav


def test_single_page_has_info_but_no_page_buttons(client):
    html = client.get("/contracts?per_page=100").text
    assert info(html) == ("1", "20", "20")
    assert 'class="pager-nav"' not in html


def test_empty_category_has_no_pager_numbers(client, monkeypatch):
    monkeypatch.setattr(main, "list_contracts_for_table", lambda **kw: [])
    html = client.get("/contracts?status=expired").text
    assert "No expired contracts." in html
    assert 'class="pager"' not in html


def test_paging_respects_department_limits(fake_db):
    uid = fake_db.add_user(
        "e@example.test", role="Employee", department="Synthetic Cardiology"
    )
    c = TestClient(main.app, follow_redirects=False)
    c.cookies.set("session", fake_db.start_session(uid))
    mine = len(list_contracts_for_table(departments=["Synthetic Cardiology"]))
    html = c.get("/contracts?per_page=5").text
    assert info(html)[2] == str(mine) and mine < 20
    for page in (1, 2, 3):
        text = c.get(f"/contracts?per_page=5&page={page}").text
        for other in ("Radiology", "Pharmacy", "Laboratory", "Emergency"):
            assert f"Synthetic {other}" not in text


def test_pages_are_plain_html(client):
    for q in ("", "?page=2", "?per_page=5&page=3"):
        assert "<script" not in client.get("/contracts" + q).text.lower()
