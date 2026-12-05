import base64
import importlib
import json
import logging
import re

import pytest
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner

from app import auth, config, main
from tests.helpers import (
    PASSWORD,
    USERS,
    csrf_from,
    install_fake_users,
    logged_in_client,
    login,
)


@pytest.fixture
def client(monkeypatch):
    install_fake_users(monkeypatch)
    return TestClient(main.app)


def _post_login(client, email, password, **extra):
    page = client.get("/login")
    data = {"email": email, "password": password, "csrf_token": csrf_from(page.text)}
    data.update(extra)
    return client.post("/login", data=data, follow_redirects=False)


def _error_text(html):
    match = re.search(r'role="alert">(.*?)</div>', html, re.S)
    assert match, "no error message shown"
    return match.group(1).strip()


# --- Sign in ------------------------------------------------------------------


def test_login_page_is_public_and_has_no_javascript(client):
    response = client.get("/login")

    assert response.status_code == 200
    assert 'name="csrf_token"' in response.text
    assert 'type="password"' in response.text
    assert "<script" not in response.text.lower()


def test_login_success_redirects_home_with_session(client):
    response = login(client, "employee")

    assert response.status_code == 303
    assert response.headers["location"] == "/"
    assert client.get("/", follow_redirects=False).status_code != 303


def test_session_cookie_is_httponly_and_samesite_lax(client):
    cookie = login(client, "admin").headers["set-cookie"].lower()

    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    assert "secure" not in cookie  # https_only defaults to false in development


def test_session_holds_only_the_user_id_and_csrf_token(client):
    login(client, "admin")
    # Read the session back the way the middleware does.
    raw = client.cookies.get("session")
    data = json.loads(base64.b64decode(TimestampSigner(config.get_secret_key()).unsign(raw)))

    assert set(data) == {"user_id", "csrf"}
    assert PASSWORD not in json.dumps(data)


@pytest.mark.parametrize(
    "email,password",
    [
        (USERS["admin"]["email"], "wrong-password"),
        ("nobody@example.test", PASSWORD),
        ("nobody@example.test", "wrong-password"),
        (USERS["inactive"]["email"], PASSWORD),
        ("", ""),
    ],
)
def test_failed_login_gives_one_generic_message(client, email, password):
    response = _post_login(client, email, password)

    assert response.status_code == 401
    assert _error_text(response.text) == main.LOGIN_FAILED


def test_failed_login_never_says_which_part_was_wrong(client):
    wrong_pw = _post_login(client, USERS["admin"]["email"], "nope").text
    wrong_email = _post_login(client, "nobody@example.test", PASSWORD).text

    assert _error_text(wrong_pw) == _error_text(wrong_email)
    for word in ("email not found", "unknown user", "incorrect password", "no such"):
        assert word not in wrong_pw.lower()


def test_failed_login_does_not_sign_in(client):
    _post_login(client, USERS["admin"]["email"], "wrong")

    assert client.get("/", follow_redirects=False).status_code == 303


def test_login_database_error_is_503_not_a_credentials_message(monkeypatch, client):
    import pyodbc

    def broken(email):
        raise pyodbc.Error("db down")

    monkeypatch.setattr(auth.queries, "get_user_for_login", broken)
    response = _post_login(client, USERS["admin"]["email"], PASSWORD)

    assert response.status_code == 503
    assert _error_text(response.text) == main.LOGIN_UNAVAILABLE


def test_password_is_never_logged(client, caplog):
    caplog.set_level(logging.DEBUG)
    _post_login(client, USERS["admin"]["email"], "secret-wrong-password-xyz")
    _post_login(client, USERS["admin"]["email"], PASSWORD)

    assert "secret-wrong-password-xyz" not in caplog.text
    assert PASSWORD not in caplog.text
    assert USERS["admin"]["email"] not in caplog.text


# --- authenticate() and hashing ----------------------------------------------


def test_hash_is_argon2_and_not_the_password():
    hashed = auth.hash_password(PASSWORD)

    assert hashed.startswith("$argon2")
    assert PASSWORD not in hashed
    assert auth.hash_password(PASSWORD) != hashed  # random salt


def test_authenticate_returns_user_without_hash(monkeypatch):
    install_fake_users(monkeypatch)

    user = auth.authenticate(f"  {USERS['legal']['email']} ", PASSWORD)

    assert user["role"] == "Legal"
    assert "password_hash" not in user
    assert auth.authenticate(USERS["legal"]["email"], "wrong") is None
    assert auth.authenticate("nobody@example.test", PASSWORD) is None


def test_authenticate_rejects_user_with_no_hash_and_bad_hash(monkeypatch):
    for stored in (None, "", "not-a-real-hash"):
        monkeypatch.setattr(
            auth.queries,
            "get_user_for_login",
            lambda email, stored=stored: {**USERS["admin"], "password_hash": stored},
        )
        assert auth.authenticate(USERS["admin"]["email"], PASSWORD) is None


# --- Everything is protected ---------------------------------------------------


