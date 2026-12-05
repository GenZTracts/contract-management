import pytest

from app import auth, security
from tests.fake_auth_db import install

PASSWORD = "correct horse battery staple"
PASSWORD_HASH = security.hash_password(PASSWORD)  # hashed once; scrypt is slow


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-0123456789abcdef")
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    monkeypatch.delenv(
        "DEV_SKIP_LOGIN", raising=False
    )  # a developer's .env must not leak in
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setattr(auth, "throttle", security.LoginThrottle())


@pytest.fixture
def fake_db(monkeypatch):
    return install(monkeypatch)
