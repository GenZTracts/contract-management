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


def test_signup_creates_inactive_supervisor_with_hashed_password(client, fake_db):
    r = post(client, "/signup", SIGNUP, page="/signup")
    assert r.status_code == 200 and "waiting for Superadmin approval" in r.text
    user = fake_db.get_user_by_email("new.user@example.test")  # lower-cased
    assert user["is_active"] is False and user["role"] == "Supervisor"
    assert user["password_hash"].startswith("scrypt$")
    assert PASSWORD not in user["password_hash"]


def test_signup_duplicate_email_looks_identical_and_creates_nothing(client, fake_db):
    fake_db.add_user("new.user@example.test", password_hash=PASSWORD_HASH)
    r = post(client, "/signup", SIGNUP, page="/signup")
    assert r.status_code == 200 and "waiting for Superadmin approval" in r.text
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
    assert r.status_code == 303 and r.headers["location"] == "/dashboard"
    cookie = r.headers["set-cookie"]
    assert "session=" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
    token = client.cookies.get("session")
    assert hash_token(token) in fake_db.sessions
    assert token not in fake_db.sessions
    page = client.get("/dashboard")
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
    assert r.status_code == 403 and "waiting for Superadmin approval" in r.text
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


def test_dashboard_requires_login(client, fake_db):
    r = client.get("/dashboard")
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_old_contracts_address_goes_to_the_dashboard(client, fake_db):
    r = client.get("/contracts")
    assert r.status_code == 303 and r.headers["location"] == "/dashboard"


def test_expired_session_is_treated_as_signed_out(client, fake_db):
    uid = fake_db.add_user("a@example.test")
    token = fake_db.start_session(uid)
    fake_db.sessions[hash_token(token)] = (
        uid,
        fake_db.sessions[hash_token(token)][1].replace(year=2000),
    )
    client.cookies.set("session", token)
    assert client.get("/dashboard").status_code == 303


def test_sign_out_ends_the_session(client, fake_db):
    fake_db.add_user("a@example.test", password_hash=PASSWORD_HASH)
    post(client, "/login", {"email": "a@example.test", "password": PASSWORD})
    old_token = client.cookies.get("session")
    r = post(client, "/logout", {}, page="/dashboard")
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert hash_token(old_token) not in fake_db.sessions
    client.cookies.set("session", old_token)  # a stolen copy no longer works
    assert client.get("/dashboard").status_code == 303


def test_sign_out_needs_csrf_token(client, fake_db):
    uid = fake_db.add_user("a@example.test")
    client.cookies.set("session", fake_db.start_session(uid))
    assert client.post("/logout").status_code == 403
    assert fake_db.sessions  # still signed in


def test_site_title_is_gifford_contracts(client, fake_db):
    for path in ("/login", "/signup"):
        text = client.get(path).text
        assert "<title>" in text and "Gifford contracts</title>" in text
        assert 'class="app-brand" href="/">Gifford contracts</a>' in text
    uid = fake_db.add_user("a@example.test")
    client.cookies.set("session", fake_db.start_session(uid))
    assert "Gifford contracts</title>" in client.get("/dashboard").text


def test_header_links_follow_sign_in_state(client, fake_db):
    anon = client.get("/login").text
    assert "/signup" in anon and "Sign out" not in anon
    uid = fake_db.add_user("a@example.test", "Synthetic Alice")
    client.cookies.set("session", fake_db.start_session(uid))
    signed = client.get("/dashboard").text
    assert "Sign out" in signed and "Approve users" not in signed


def test_auth_pages_have_no_javascript(client, fake_db):
    for path in ("/login", "/signup"):
        assert "<script" not in client.get(path).text.lower()


# --- admin approval -----------------------------------------------------------


def test_admin_approves_pending_user_with_a_role(client, fake_db):
    admin = fake_db.add_user("admin@example.test", role="Superadmin")
    pending = fake_db.add_user(
        "p@example.test", "Synthetic Pending", PASSWORD_HASH, active=False
    )
    client.cookies.set("session", fake_db.start_session(admin))
    page = client.get("/admin/users")
    assert page.status_code == 200 and "Synthetic Pending" in page.text
    r = post(
        client,
        f"/admin/users/{pending}/approve",
        {"role": "Manager"},
        page="/admin/users",
    )
    assert r.status_code == 303
    assert (
        fake_db.users[pending]["is_active"]
        and fake_db.users[pending]["role"] == "Manager"
    )
    assert fake_db.vp_departments[pending] == set()
    # and now they can log in
    other = TestClient(main.app, follow_redirects=False)
    ok = post(other, "/login", {"email": "p@example.test", "password": PASSWORD})
    assert ok.status_code == 303


def test_admin_cannot_approve_with_an_unknown_role(client, fake_db):
    admin = fake_db.add_user("admin@example.test", role="Superadmin")
    pending = fake_db.add_user(
        "p@example.test", password_hash=PASSWORD_HASH, active=False
    )
    client.cookies.set("session", fake_db.start_session(admin))
    r = post(
        client,
        f"/admin/users/{pending}/approve",
        {"role": "Admin"},  # an old role name is no longer valid
        page="/admin/users",
    )
    assert r.status_code == 400 and not fake_db.users[pending]["is_active"]


@pytest.mark.parametrize("role", ["Supervisor", "Manager", "Vice President"])
def test_only_superadmins_can_use_admin_pages(client, fake_db, role):
    user = fake_db.add_user("u@example.test", role=role)
    pending = fake_db.add_user(
        "p@example.test", password_hash=PASSWORD_HASH, active=False
    )
    client.cookies.set("session", fake_db.start_session(user))
    assert client.get("/admin/users").status_code == 403
    token = csrf(client, "/dashboard")
    r = client.post(
        f"/admin/users/{pending}/approve",
        data={"role": "Superadmin", "csrf_token": token},
    )
    assert r.status_code == 403 and not fake_db.users[pending]["is_active"]


