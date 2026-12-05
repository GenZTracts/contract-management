import pytest

from app import auth
from scripts import create_dev_users
from tests.helpers import PASSWORD


class _Cursor:
    """Records calls. Stands in for a database cursor; nothing here touches SQL Server."""

    def __init__(self, existing_emails=()):
        self.existing = set(existing_emails)
        self.inserted, self.updated = [], []


@pytest.fixture
def fake_queries(monkeypatch):
    cursor = _Cursor()
    monkeypatch.setattr(
        create_dev_users.queries,
        "get_department_id_by_name",
        lambda c, name: {"Synthetic Cardiology": 1, "Synthetic Radiology": 2}.get(name),
    )
    monkeypatch.setattr(
        create_dev_users.queries,
        "get_user_id_by_email",
        lambda c, email: 99 if email in cursor.existing else None,
    )
    monkeypatch.setattr(
        create_dev_users.queries, "insert_user", lambda c, **kw: cursor.inserted.append(kw)
    )
    monkeypatch.setattr(
        create_dev_users.queries,
        "update_user",
        lambda c, user_id, **kw: cursor.updated.append((user_id, kw)),
    )
    return cursor


def test_one_user_per_role_with_departments_where_needed(fake_queries):
    created, updated = create_dev_users.create_users(fake_queries, PASSWORD)

    assert (created, updated) == (6, 0)
    roles = [u["role"] for u in fake_queries.inserted]
    assert {"Admin", "Legal", "Finance", "Department Head", "Employee"} <= set(roles)
    by_email = {u["email"]: u for u in fake_queries.inserted}
    assert all(email.endswith("@example.test") for email in by_email)
    assert "dev.admin@example.test" in by_email
    assert "seed.admin@example.test" not in by_email
    assert by_email["dev.admin@example.test"]["department_id"] is None
    assert by_email["dev.head@example.test"]["department_id"] == 1
    assert by_email["dev.employee@example.test"]["department_id"] == 1
    assert by_email["dev.employee.radiology@example.test"]["department_id"] == 2


def test_passwords_are_stored_as_argon2_hashes_never_plain(fake_queries):
    create_dev_users.create_users(fake_queries, PASSWORD)

    for user in fake_queries.inserted:
        assert user["password_hash"].startswith("$argon2")
        assert PASSWORD not in user["password_hash"]
        assert auth._verify(user["password_hash"], PASSWORD)
        assert PASSWORD not in repr({k: v for k, v in user.items() if k != "password_hash"})


def test_running_twice_updates_instead_of_duplicating(fake_queries):
    fake_queries.existing = {u[0] for u in create_dev_users.DEV_USERS}

    created, updated = create_dev_users.create_users(fake_queries, PASSWORD)

    assert (created, updated) == (0, 6)
    assert fake_queries.inserted == []
    assert all(user_id == 99 for user_id, _ in fake_queries.updated)


def test_missing_department_stops_with_a_clear_message(fake_queries, monkeypatch):
    monkeypatch.setattr(create_dev_users.queries, "get_department_id_by_name", lambda c, n: None)

    with pytest.raises(SystemExit, match="seed-dev"):
        create_dev_users.create_users(fake_queries, PASSWORD)


def test_refuses_unless_development(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DEV_USER_PASSWORD", PASSWORD)
    monkeypatch.setattr(
        create_dev_users, "get_connection", lambda: pytest.fail("must not connect")
    )

    with pytest.raises(SystemExit, match="APP_ENV"):
        create_dev_users.main()


def test_refuses_without_a_password(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("DEV_USER_PASSWORD", raising=False)
    monkeypatch.setattr(
        create_dev_users, "get_connection", lambda: pytest.fail("must not connect")
    )

    with pytest.raises(SystemExit, match="DEV_USER_PASSWORD"):
        create_dev_users.main()


def test_refuses_a_short_password(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_USER_PASSWORD", "short")
    monkeypatch.setattr(
        create_dev_users, "get_connection", lambda: pytest.fail("must not connect")
    )

    with pytest.raises(SystemExit, match="DEV_USER_PASSWORD"):
        create_dev_users.main()
