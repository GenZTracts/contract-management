import pytest

from app import auth, security
from tests.fake_auth_db import install
from tests.fake_contracts_db import FakeContractsDB

PASSWORD = "correct horse battery staple"
PASSWORD_HASH = security.hash_password(PASSWORD)  # hashed once; scrypt is slow


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-0123456789abcdef")
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    monkeypatch.setattr(auth, "throttle", security.LoginThrottle())


@pytest.fixture
def fake_db(monkeypatch):
    return install(monkeypatch)


@pytest.fixture(autouse=True)
def contracts_db(monkeypatch):
    """An empty in-memory contracts database for every test, so no test can reach
    a real SQL Server. Tests that need contracts add rows to it."""
    db = FakeContractsDB()
    monkeypatch.setattr("db.queries.get_connection", lambda: db)
    return db
