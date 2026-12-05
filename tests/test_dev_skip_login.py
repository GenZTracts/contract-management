from fastapi.testclient import TestClient

from app import main

client = TestClient(main.app, follow_redirects=False)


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
    assert 'href="/login"' not in r.text  # and it does not look signed out either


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
    fake_db.add_user("p@example.test", "Synthetic Pending", "x", active=False)
    r = client.get("/admin/users")
    assert r.status_code == 200
    assert "Synthetic Pending" in r.text and "Approve" in r.text
    assert "Dev mode" not in r.text and "Sign out" not in r.text
