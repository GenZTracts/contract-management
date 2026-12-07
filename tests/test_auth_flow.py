import re

import pytest
from fastapi.testclient import TestClient

from app import main
from app.security import hash_token
from tests.conftest import PASSWORD, PASSWORD_HASH


@pytest.fixture
def client():
    return TestClient(main.app, follow_redirects=False)


def csrf(client, path="/login"):
    html = client.get(path).text
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def post(client, path, data, token=None, page="/login"):
    data = dict(data)
    data["csrf_token"] = csrf(client, page) if token is None else token
    return client.post(path, data=data)


SIGNUP = {
    "display_name": "Synthetic Newcomer",
    "email": "New.User@Example.test",
    "department_id": "1",
    "password": PASSWORD,
    "password_confirm": PASSWORD,
}


# --- sign up ---------------------------------------------------------------


def test_signup_creates_inactive_employee_with_hashed_password(client, fake_db):
    r = post(client, "/signup", SIGNUP, page="/signup")
    assert r.status_code == 200 and "waiting for Admin approval" in r.text
    user = fake_db.get_user_by_email("new.user@example.test")  # lower-cased
    assert user["is_active"] is False and user["role"] == "Employee"
    assert user["password_hash"].startswith("scrypt$")
    assert PASSWORD not in user["password_hash"]


def test_signup_duplicate_email_looks_identical_and_creates_nothing(client, fake_db):
    fake_db.add_user("new.user@example.test", password_hash=PASSWORD_HASH)
    r = post(client, "/signup", SIGNUP, page="/signup")
    assert r.status_code == 200 and "waiting for Admin approval" in r.text
    assert len(fake_db.users) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"email": "not-an-email"},
        {"display_name": "   "},
        {"department_id": "99"},
        {"department_id": ""},
        {"password": "short", "password_confirm": "short"},
        {"password_confirm": "something else entirely"},
    ],
)
def test_signup_validation_errors(client, fake_db, change):
    r = post(client, "/signup", {**SIGNUP, **change}, page="/signup")
    assert r.status_code == 400
    assert fake_db.users == {}
    assert PASSWORD not in r.text  # the password is never echoed back


def test_post_without_csrf_token_is_rejected(client, fake_db):
    assert client.post("/signup", data=SIGNUP).status_code == 403
    assert (
        client.post("/login", data={"email": "a@b.co", "password": "x"}).status_code
        == 403
    )
    r = client.post("/login", data={"csrf_token": "forged.value"})
    assert r.status_code == 403
    assert fake_db.users == {}


# --- log in ----------------------------------------------------------------


def test_login_success_sets_hardened_cookie_and_stores_only_the_hash(client, fake_db):
    fake_db.add_user("a@example.test", "Synthetic Alice", PASSWORD_HASH)
    r = post(client, "/login", {"email": "A@Example.test", "password": PASSWORD})
    assert (
        r.status_code == 303 and r.headers["location"] == "/about"
    )  # the landing page
    cookie = r.headers["set-cookie"]
    assert "session=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
    token = client.cookies.get("session")
    assert hash_token(token) in fake_db.sessions
    assert token not in fake_db.sessions
    page = client.get("/contracts")
    assert page.status_code == 200 and "Synthetic Alice" in page.text


def test_secure_cookie_flag_follows_environment(client, fake_db, monkeypatch):
    fake_db.add_user("a@example.test", password_hash=PASSWORD_HASH)
    token = csrf(client)  # fetched first: a Secure csrf cookie is not sent over http
    monkeypatch.setenv("COOKIE_SECURE", "1")
    r = post(
        client, "/login", {"email": "a@example.test", "password": PASSWORD}, token=token
    )
    assert r.status_code == 303 and "Secure" in r.headers["set-cookie"]


