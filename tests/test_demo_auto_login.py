"""The DEMO_AUTO_LOGIN bypass works only in development and only for active users."""

import pytest
from fastapi.testclient import TestClient

from app import main
from tests.helpers import USERS, install_fake_users


@pytest.fixture
def client(monkeypatch):
    install_fake_users(monkeypatch)
    monkeypatch.setattr(main, "list_contracts", lambda user, category=None, **kw: [])
    return TestClient(main.app)


def test_development_with_demo_user_skips_login(monkeypatch, client):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEMO_AUTO_LOGIN", USERS["admin"]["email"])

    response = client.get("/contracts", follow_redirects=False)

    assert response.status_code == 200


@pytest.mark.parametrize("app_env", [None, "production", "Development", "test", ""])
def test_ignored_outside_development(monkeypatch, client, app_env):
    if app_env is None:
        monkeypatch.delenv("APP_ENV", raising=False)
    else:
        monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("DEMO_AUTO_LOGIN", USERS["admin"]["email"])

    response = client.get("/contracts", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")


@pytest.mark.parametrize("email", ["", "unknown@example.test", USERS["inactive"]["email"]])
def test_ignored_for_blank_unknown_or_inactive_user(monkeypatch, client, email):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEMO_AUTO_LOGIN", email)

    response = client.get("/contracts", follow_redirects=False)

    assert response.status_code == 303


def test_demo_user_keeps_their_own_visibility(monkeypatch, client):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEMO_AUTO_LOGIN", USERS["employee"]["email"])
    seen = []
    monkeypatch.setattr(
        main, "list_contracts", lambda user, category=None, **kw: seen.append(user) or []
    )

    client.get("/contracts")

    assert seen[0]["role"] == "Employee"
    assert "password_hash" not in seen[0]
