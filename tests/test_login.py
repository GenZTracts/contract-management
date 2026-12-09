"""Login, logout, lockout, idle timeout and page protection.

The database is replaced by FakeUsers, which follows the same rules as the SQL
in db/queries.py, so these tests need no SQL Server. Synthetic data only.
"""

import re

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import auth, main
from db import queries

PASSWORD = "Synthetic-Passw0rd-For-Tests"


class FakeUsers:
    """In-memory stand-in for the users table and its login queries."""

    def __init__(self):
        self.clock = 1_000_000.0  # seconds; shared with auth.now in the tests
        self.rows = {}
        self.next_id = 1

    def add(self, email, role="Employee", password=PASSWORD, active=True):
        user_id = self.next_id
        self.next_id += 1
        self.rows[user_id] = {
            "user_id": user_id,
            "email": email,
            "display_name": f"Synthetic {role}",
            "role": role,
            "department_id": 1,
            "department_name": "Synthetic Cardiology",
            "password_hash": auth.hash_password(password) if password else None,
            "is_active": active,
        }
        return user_id

    def get_user_for_login(self, email):
        # Like the SQL: WHERE LOWER(email) = ?
        row = next((r for r in self.rows.values() if r["email"].lower() == email), None)
        if row is None:
            return None
        return {
            "user_id": row["user_id"],
            "password_hash": row["password_hash"],
            "is_active": row["is_active"],
        }

    def get_active_user(self, user_id):
        row = self.rows.get(user_id)
        if row is None or not row["is_active"]:
            return None
        keys = (
            "user_id",
            "email",
            "display_name",
            "role",
            "department_id",
            "department_name",
        )
        return {k: row[k] for k in keys}


@pytest.fixture
def db(monkeypatch):
    fake = FakeUsers()
    for name in ("get_user_for_login", "get_active_user"):
        monkeypatch.setattr(queries, name, getattr(fake, name))
    monkeypatch.setattr(auth, "now", lambda: fake.clock)
    monkeypatch.setattr(
        main,
        "get_first_department",
        lambda: {"department_id": 1, "name": "Synthetic Cardiology"},
    )
    return fake


@pytest.fixture
def client():
    return TestClient(main.app)


def csrf_from(html):
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def log_in(client, email, password=PASSWORD):
    token = csrf_from(client.get("/login").text)
    return client.post(
        "/login",
        data={"email": email, "password": password, "csrf": token},
        follow_redirects=False,
    )


# --- Logging in ----------------------------------------------------------------


def test_right_password_logs_in_and_shows_name_role_and_logout(db, client):
    db.add("dev.head@example.test", role="Department Head")
    response = log_in(client, "dev.head@example.test")
    assert response.status_code == 303
    assert response.headers["location"] == "/"

    home = client.get("/")
    assert home.status_code == 200
    assert "Synthetic Department Head" in home.text
    assert 'app-user-role">Department Head<' in home.text
    assert "Log out" in home.text


def test_email_is_not_case_sensitive_and_spaces_are_ignored(db, client):
    db.add("dev.employee@example.test")
    response = log_in(client, "  Dev.Employee@EXAMPLE.test ")
    assert response.status_code == 303


def test_password_is_case_sensitive(db, client):
    db.add("dev.employee@example.test")
    response = log_in(client, "dev.employee@example.test", PASSWORD.lower())
    assert response.status_code == 401
    assert auth.LOGIN_ERROR in response.text


@pytest.mark.parametrize(
    "case",
    ["wrong password", "unknown email", "inactive", "no password set", "empty fields"],
)
def test_every_failure_shows_the_same_message(db, client, case):
    db.add("dev.employee@example.test")
    db.add("dev.left@example.test", active=False)
    db.add("dev.nopassword@example.test", password=None)
    email, password = {
        "wrong password": ("dev.employee@example.test", "Not-The-Password-1"),
        "unknown email": ("nobody@example.test", PASSWORD),
        "inactive": ("dev.left@example.test", PASSWORD),
        "no password set": ("dev.nopassword@example.test", PASSWORD),
        "empty fields": ("", ""),
    }[case]
    response = log_in(client, email, password)
    assert response.status_code == 401
    assert auth.LOGIN_ERROR in response.text
    assert client.get("/", follow_redirects=False).status_code == 303


def test_failed_login_keeps_the_email_but_never_the_password(db, client):
    response = log_in(client, "nobody@example.test", "Secret-Typed-Value-9")
    assert 'value="nobody@example.test"' in response.text
    assert "Secret-Typed-Value-9" not in response.text


