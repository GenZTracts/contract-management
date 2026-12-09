import pytest

from app import security
from scripts import create_dev_users

PASSWORD = "synthetic-dev-password-1"


def test_refuses_outside_development(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DEV_USER_PASSWORD", "long-enough-password-123")
    with pytest.raises(SystemExit, match="APP_ENV"):
        create_dev_users.check_environment()


def test_refuses_when_app_env_is_missing(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("DEV_USER_PASSWORD", "long-enough-password-123")
    with pytest.raises(SystemExit):
        create_dev_users.check_environment()


@pytest.mark.parametrize("password", ["", "short-pw"])
def test_refuses_missing_or_short_password(monkeypatch, password):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_USER_PASSWORD", password)
    with pytest.raises(SystemExit, match="DEV_USER_PASSWORD"):
        create_dev_users.check_environment()


def test_one_account_per_role_all_synthetic_and_lowercase():
    emails = [u[0] for u in create_dev_users.DEV_USERS]
    roles = [u[2] for u in create_dev_users.DEV_USERS]
    assert all(e.endswith("@example.test") and e == e.lower() for e in emails)
    assert sorted(roles) == sorted(
        ["Supervisor", "Manager", "VP", "Contract Admin", "User Admin", "Legal", "Finance"]
    )


def test_department_roles_have_a_department_the_others_do_not():
    for _email, _name, role, department in create_dev_users.DEV_USERS:
        if role in ("Supervisor", "Manager", "VP"):
            assert department is not None
        else:
            assert department is None


class FakeQueries:
    """Stand-in for db.queries with some accounts already in the table."""

    def __init__(self, existing=()):
        self.users = {email: "existing-hash" for email in existing}

    def get_department_id_by_name(self, cursor, name):
        return {"Synthetic Cardiology": 1, "Synthetic Radiology": 2}.get(name)

    def insert_user_if_missing(self, cursor, email, name, role, dept_id, pw_hash):
        if email in self.users:
            return False
        self.users[email] = pw_hash
        return True


def test_creates_every_role_once(monkeypatch):
    fake = FakeQueries()
    monkeypatch.setattr(create_dev_users, "queries", fake)
    result = create_dev_users.create_users(None, PASSWORD)
    assert len(result["created"]) == 7 and result["already there"] == []


def test_existing_accounts_are_never_changed(monkeypatch):
    fake = FakeQueries(existing=["dev.manager@example.test"])
    monkeypatch.setattr(create_dev_users, "queries", fake)
    result = create_dev_users.create_users(None, PASSWORD)
    assert result["already there"] == ["dev.manager@example.test"]
    assert fake.users["dev.manager@example.test"] == "existing-hash"


def test_running_twice_creates_nothing_new(monkeypatch):
    fake = FakeQueries()
    monkeypatch.setattr(create_dev_users, "queries", fake)
    create_dev_users.create_users(None, PASSWORD)
    second = create_dev_users.create_users(None, PASSWORD)
    assert second["created"] == []
    assert len(second["already there"]) == 7


def test_password_is_stored_only_as_an_argon2_hash(monkeypatch):
    fake = FakeQueries()
    monkeypatch.setattr(create_dev_users, "queries", fake)
    create_dev_users.create_users(None, PASSWORD)
    for pw_hash in fake.users.values():
        assert PASSWORD not in pw_hash
        assert security.verify_password(PASSWORD, pw_hash)


def test_missing_department_stops_with_a_helpful_message(monkeypatch):
    fake = FakeQueries()
    fake.get_department_id_by_name = lambda cursor, name: None
    monkeypatch.setattr(create_dev_users, "queries", fake)
    with pytest.raises(SystemExit, match="seed-dev"):
        create_dev_users.create_users(None, PASSWORD)
