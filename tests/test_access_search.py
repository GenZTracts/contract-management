"""Search and paging on the Users, Groups and Activity pages."""

import re

import pytest

from app import access
from db import access_queries as xq
from tests.access_helpers import login_as
from tests.conftest import PASSWORD_HASH

NOT_ADMIN = ["Supervisor", "Manager", "VP", "Contract Admin", "Legal", "Finance"]


@pytest.fixture
def admin(fake_db):
    client, uid = login_as(fake_db, "User Admin", email="boss@example.test")
    return client


def add(fake_db, email, role="Legal", name=None, active=True):
    uid = fake_db.add_user(
        email, name or email.split("@")[0], role=role, password_hash=PASSWORD_HASH
    )
    fake_db.users[uid]["is_active"] = active
    return uid


def emails(page_html):
    return re.findall(r"<td>([\w.+-]+@example\.test)", page_html)


def many(fake_db, n, prefix="p"):
    for i in range(n):
        add(fake_db, f"{prefix}{i:02d}@example.test")


# --- the search text and the page maths ---------------------------------------------------


def test_the_search_text_is_escaped_so_it_is_matched_literally():
    assert xq.like_pattern("abc") == "%abc%"
    assert xq.like_pattern("50%") == "%50\\%%"
    assert xq.like_pattern("a_b") == "%a\\_b%"
    assert xq.like_pattern("[x]") == "%\\[x]%"
    assert xq.like_pattern("a\\b") == "%a\\\\b%"


@pytest.mark.parametrize(
    "total, page, expected",
    [
        (0, 1, (1, 1, 0)),
        (25, 1, (1, 1, 0)),
        (26, 2, (2, 2, 25)),
        (26, 99, (2, 2, 25)),  # past the end: the last page
        (26, 0, (1, 2, 0)),
        (26, -5, (1, 2, 0)),
    ],
)
def test_page_bounds_keep_the_page_inside_the_results(total, page, expected):
    assert xq.page_bounds(total, page, 25) == expected


class CountRow(tuple):
    """A row of counts: read by name (users) or by position (the change log)."""

    everyone = 0
    active = 0


class Recorder:
    """Stands in for the database connection and remembers every query it was sent."""

    def __init__(self):
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return self

    def execute(self, sql, *params):
        self.calls.append((sql, params))
        return self

    def fetchone(self):
        return CountRow((0, 0))

    def fetchall(self):
        return []

    def __iter__(self):
        return iter(())

    description = [("audit_id",)]


@pytest.mark.parametrize("hostile", ["x'; DROP TABLE users;--", "100%", "a_b", "[a-z]"])
def test_search_text_only_ever_travels_as_a_parameter(monkeypatch, hostile):
    rec = Recorder()
    monkeypatch.setattr(xq, "get_connection", lambda: rec)
    xq.search_users(hostile, "all", "Legal", 1)
    xq.search_groups(hostile)
    xq.search_audit(hostile, 1)
    assert rec.calls
    for sql, params in rec.calls:
        assert hostile not in sql and "DROP" not in sql
        assert "?" in sql or not params
    searched = [p for _, params in rec.calls for p in params]
    assert xq.like_pattern(hostile) in searched


# --- Users --------------------------------------------------------------------------------


def test_the_users_search_matches_email_or_name_ignoring_case(fake_db, admin):
    add(fake_db, "ann.lee@example.test", name="Ann Lee")
    add(fake_db, "bob@example.test", name="Robert Stone")
    assert emails(admin.get("/access/users?q=ANN").text) == ["ann.lee@example.test"]
    assert emails(admin.get("/access/users?q=stone").text) == ["bob@example.test"]
    assert emails(admin.get("/access/users?q=example.test").text) != []
    assert "No users match" in admin.get("/access/users?q=nobody").text


def test_the_role_filter_and_the_search_work_together(fake_db, admin):
    add(fake_db, "aa1@example.test", role="Legal")
    add(fake_db, "aa2@example.test", role="Finance")
    add(fake_db, "bb1@example.test", role="Legal")
    page = admin.get("/access/users?q=aa&role=Legal").text
    assert emails(page) == ["aa1@example.test"]
    assert emails(admin.get("/access/users?role=Finance").text) == ["aa2@example.test"]
    assert emails(admin.get("/access/users?role=Nonsense").text) != []  # ignored


