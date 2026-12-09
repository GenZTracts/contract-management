import pytest
from fastapi.testclient import TestClient

from app import auth, main

client = TestClient(main.app, follow_redirects=False)


@pytest.fixture(autouse=True)
def _on_this_computer(monkeypatch):
    monkeypatch.setattr(auth, "client_host", lambda request: "127.0.0.1")


def test_contracts_opens_without_login_in_development_mode(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_SKIP_LOGIN", "1")
    r = client.get("/contracts")
    assert r.status_code == 200
    assert "Showing: All departments" in r.text
    # the header shows no dev label, name, role or sign-out, but keeps Approve users
    for hidden in ("Dev mode", "login skipped", "Sign out", "bar-user", "Admin"):
        assert hidden not in r.text
    assert 'href="/admin/users">Approve users</a>' in r.text
    # but it does offer the Log in and Sign up links
    assert 'href="/login">Log in</a>' in r.text
    assert 'href="/request-access">Request access</a>' in r.text


def test_switch_does_nothing_outside_development(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DEV_SKIP_LOGIN", "1")
    r = client.get("/contracts")
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_switch_must_be_exactly_one(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    for value in ("0", "", "true", "yes"):
        monkeypatch.setenv("DEV_SKIP_LOGIN", value)
        assert client.get("/contracts").status_code == 303


def test_login_is_required_by_default(fake_db):
    assert client.get("/contracts").status_code == 303


def test_dev_mode_does_not_touch_the_database(monkeypatch, fake_db):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_SKIP_LOGIN", "1")
    client.get("/contracts")
    assert fake_db.users == {} and fake_db.sessions == {}


def test_dashboard_also_opens_and_shows_no_dev_label(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_SKIP_LOGIN", "1")
    r = client.get("/dashboard")
    assert r.status_code == 200
    assert "Dev mode" not in r.text and "Sign out" not in r.text
    assert "Approve users" in r.text


def test_a_real_signed_in_admin_still_sees_name_role_and_sign_out(fake_db):
    uid = fake_db.add_user("a@example.test", "Synthetic Admin", role="Admin")
    c = TestClient(main.app, follow_redirects=False)
    c.cookies.set("session", fake_db.start_session(uid))
    text = c.get("/contracts").text
    assert "Synthetic Admin" in text and "Admin" in text
    assert "Sign out" in text and "Approve users" in text


def test_approve_users_page_opens_in_dev_mode(monkeypatch, fake_db):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_SKIP_LOGIN", "1")
    fake_db.create_access_request(
        "p@example.test", "Synthetic Pending", 1, "Synthetic reason", "x"
    )
    r = client.get("/admin/users")
    assert r.status_code == 200
    assert "Synthetic Pending" in r.text and "Approve" in r.text
    assert "Dev mode" not in r.text and "Sign out" not in r.text


def test_login_and_signup_pages_open_in_dev_mode(monkeypatch, fake_db):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_SKIP_LOGIN", "1")
    for path, marker in (("/login", "Log in"), ("/request-access", "Send request")):
        r = client.get(path)
        assert r.status_code == 200 and marker in r.text  # not bounced to /contracts
    assert "Sign out" not in client.get("/login").text


def test_a_real_login_wins_over_the_dev_shortcut(monkeypatch, fake_db):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_SKIP_LOGIN", "1")
    uid = fake_db.add_user(
        "e@example.test",
        "Synthetic Employee",
        role="Employee",
        department="Synthetic Cardiology",
    )
    c = TestClient(main.app, follow_redirects=False)
    c.cookies.set("session", fake_db.start_session(uid))
    text = c.get("/contracts").text
    assert "Synthetic Employee" in text and "Sign out" in text
    assert "Showing: Synthetic Cardiology" in text  # Employee limits apply, not Admin
    assert "Approve users" not in text
    assert 'href="/request-access">Request access</a>' not in text
    # a real signed-in user is sent away from the sign-up page
    assert c.get("/request-access").status_code == 303


def test_a_stale_cookie_falls_back_to_the_dev_shortcut(monkeypatch, fake_db):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_SKIP_LOGIN", "1")
    c = TestClient(main.app, follow_redirects=False)
    c.cookies.set("session", "not-a-real-session")
    assert c.get("/contracts").status_code == 200


def test_signed_out_header_still_has_the_links_without_dev_mode(fake_db):
    text = TestClient(main.app, follow_redirects=False).get("/login").text
    assert (
        'href="/login">Log in</a>' in text
        and 'href="/request-access">Request access</a>' in text
    )
