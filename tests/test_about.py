import re

import pytest
from fastapi.testclient import TestClient

from app import main
from db.queries import ALL_DEPARTMENT_ROLES, EXPIRING_WINDOW_DAYS


@pytest.fixture
def signed_out():
    return TestClient(main.app, follow_redirects=False)


@pytest.fixture
def signed_in(fake_db):
    uid = fake_db.add_user("a@example.test", "Synthetic Admin", role="Admin")
    c = TestClient(main.app, follow_redirects=False)
    c.cookies.set("session", fake_db.start_session(uid))
    return c


def test_about_is_open_to_people_who_are_not_logged_in(signed_out):
    r = signed_out.get("/about")
    assert r.status_code == 200  # no redirect to /login
    assert "About Gifford Contracts" in r.text
    assert "<title>About - Gifford Contracts</title>" in r.text


def test_about_explains_the_app(signed_out):
    text = signed_out.get("/about").text
    for section in (
        "What it does",
        "The pages",
        "What the statuses mean",
        "Who can see what",
        "Getting access",
        "About the data",
    ):
        assert f'aria-label="{section}"' in text
    for word in (
        "Dashboard",
        "Contracts",
        "Active",
        "Expiring",
        "Expired",
        "Employee",
        "Department Head",
        "approves your account",
    ):
        assert word in text


def test_status_days_and_roles_come_from_the_real_rules(signed_out):
    text = signed_out.get("/about").text
    assert f"more than {EXPIRING_WINDOW_DAYS} days from today" in text
    assert f"next {EXPIRING_WINDOW_DAYS} days" in text
    for role in ALL_DEPARTMENT_ROLES:
        assert role in text


def test_about_says_the_data_is_sample_data(signed_out):
    text = signed_out.get("/about").text
    assert "sample contracts made up for testing" in text
    assert "not real hospital contracts" in text


def test_about_shows_no_contract_data_to_visitors(signed_out):
    text = signed_out.get("/about").text
    for secret in ("Pinegrove", "Kestrel", "$2,400,000", "Synthetic Radiology"):
        assert secret not in text


def test_about_links_to_the_other_pages(signed_out):
    text = signed_out.get("/about").text
    for href in ("/dashboard", "/contracts", "/request-access", "/login"):
        assert f'href="{href}"' in text


def test_signed_out_header_has_an_about_link_but_no_tabs(signed_out):
    text = signed_out.get("/login").text
    assert 'href="/about">About</a>' in text
    assert 'class="tabs"' not in text


def test_signed_in_users_get_about_as_the_first_tab(signed_in):
    text = signed_in.get("/about").text
    nav = re.search(r'<nav class="tabs".*?</nav>', text, re.S).group(0)
    assert re.findall(r'href="(/[a-z]+)" class="tab( tab-active)?"', nav) == [
        ("/about", " tab-active"),
        ("/dashboard", ""),
        ("/contracts", ""),
    ]
    assert nav.count('aria-current="page"') == 1
    assert (
        'href="/about">About</a>' not in text.split("</nav>")[0]
    )  # not repeated in the header


def test_about_is_plain_html(signed_out):
    assert "<script" not in signed_out.get("/about").text.lower()


# --- About is the landing page ------------------------------------------------


def test_the_address_sends_everyone_to_about(signed_out):
    r = signed_out.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/about"
    assert signed_out.get("/about").status_code == 200


def test_signed_in_users_are_sent_to_about_from_login_and_signup(signed_in):
    for path in ("/login", "/request-access"):
        r = signed_in.get(path)
        assert r.status_code == 303 and r.headers["location"] == "/about"


def test_the_database_check_moved_to_health(signed_out, monkeypatch):
    monkeypatch.setattr(
        main,
        "get_first_department",
        lambda: {"department_id": 1, "name": "Synthetic Cardiology"},
    )
    r = signed_out.get("/health")
    assert r.status_code == 200 and "Synthetic Cardiology" in r.text
    from pyodbc import Error

    def boom():
        raise Error("down")

    monkeypatch.setattr(main, "get_first_department", boom)
    assert signed_out.get("/health").status_code == 503