def test_the_counts_on_the_pills_follow_the_search(fake_db, admin):
    add(fake_db, "xx1@example.test")
    add(fake_db, "xx2@example.test", active=False)
    add(fake_db, "yy1@example.test")
    page = admin.get("/access/users?q=xx").text
    assert re.search(r"Everyone<span class=\"filter-pill-n\">2<", page)
    assert re.search(r"Active<span class=\"filter-pill-n\">1<", page)
    assert re.search(r"Not active<span class=\"filter-pill-n\">1<", page)


def test_a_status_pill_keeps_the_search_and_the_search_keeps_the_status(fake_db, admin):
    add(fake_db, "x1@example.test", active=False)
    add(fake_db, "x2@example.test")
    page = admin.get("/access/users?q=x&show=inactive").text
    assert emails(page) == ["x1@example.test"]
    assert 'href="/access/users?q=x&amp;show=active"' in page
    assert '<input type="hidden" name="show" value="inactive">' in page


def test_the_search_box_shows_what_was_typed_and_escapes_it(fake_db, admin):
    page = admin.get('/access/users?q="><script>alert(1)</script>').text
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


def test_clear_only_shows_when_something_is_filtered(fake_db, admin):
    assert 'class="filter-clear"' not in admin.get("/access/users").text
    assert 'class="filter-clear"' in admin.get("/access/users?q=zzz").text


def test_a_long_search_is_cut_not_rejected(fake_db, admin):
    assert admin.get("/access/users?q=" + "a" * 5000).status_code == 200


def test_users_are_shown_10_to_a_page_by_default(fake_db, admin):
    many(fake_db, 24)  # 24 plus the admin
    pages = [emails(admin.get(f"/access/users?page={n}").text) for n in (1, 2, 3)]
    assert [len(p) for p in pages] == [10, 10, 5]
    assert len(set(pages[0]) | set(pages[1]) | set(pages[2])) == 25
    first = admin.get("/access/users").text
    assert "Page 1 of 3" in first and "in all" not in first
    assert 'aria-current="page">2</a>' in admin.get("/access/users?page=2").text


@pytest.mark.parametrize("size, rows", [(10, 10), (25, 25), (50, 40)])
def test_rows_per_page_can_be_10_25_or_50(fake_db, admin, size, rows):
    many(fake_db, 39)  # 40 people
    page = admin.get(f"/access/users?per_page={size}").text
    assert len(emails(page)) == rows
    assert '<a class="page-btn page-on" href="/access/users' in page
    assert page.count("Rows per page") == 1


@pytest.mark.parametrize("asked", ["7", "abc", "-1", "0", "1000", "25.5", ""])
def test_any_other_page_size_falls_back_to_10(fake_db, admin, asked):
    many(fake_db, 24)
    assert len(emails(admin.get(f"/access/users?per_page={asked}").text)) == 10


def test_the_size_choices_keep_the_search_and_start_from_page_one(fake_db, admin):
    many(fake_db, 40)
    page = admin.get("/access/users?q=p&role=Legal&page=2").text
    assert 'href="/access/users?q=p&amp;role=Legal&amp;per_page=25"' in page
    assert 'href="/access/users?q=p&amp;role=Legal&amp;per_page=50"' in page
    # 10 is the default, so it is not written into the link
    assert 'class="page-btn page-on" href="/access/users?q=p&amp;role=Legal"' in page


def test_the_chosen_size_stays_through_paging_searching_and_the_pills(fake_db, admin):
    many(fake_db, 60)
    page = admin.get("/access/users?per_page=25").text
    assert 'href="/access/users?per_page=25&amp;page=2"' in page
    assert 'href="/access/users?per_page=25&amp;show=active"' in page
    assert '<input type="hidden" name="per_page" value="25">' in page
    assert '<input type="hidden" name="per_page"' not in admin.get("/access/users").text


def test_a_list_that_fits_one_page_still_offers_the_sizes(fake_db, admin):
    many(fake_db, 14)  # 15 people
    page = admin.get("/access/users?per_page=25").text
    assert "Page 1 of 1" in page and "Rows per page" in page
    assert 'class="pager-nav"' not in page  # one page, so no Previous / Next


def test_the_pager_keeps_the_search_and_filters(fake_db, admin):
    many(fake_db, 30)
    page = admin.get("/access/users?q=p&role=Legal&show=active").text
    assert 'href="/access/users?q=p&amp;role=Legal&amp;show=active&amp;page=2"' in page
    assert "Previous</span>" in page  # no previous on the first page


@pytest.mark.parametrize("asked", ["999", "abc", "0", "-3", "2.5", "99999999999999999999"])
def test_a_strange_page_number_never_breaks_the_page(fake_db, admin, asked):
    many(fake_db, 29)
    r = admin.get(f"/access/users?page={asked}")
    assert r.status_code == 200 and emails(r.text)