def test_login_without_csrf_token_is_rejected(db, client):
    db.add("dev.employee@example.test")
    client.get("/login")
    response = client.post(
        "/login",
        data={"email": "dev.employee@example.test", "password": PASSWORD},
        follow_redirects=False,
    )
    assert response.status_code == 400
    assert client.get("/", follow_redirects=False).status_code == 303


def test_login_page_has_no_javascript(client):
    assert "<script" not in client.get("/login").text.lower()


def test_login_page_links_to_request_access_which_is_public(client):
    html = client.get("/login").text
    assert 'href="/request-access"' in html
    assert "Request access" in html
    # People asking for access cannot log in, so the page must stay public.
    assert "/request-access" in main.PUBLIC_PATHS


def test_database_down_during_login_shows_friendly_message(db, client, monkeypatch):
    def boom(email):
        raise RuntimeError("no db")

    monkeypatch.setattr(queries, "get_user_for_login", boom)
    response = log_in(client, "dev.employee@example.test")
    assert response.status_code == 503
    assert "not available right now" in response.text


def test_stored_email_with_capitals_still_matches(db, client):
    # Until migration 009 forces lowercase, stored emails may have capitals.
    db.add("Dev.Mixed@Example.test")
    assert log_in(client, "dev.mixed@example.test").status_code == 303


# --- Staying logged in -----------------------------------------------------------


def test_idle_for_30_minutes_logs_you_out(db, client):
    db.add("dev.employee@example.test")
    log_in(client, "dev.employee@example.test")
    db.clock += auth.IDLE_TIMEOUT_SECONDS + 1
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login?expired=1"
    assert "timed out" in client.get(response.headers["location"]).text


def test_activity_keeps_the_session_alive(db, client):
    db.add("dev.employee@example.test")
    log_in(client, "dev.employee@example.test")
    for _ in range(3):
        db.clock += auth.IDLE_TIMEOUT_SECONDS - 60
        assert client.get("/").status_code == 200


def test_deactivated_user_is_logged_out_on_next_click(db, client):
    user_id = db.add("dev.employee@example.test")
    log_in(client, "dev.employee@example.test")
    db.rows[user_id]["is_active"] = False
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_role_change_shows_on_next_click(db, client):
    user_id = db.add("dev.employee@example.test", role="Employee")
    log_in(client, "dev.employee@example.test")
    db.rows[user_id]["role"] = "Department Head"
    assert 'app-user-role">Department Head<' in client.get("/").text


# --- Logging out -----------------------------------------------------------------


def test_logout_ends_the_session(db, client):
    db.add("dev.employee@example.test")
    log_in(client, "dev.employee@example.test")
    token = csrf_from(client.get("/").text)
    response = client.post("/logout", data={"csrf": token}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    assert client.get("/", follow_redirects=False).status_code == 303


def test_logout_without_csrf_token_is_rejected(db, client):
    db.add("dev.employee@example.test")
    log_in(client, "dev.employee@example.test")
    response = client.post("/logout", follow_redirects=False)
    assert response.status_code == 400
    assert client.get("/").status_code == 200


def test_old_session_cookie_cannot_be_reused_after_login(db, client):
    db.add("dev.employee@example.test")
    client.get("/login")
    before = client.cookies.get("session")
    log_in(client, "dev.employee@example.test")
    assert client.cookies.get("session") != before


# --- Every page needs a login ------------------------------------------------------


def _page_paths():
    return sorted(
        r.path
        for r in main.app.routes
        if isinstance(r, APIRoute)
        and "GET" in r.methods
        and r.path not in main.PUBLIC_PATHS
    )


def test_the_protected_list_includes_the_known_pages():
    assert {"/", "/contracts", "/stats"} <= set(_page_paths())


@pytest.mark.parametrize("path", _page_paths())
def test_logged_out_visitor_is_sent_to_login(client, path):
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_session_cookie_is_http_only_and_same_site(db, client):
    db.add("dev.employee@example.test")
    cookie = log_in(client, "dev.employee@example.test").headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=lax" in cookie


def test_cookies_require_https_outside_development(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    assert auth.cookies_https_only() is True
    monkeypatch.setenv("APP_ENV", "development")
    assert auth.cookies_https_only() is False


def test_short_or_missing_secret_key_is_refused(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "too-short")
    with pytest.raises(RuntimeError):
        auth.secret_key()
    monkeypatch.delenv("SECRET_KEY")
    with pytest.raises(RuntimeError):
        auth.secret_key()