@pytest.mark.parametrize(
    "url,expected",
    [
        ("/", "/login?next=%2F"),
        ("/contracts", "/login?next=%2Fcontracts"),
        ("/contracts?category=active", "/login?next=%2Fcontracts%3Fcategory%3Dactive"),
        ("/contracts/10", "/login?next=%2Fcontracts%2F10"),
        ("/contracts/10/pdf", "/login?next=%2Fcontracts%2F10%2Fpdf"),
    ],
)
def test_unauthenticated_requests_redirect_to_login(client, url, expected):
    response = client.get(url, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == expected


def test_unauthenticated_post_redirects_to_login(client):
    response = client.post("/logout", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_static_files_need_no_login(client):
    assert client.get("/static/css/app.css").status_code == 200


def test_a_new_route_is_protected_automatically(client):
    main.app.add_api_route("/probe-new-route", lambda: {"ok": True}, methods=["GET"])
    try:
        response = client.get("/probe-new-route", follow_redirects=False)
        assert response.status_code == 303
    finally:
        main.app.router.routes.pop()


def test_deactivated_user_is_signed_out_on_next_request(monkeypatch, client):
    login(client, "admin")
    monkeypatch.setattr(auth.queries, "get_user_by_id", lambda user_id: None)

    assert client.get("/", follow_redirects=False).status_code == 303


def test_pages_are_not_cached(monkeypatch):
    client = logged_in_client(monkeypatch)
    monkeypatch.setattr(main, "get_contract_counts", lambda user: {"active": 0, "expired": 0, "coming_due": 0})
    monkeypatch.setattr(main, "list_departments_with_counts", lambda user: [])

    assert client.get("/").headers["cache-control"] == "no-store"
    assert client.get("/login", follow_redirects=False).headers["cache-control"] == "no-store"
    assert "cache-control" not in client.get("/static/css/app.css").headers


# --- Logout -------------------------------------------------------------------


def test_navbar_shows_name_role_and_logout_button(monkeypatch):
    client = logged_in_client(monkeypatch, "head")
    monkeypatch.setattr(main, "get_contract_counts", lambda user: {"active": 0, "expired": 0, "coming_due": 0})
    monkeypatch.setattr(main, "list_departments_with_counts", lambda user: [])

    html = client.get("/").text

    assert "Synthetic Head" in html
    assert "Department Head" in html
    assert re.search(r'<form method="post" action="/logout".*?Logout</button>', html, re.S)


def test_logout_ends_the_session(monkeypatch):
    client = logged_in_client(monkeypatch)
    monkeypatch.setattr(main, "list_contracts", lambda user, category=None: [])
    token = csrf_from(client.get("/contracts").text)

    response = client.post("/logout", data={"csrf_token": token}, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    assert client.get("/contracts", follow_redirects=False).status_code == 303


def test_logout_needs_a_csrf_token(monkeypatch):
    client = logged_in_client(monkeypatch)
    monkeypatch.setattr(main, "list_contracts", lambda user, category=None: [])

    assert client.post("/logout", follow_redirects=False).status_code == 403
    assert client.get("/contracts", follow_redirects=False).status_code == 200  # still signed in


# --- CSRF ---------------------------------------------------------------------


def test_login_post_without_csrf_token_is_rejected(monkeypatch, client):
    called = []
    monkeypatch.setattr(auth, "authenticate", lambda e, p: called.append(1))
    client.get("/login")

    response = client.post(
        "/login",
        data={"email": USERS["admin"]["email"], "password": PASSWORD},
        follow_redirects=False,
    )

    assert response.status_code == 403
    assert called == []


def test_login_post_with_wrong_csrf_token_is_rejected(client):
    client.get("/login")

    response = client.post(
        "/login",
        data={"email": USERS["admin"]["email"], "password": PASSWORD, "csrf_token": "forged"},
        follow_redirects=False,
    )

    assert response.status_code == 403
    assert client.get("/", follow_redirects=False).status_code == 303


def test_login_post_with_no_session_at_all_is_rejected(client):
    response = client.post(
        "/login",
        data={"email": USERS["admin"]["email"], "password": PASSWORD, "csrf_token": "x"},
        follow_redirects=False,
    )

    assert response.status_code == 403


def test_csrf_token_is_replaced_at_login(monkeypatch, client):
    monkeypatch.setattr(main, "list_contracts", lambda user, category=None: [])
    old = csrf_from(client.get("/login").text)
    login(client, "admin")
    new = csrf_from(client.get("/contracts").text)

    assert new != old
    stale = client.post("/logout", data={"csrf_token": old}, follow_redirects=False)
    assert stale.status_code == 403


# --- Redirect after login ------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "//evil.com",
        "https://evil.com",
        "http://evil.com/x",
        "/\\evil.com",
        "\\\\evil.com",
        "javascript:alert(1)",
        "evil.com",
        "/ok\r\nLocation: https://evil.com",
        "/login",
    ],
)
def test_login_never_redirects_off_site(client, bad):
    response = _post_login(client, USERS["admin"]["email"], PASSWORD, next=bad)

    assert response.status_code == 303
    assert response.headers["location"] == "/"


def test_bad_next_in_url_is_not_reflected_into_the_form(client):
    html = client.get("/login?next=//evil.com").text

    assert "evil.com" not in html


def test_login_follows_a_local_next(client):
    response = _post_login(
        client, USERS["admin"]["email"], PASSWORD, next="/contracts?category=expired"
    )

    assert response.headers["location"] == "/contracts?category=expired"


def test_login_form_carries_a_local_next(client):
    html = client.get("/login?next=%2Fcontracts%2F10").text

    assert 'name="next" value="/contracts/10"' in html


# --- Startup -------------------------------------------------------------------


def test_app_refuses_to_start_without_secret_key(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)

    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        importlib.reload(main)


def test_blank_or_short_secret_key_is_refused(monkeypatch):
    for bad in ("", "   ", "too-short"):
        monkeypatch.setenv("SECRET_KEY", bad)
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            config.get_secret_key()


@pytest.mark.parametrize(
    "value,expected",
    [(None, False), ("", False), ("false", False), ("true", True), ("1", True), ("TRUE", True)],
)
def test_https_only_setting_defaults_to_false(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("SESSION_HTTPS_ONLY", raising=False)
    else:
        monkeypatch.setenv("SESSION_HTTPS_ONLY", value)

    assert config.session_https_only() is expected