def test_wrong_password_and_unknown_email_give_the_same_message(client, fake_db):
    fake_db.add_user("a@example.test", password_hash=PASSWORD_HASH)
    wrong = post(client, "/login", {"email": "a@example.test", "password": "nope" * 5})
    unknown = post(
        client, "/login", {"email": "who@example.test", "password": PASSWORD}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert "Invalid email or password." in wrong.text
    assert "Invalid email or password." in unknown.text
    assert "session" not in client.cookies


def test_pending_account_cannot_log_in_even_with_right_password(client, fake_db):
    fake_db.add_user("p@example.test", password_hash=PASSWORD_HASH, active=False)
    r = post(client, "/login", {"email": "p@example.test", "password": PASSWORD})
    assert r.status_code == 403 and "waiting for Admin approval" in r.text
    assert fake_db.sessions == {}


def test_account_without_a_password_cannot_log_in(client, fake_db):
    fake_db.add_user("seed@example.test", password_hash=None)
    r = post(client, "/login", {"email": "seed@example.test", "password": PASSWORD})
    assert r.status_code == 401


def test_repeated_failures_lock_out_even_the_right_password(client, fake_db):
    fake_db.add_user("a@example.test", password_hash=PASSWORD_HASH)
    for _ in range(5):
        r = post(client, "/login", {"email": "a@example.test", "password": "wrong" * 4})
        assert r.status_code == 401
    r = post(client, "/login", {"email": "a@example.test", "password": PASSWORD})
    assert r.status_code == 429 and "Too many attempts" in r.text
    assert fake_db.sessions == {}


# --- access and sign out -----------------------------------------------------


def test_contracts_requires_login(client, fake_db):
    r = client.get("/contracts")
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_expired_session_is_treated_as_signed_out(client, fake_db):
    uid = fake_db.add_user("a@example.test")
    token = fake_db.start_session(uid)
    fake_db.sessions[hash_token(token)] = (
        uid,
        fake_db.sessions[hash_token(token)][1].replace(year=2000),
    )
    client.cookies.set("session", token)
    assert client.get("/contracts").status_code == 303


def test_sign_out_ends_the_session(client, fake_db):
    fake_db.add_user("a@example.test", password_hash=PASSWORD_HASH)
    post(client, "/login", {"email": "a@example.test", "password": PASSWORD})
    old_token = client.cookies.get("session")
    r = post(client, "/logout", {}, page="/contracts")
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert hash_token(old_token) not in fake_db.sessions
    client.cookies.set("session", old_token)  # a stolen copy no longer works
    assert client.get("/contracts").status_code == 303


def test_sign_out_needs_csrf_token(client, fake_db):
    uid = fake_db.add_user("a@example.test")
    client.cookies.set("session", fake_db.start_session(uid))
    assert client.post("/logout").status_code == 403
    assert fake_db.sessions  # still signed in


def test_site_title_is_gifford_contracts(client, fake_db):
    for path in ("/login", "/signup"):
        text = client.get(path).text
        assert "<title>" in text and "Gifford Contracts</title>" in text
        assert 'alt="Gifford Health Care"' in text
        assert '<span class="wordmark">Contracts</span></a>' in text
    uid = fake_db.add_user("a@example.test")
    client.cookies.set("session", fake_db.start_session(uid))
    assert "Gifford Contracts</title>" in client.get("/contracts").text


def test_header_links_follow_sign_in_state(client, fake_db):
    anon = client.get("/login").text
    assert "/signup" in anon and "Sign out" not in anon
    uid = fake_db.add_user("a@example.test", "Synthetic Alice")
    client.cookies.set("session", fake_db.start_session(uid))
    signed = client.get("/contracts").text
    assert "Sign out" in signed and "Approve users" not in signed


def test_auth_pages_have_no_javascript(client, fake_db):
    for path in ("/login", "/signup"):
        assert "<script" not in client.get(path).text.lower()


# --- admin approval -----------------------------------------------------------


def test_admin_approves_pending_user_with_a_role(client, fake_db):
    admin = fake_db.add_user("admin@example.test", role="Admin")
    pending = fake_db.add_user(
        "p@example.test", "Synthetic Pending", PASSWORD_HASH, active=False
    )
    client.cookies.set("session", fake_db.start_session(admin))
    page = client.get("/admin/users")
    assert page.status_code == 200 and "Synthetic Pending" in page.text
    r = post(
        client,
        f"/admin/users/{pending}/approve",
        {"role": "Finance"},
        page="/admin/users",
    )
    assert r.status_code == 303
    assert (
        fake_db.users[pending]["is_active"]
        and fake_db.users[pending]["role"] == "Finance"
    )
    # and now they can log in
    other = TestClient(main.app, follow_redirects=False)
    ok = post(other, "/login", {"email": "p@example.test", "password": PASSWORD})
    assert ok.status_code == 303


def test_admin_cannot_approve_with_an_unknown_role(client, fake_db):
    admin = fake_db.add_user("admin@example.test", role="Admin")
    pending = fake_db.add_user(
        "p@example.test", password_hash=PASSWORD_HASH, active=False
    )
    client.cookies.set("session", fake_db.start_session(admin))
    r = post(
        client,
        f"/admin/users/{pending}/approve",
        {"role": "Superuser"},
        page="/admin/users",
    )
    assert r.status_code == 400 and not fake_db.users[pending]["is_active"]


@pytest.mark.parametrize("role", ["Employee", "Department Head", "Legal", "Finance"])
def test_non_admins_cannot_use_admin_pages(client, fake_db, role):
    user = fake_db.add_user("u@example.test", role=role)
    pending = fake_db.add_user(
        "p@example.test", password_hash=PASSWORD_HASH, active=False
    )
    client.cookies.set("session", fake_db.start_session(user))
    assert client.get("/admin/users").status_code == 403
    token = csrf(client, "/contracts")
    r = client.post(
        f"/admin/users/{pending}/approve", data={"role": "Admin", "csrf_token": token}
    )
    assert r.status_code == 403 and not fake_db.users[pending]["is_active"]


def test_admin_pages_redirect_when_signed_out(client, fake_db):
    assert client.get("/admin/users").status_code == 303
    assert client.post("/admin/users/1/approve", data={}).status_code == 303


# --- first admin script --------------------------------------------------------


def test_create_admin_script(fake_db, monkeypatch, capsys):
    from scripts import create_admin

    answers = iter([PASSWORD, PASSWORD])
    monkeypatch.setattr(create_admin.getpass, "getpass", lambda prompt: next(answers))
    code = create_admin.main(
        ["--email", "Boss@Example.test", "--name", "Synthetic Boss"]
    )
    assert code == 0
    user = fake_db.get_user_by_email("boss@example.test")
    assert user["role"] == "Admin" and user["is_active"]
    assert user["password_hash"].startswith("scrypt$")


def test_create_admin_rejects_short_or_mismatched_passwords(fake_db, monkeypatch):
    from scripts import create_admin

    for pair in (("short", "short"), (PASSWORD, "different password!!")):
        answers = iter(pair)
        monkeypatch.setattr(
            create_admin.getpass, "getpass", lambda prompt: next(answers)
        )
        assert create_admin.main(["--email", "b@example.test", "--name", "B"]) == 1
    assert fake_db.users == {}