def test_page_past_the_end_shows_the_last_page(fake_db, admin):
    many(fake_db, 24)
    assert len(emails(admin.get("/access/users?page=999").text)) == 5


def test_ten_or_fewer_results_show_no_pager_at_all(fake_db, admin):
    many(fake_db, 9)  # ten people
    assert 'class="pager"' not in admin.get("/access/users").text
    many(fake_db, 1)  # eleven
    assert 'class="pager"' in admin.get("/access/users").text


def test_a_long_list_of_pages_is_shortened_with_gaps(fake_db, admin):
    many(fake_db, 250)  # 251 people, 11 pages of 25
    page = admin.get("/access/users?page=6&per_page=25").text
    page = page.split('class="pager-nav"')[1]  # only the page numbers, not the size choices
    numbers = re.findall(r'class="page-btn(?: page-on)?" href="[^"]*"(?: aria-current="page")?>(\d+)<', page)
    assert numbers == ["1", "5", "6", "7", "11"]
    assert page.count("page-gap") == 2


# --- Groups -------------------------------------------------------------------------------


def test_the_groups_search_matches_name_or_description(fake_db, admin):
    fake_db.create_group("Radiology Leads", "Heads of imaging", "boss@example.test")
    fake_db.create_group("Night Cover", "After hours", "boss@example.test")
    page = admin.get("/access/groups?q=radio").text
    assert "Radiology Leads" in page and "Night Cover" not in page
    page = admin.get("/access/groups?q=hours").text
    assert "Night Cover" in page and "Radiology Leads" not in page
    assert "No groups match" in admin.get("/access/groups?q=zzz").text


def test_groups_are_not_paged(fake_db, admin):
    for i in range(30):
        fake_db.create_group(f"Group {i:02d}", "", "boss@example.test")
    page = admin.get("/access/groups").text
    assert page.count('href="/access/groups/') >= 60 and 'class="pager"' not in page


def test_new_group_has_its_own_page_and_errors_come_back_to_it(fake_db, admin):
    page = admin.get("/access/groups/new").text
    assert 'action="/access/groups"' in page and "Create group" in page
    assert "Create group" not in admin.get("/access/groups").text
    assert 'href="/access/groups/new"' in admin.get("/access/groups").text


# --- Activity -----------------------------------------------------------------------------


def log(fake_db, n):
    for i in range(n):
        fake_db._log("boss@example.test", "user.update", "user", f"person{i:02d}")


def test_activity_is_shown_10_to_a_page_newest_first(fake_db, admin):
    log(fake_db, 40)
    first = admin.get("/access/activity").text
    second = admin.get("/access/activity?page=2").text
    assert "person39" in first and "person30" in first and "person29" not in first
    assert "person29" in second and "person20" in second and "person19" not in second
    assert "Page 1 of 4" in first and "in all" not in first
    bigger = admin.get("/access/activity?per_page=50").text
    assert "person39" in bigger and "person00" in bigger and "Page 1 of 1" in bigger


def test_the_activity_size_choices_are_there(fake_db, admin):
    log(fake_db, 40)
    page = admin.get("/access/activity").text
    assert 'href="/access/activity?per_page=25"' in page and 'href="/access/activity?per_page=50"' in page


def test_activity_can_be_searched_and_the_pager_keeps_the_search(fake_db, admin):
    log(fake_db, 30)
    fake_db._log("other@example.test", "group.create", "group", "Biomed")
    page = admin.get("/access/activity?q=biomed").text
    assert "Biomed" in page and "person0" not in page and "person1" not in page
    page = admin.get("/access/activity?q=boss").text
    assert 'href="/access/activity?q=boss&amp;page=2"' in page
    assert "Nothing matches" in admin.get("/access/activity?q=zzz").text


# --- Who may use them ---------------------------------------------------------------------


@pytest.mark.parametrize("role", NOT_ADMIN)
@pytest.mark.parametrize(
    "path",
    ["/access/users?q=a&page=2", "/access/groups?q=a", "/access/activity?q=a&page=2"],
)
def test_only_a_user_admin_can_search(fake_db, role, path):
    client, _ = login_as(fake_db, role)
    assert client.get(path).status_code == 403


def test_the_pager_helper_gives_nothing_for_one_page():
    found = {"page": 1, "pages": 1, "total": 3, "per_page": 10}
    assert access._pager("/x", found) is None
