import pytest

from app import security
from db import password_reset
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
    # The header's notification badge must never reach a real database in tests.
    monkeypatch.setattr(password_reset, "count_open_notifications", lambda: 0)


@pytest.fixture
def fake_db(monkeypatch):
    # The contract pages read the database; these tests are about signing in, so they get none.
    from app import main

    monkeypatch.setattr(main, "get_first_department", lambda: None)
    monkeypatch.setattr(main, "get_contracts", lambda user: [])
    return install(monkeypatch)