def test_admin_pages_redirect_when_signed_out(client, fake_db):
    assert client.get("/admin/users").status_code == 303
    assert client.post("/admin/users/1/approve", data={}).status_code == 303


def _approve_vp(client, fake_db, departments):
    admin = fake_db.add_user("admin@example.test", role="Superadmin")
    pending = fake_db.add_user(
        "p@example.test", password_hash=PASSWORD_HASH, active=False
    )
    client.cookies.set("session", fake_db.start_session(admin))
    data = {"role": "Vice President"}
    if departments:
        # The form sends one value per ticked box: use a raw body for repeated names.
        body = "&".join(f"vp_departments={d}" for d in departments)
        token = csrf(client, "/admin/users")
        r = client.post(
            f"/admin/users/{pending}/approve",
            content=f"role=Vice+President&{body}&csrf_token={token}",
            headers={"content-type": "application/x-www-form-urlencoded"},
        )
    else:
        r = post(client, f"/admin/users/{pending}/approve", data, page="/admin/users")
    return pending, r


def test_approving_a_vice_president_saves_their_departments(client, fake_db):
    pending, r = _approve_vp(client, fake_db, [1, 3])
    assert r.status_code == 303 and r.headers["location"] == "/admin/users"
    assert fake_db.users[pending]["role"] == "Vice President"
    assert fake_db.vp_departments[pending] == {1, 3}


def test_vice_president_needs_at_least_one_department(client, fake_db):
    pending, r = _approve_vp(client, fake_db, [])
    assert r.headers["location"] == "/admin/users?error=vp_departments"
    assert not fake_db.users[pending]["is_active"]
    page = client.get("/admin/users?error=vp_departments")
    assert "Choose at least one department for a Vice President." in page.text


def test_vice_president_cannot_be_given_unknown_departments(client, fake_db):
    pending, r = _approve_vp(client, fake_db, [1, 99])
    assert r.headers["location"] == "/admin/users?error=vp_departments"
    assert not fake_db.users[pending]["is_active"]


def test_approval_page_only_shows_fixed_error_messages(client, fake_db):
    admin = fake_db.add_user("admin@example.test", role="Superadmin")
    client.cookies.set("session", fake_db.start_session(admin))
    page = client.get("/admin/users?error=Your+account+is+compromised")
    assert "compromised" not in page.text


def test_approval_page_lists_departments_for_vice_presidents(client, fake_db):
    admin = fake_db.add_user("admin@example.test", role="Superadmin")
    fake_db.add_user("p@example.test", password_hash=PASSWORD_HASH, active=False)
    client.cookies.set("session", fake_db.start_session(admin))
    page = client.get("/admin/users").text
    assert page.count('name="vp_departments"') == 3
    for role in ("Supervisor", "Manager", "Vice President", "Superadmin"):
        assert f'<option value="{role}"' in page
    assert 'value="Admin"' not in page


# --- account-creation script -------------------------------------------------


def _run_script(monkeypatch, *argv, passwords=(PASSWORD, PASSWORD)):
    from scripts import create_user

    answers = iter(passwords)
    monkeypatch.setattr(create_user.getpass, "getpass", lambda prompt: next(answers))
    return create_user.main(list(argv))


def test_create_user_defaults_to_superadmin(fake_db, monkeypatch):
    code = _run_script(
        monkeypatch, "--email", "Boss@Example.test", "--name", "Synthetic Boss"
    )
    assert code == 0
    user = fake_db.get_user_by_email("boss@example.test")
    assert user["role"] == "Superadmin" and user["is_active"]
    assert user["password_hash"].startswith("scrypt$")


def test_create_user_manager_needs_a_department(fake_db, monkeypatch, capsys):
    args = ("--email", "m@example.test", "--name", "M", "--role", "Manager")
    assert _run_script(monkeypatch, *args) == 1
    assert "needs --department" in capsys.readouterr().err
    assert _run_script(monkeypatch, *args, "--department", "Synthetic Radiology") == 0
    assert fake_db.get_user_by_email("m@example.test")["department_id"] == 2


def test_create_user_vice_president_departments(fake_db, monkeypatch, capsys):
    args = ("--email", "v@example.test", "--name", "V", "--role", "Vice President")
    assert _run_script(monkeypatch, *args) == 1  # none given
    assert _run_script(monkeypatch, *args, "--vp-departments", "Synthetic Nowhere") == 1
    assert "Unknown" in capsys.readouterr().err
    code = _run_script(
        monkeypatch,
        *args,
        "--vp-departments",
        "Synthetic Cardiology, Synthetic Pharmacy",
    )
    assert code == 0
    uid = fake_db.get_user_by_email("v@example.test")["user_id"]
    assert fake_db.vp_departments[uid] == {1, 3}


def test_create_user_rejects_the_old_admin_role(fake_db, monkeypatch):
    with pytest.raises(SystemExit):
        _run_script(
            monkeypatch, "--email", "a@example.test", "--name", "A", "--role", "Admin"
        )


def test_create_user_rejects_short_or_mismatched_passwords(fake_db, monkeypatch):
    for pair in (("short", "short"), (PASSWORD, "different password!!")):
        code = _run_script(
            monkeypatch, "--email", "b@example.test", "--name", "B", passwords=pair
        )
        assert code == 1
    assert fake_db.users == {}
