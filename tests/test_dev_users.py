import pytest
from argon2 import PasswordHasher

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


def test_one_account_per_level_all_synthetic_and_lowercase():
    emails = [u[0] for u in create_dev_users.DEV_USERS]
    roles = [u[2] for u in create_dev_users.DEV_USERS]
    assert all(e.endswith("@example.test") and e == e.lower() for e in emails)
    assert sorted(roles) == sorted(["Employee", "Department Head", "VP", "Admin"])


def test_supervisor_and_manager_have_a_department_vp_and_admin_do_not():
    for _email, _name, role, department in create_dev_users.DEV_USERS:
        if role in ("Employee", "Department Head"):
            assert department is not None
        else:
            assert department is None


class FakeQueries:
    """Stand-in for db.queries with some accounts already in the table."""

    def __init__(self, existing=(), vp_migration_done=False):
        self.users = {email: "existing-hash" for email in existing}
        self.vp_migration_done = vp_migration_done

    def get_department_id_by_name(self, cursor, name):
        return {"Synthetic Cardiology": 1}.get(name)

    def migration_applied(self, cursor, filename):
        return self.vp_migration_done and filename == create_dev_users.VP_MIGRATION

    def insert_user_if_missing(self, cursor, email, name, role, dept_id, pw_hash):
        if email in self.users:
            return False
        self.users[email] = pw_hash
        return True


def test_creates_three_accounts_and_skips_vp_before_migration_009(monkeypatch):
    fake = FakeQueries()
    monkeypatch.setattr(create_dev_users, "queries", fake)
    result = create_dev_users.create_users(None, PASSWORD)
    assert sorted(result["created"]) == [
        "login.manager@example.test",
        "login.superadmin@example.test",
        "login.supervisor@example.test",
    ]
    assert result["skipped (needs 009)"] == ["login.vp@example.test"]
    assert "login.vp@example.test" not in fake.users


def test_creates_vp_once_migration_009_has_run(monkeypatch):
    fake = FakeQueries(vp_migration_done=True)
    monkeypatch.setattr(create_dev_users, "queries", fake)
    result = create_dev_users.create_users(None, PASSWORD)
    assert "login.vp@example.test" in result["created"]
    assert result["skipped (needs 009)"] == []


def test_existing_accounts_are_never_changed(monkeypatch):
    fake = FakeQueries(existing=["login.manager@example.test"])
    monkeypatch.setattr(create_dev_users, "queries", fake)
    result = create_dev_users.create_users(None, PASSWORD)
    assert result["already there"] == ["login.manager@example.test"]
    assert fake.users["login.manager@example.test"] == "existing-hash"


def test_running_twice_creates_nothing_new(monkeypatch):
    fake = FakeQueries()
    monkeypatch.setattr(create_dev_users, "queries", fake)
    create_dev_users.create_users(None, PASSWORD)
    second = create_dev_users.create_users(None, PASSWORD)
    assert second["created"] == []
    assert len(second["already there"]) == 3


def test_password_is_stored_only_as_an_argon2_hash(monkeypatch):
    fake = FakeQueries()
    monkeypatch.setattr(create_dev_users, "queries", fake)
    create_dev_users.create_users(None, PASSWORD)
    for pw_hash in fake.users.values():
        assert PASSWORD not in pw_hash
        assert PasswordHasher().verify(pw_hash, PASSWORD)


def test_missing_department_stops_with_a_helpful_message(monkeypatch):
    fake = FakeQueries()
    fake.get_department_id_by_name = lambda cursor, name: None
    monkeypatch.setattr(create_dev_users, "queries", fake)
    with pytest.raises(SystemExit, match="seed-dev"):
        create_dev_users.create_users(None, PASSWORD)
