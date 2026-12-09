import re
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import auth, main, security
from db import auth_queries

EMAIL = "demo.admin@example.test"
PASSWORD = "synthetic-local-password"
HASH = security.hash_password(PASSWORD)


@pytest.fixture(autouse=True)
def local(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("LOCAL_LOGIN_EMAIL", EMAIL)
    monkeypatch.setenv("LOCAL_LOGIN_PASSWORD_HASH", HASH)
    monkeypatch.setattr(auth, "client_host", lambda request: "127.0.0.1")
    auth._local_sessions.clear()
    yield
    auth._local_sessions.clear()


@pytest.fixture
def no_database(monkeypatch):
    """Any database call fails the test."""

    def boom(*a, **kw):
        raise AssertionError("the local login must not use the database")

    for name in (
        "get_user_by_email",
        "get_user_by_session",
        "create_session",
        "delete_session",
        "create_access_request",
    ):
        monkeypatch.setattr(auth_queries, name, boom)


def client():
    return TestClient(main.app, follow_redirects=False)


def log_in(c, email=EMAIL, password=PASSWORD):
    token = re.search(r'name="csrf_token" value="([^"]+)"', c.get("/login").text).group(
        1
    )
    return c.post(
        "/login", data={"email": email, "password": password, "csrf_token": token}
    )


def test_local_login_works_without_touching_the_database(no_database):
    c = client()
    r = log_in(c, email="Demo.Admin@Example.test")
    assert r.status_code == 303 and r.headers["location"] == "/about"
    assert "HttpOnly" in r.headers["set-cookie"]
    assert c.cookies.get("session").startswith("local.")
    page = c.get("/contracts")
    assert page.status_code == 200
    assert (
        "Demo Admin" in page.text
        and "Sign out" in page.text
        and "Manage users" in page.text
    )


def test_pages_require_the_login(no_database):
    r = client().get("/contracts")
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_wrong_password_is_refused_and_throttled(no_database):
    c = client()
    for _ in range(5):
        r = log_in(c, password="wrong-password-here")
        assert r.status_code == 401 and "Invalid email or password." in r.text
    assert log_in(c).status_code == 429  # even the right one, for 15 minutes
    assert auth._local_sessions == {}


def test_sign_out_ends_the_local_session(no_database):
    c = client()
    log_in(c)
    old = c.cookies.get("session")
    token = re.search(
        r'name="csrf_token" value="([^"]+)"', c.get("/contracts").text
    ).group(1)
    assert c.post("/logout", data={"csrf_token": token}).headers["location"] == "/login"
    c.cookies.set("session", old)  # a copy of the old cookie is useless
    assert c.get("/contracts").status_code == 303


def test_old_cookie_after_a_restart_just_asks_to_log_in_again(no_database):
    c = client()
    log_in(c)
    auth._local_sessions.clear()  # what a restart does
    r = c.get("/contracts")
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_expired_local_session_is_refused(no_database):
    c = client()
    log_in(c)
    for key in auth._local_sessions:
        auth._local_sessions[key] = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert c.get("/contracts").status_code == 303


def test_only_this_computer_can_use_it(monkeypatch, fake_db, no_database):
    c = client()
    log_in(c)
    monkeypatch.setattr(auth, "client_host", lambda request: "192.168.1.50")
    assert c.get("/contracts").status_code == 303  # the cookie does not work elsewhere


def test_another_computer_cannot_log_in_with_it(monkeypatch, fake_db):
    monkeypatch.setattr(auth, "client_host", lambda request: "192.168.1.50")
    r = log_in(client())
    assert r.status_code == 401 and auth._local_sessions == {}


@pytest.mark.parametrize(
    "name,value",
    [
        ("APP_ENV", "production"),
        ("LOCAL_LOGIN_PASSWORD_HASH", ""),
        ("LOCAL_LOGIN_EMAIL", ""),
    ],
)
def test_switched_off_unless_fully_configured_in_development(
    monkeypatch, fake_db, name, value
):
    monkeypatch.setenv(name, value)
    assert auth.local_login_email() == ""
    assert log_in(client()).status_code == 401


def test_a_forged_local_cookie_is_refused(no_database):
    c = client()
    c.cookies.set("session", "local.made-up-token")
    assert c.get("/contracts").status_code == 303


# --- logo and login page ------------------------------------------------------


def test_gifford_logos_are_served_and_used(no_database):
    c = client()
    color = c.get("/static/img/gifford-logo.png")
    assert color.status_code == 200 and color.content.startswith(b"\x89PNG")
    white = c.get("/static/img/gifford-logo-white.svg")
    assert white.status_code == 200 and "<svg" in white.text
    assert "<script" not in white.text.lower()
    page = c.get("/login").text
    assert "img/gifford-logo-white.png" in page and "img/gifford-logo-white.svg" in page
    assert '<span class="wordmark">Contracts</span>' in page


def test_every_page_says_it_is_not_the_official_site(no_database):
    c = client()
    for path in ("/login", "/about"):
        page = c.get(path).text
        assert page.count("Not an official Gifford Health Care website.") == 1
        assert "sample data" in page and "<script" not in page.lower()
    log_in(c)
    for path in ("/dashboard", "/contracts"):
        assert "Not an official Gifford Health Care website." in c.get(path).text


def test_logos_are_hosted_by_the_app_itself(no_database):
    page = client().get("/login").text
    assert "giffordhealthcare.org" not in page  # no files loaded from their site
