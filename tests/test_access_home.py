"""Where a User admin lands, the header, and the shared page header."""

import pytest

from tests.access_helpers import login_as, new_client
from tests.conftest import PASSWORD, PASSWORD_HASH
from tests.test_auth_flow import post

NOT_ADMIN = ["Supervisor", "Manager", "VP", "Contract Admin", "Legal", "Finance"]


def test_a_user_admin_lands_on_the_users_page_after_login(fake_db):
    fake_db.add_user(
        "boss@example.test", role="User Admin", password_hash=PASSWORD_HASH
    )
    client = new_client()
    r = post(client, "/login", {"email": "boss@example.test", "password": PASSWORD})
    assert r.status_code == 303 and r.headers["location"] == "/access/users"


@pytest.mark.parametrize("role", NOT_ADMIN)
def test_everyone_else_still_lands_on_the_contracts_home(fake_db, role):
    fake_db.add_user(
        "pat@example.test", role=role, password_hash=PASSWORD_HASH, department=None
    )
    client = new_client()
    r = post(client, "/login", {"email": "pat@example.test", "password": PASSWORD})
    assert r.status_code == 303 and r.headers["location"] == "/"


def test_the_header_has_one_admin_link_and_the_logo_goes_to_users(fake_db):
    client, _ = login_as(fake_db, "User Admin", email="boss@example.test")
    text = client.get("/access/users").text
    assert "Manage users" not in text
    assert text.count(">User and Groups</a>") == 1
    assert 'class="app-logo" href="/access/users"' in text


@pytest.mark.parametrize("role", NOT_ADMIN)
def test_other_roles_logo_still_goes_to_the_contracts_home(fake_db, role):
    client, _ = login_as(fake_db, role)
    assert 'class="app-logo" href="/"' in client.get("/").text


@pytest.mark.parametrize(
    "path, heading",
    [
        ("/access/users", "Users"),
        ("/access/permissions", "Permissions"),
        ("/access/groups", "Groups"),
        ("/access/activity", "Activity"),
    ],
)
def test_each_page_has_a_compact_header_named_for_the_page(fake_db, path, heading):
    client, _ = login_as(fake_db, "User Admin", email="boss@example.test")
    text = client.get(path).text
    assert f'<header class="page-head">\n  <div>\n    <h1>{heading}</h1>' in text
    assert "page-hero" not in text  # the big banner is gone
    assert 'aria-label="User and Groups"' in text  # the section tabs stay


def test_the_old_admin_home_is_gone(fake_db):
    client, _ = login_as(fake_db, "User Admin", email="boss@example.test")
    assert client.get("/access").status_code == 404
