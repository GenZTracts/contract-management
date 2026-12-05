from fastapi.testclient import TestClient

from app import main

client = TestClient(main.app, follow_redirects=False)


def test_contracts_opens_without_login_in_development_mode(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_SKIP_LOGIN", "1")
    r = client.get("/contracts")
    assert r.status_code == 200
    assert "Dev mode (login skipped)" in r.text
    assert "Showing: All departments" in r.text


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
