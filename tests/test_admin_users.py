import re

import pytest
from fastapi.testclient import TestClient

from app import main
from tests.conftest import PASSWORD


@pytest.fixture
def client():
    return TestClient(main.app, follow_redirects=False)


def sign_in_as(client, fake_db, role, department="Synthetic Cardiology"):
    uid = fake_db.add_user(
        f"{role.lower().replace(' ', '')}@example.test",
        role=role,
        department=department,
    )
    client.cookies.set("session", fake_db.start_session(uid))


def add(client, **fields):
    html = client.get("/access/users/new").text
    token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    return client.post("/access/users/new", data={"csrf_token": token, **fields})


NEW = {
    "email": "New.Person@Example.test",
    "password": PASSWORD,
    "role": "Supervisor",
    "dept_1": "1",
    "first_name": "Nora",
    "last_name": "Person",
}


def test_the_old_manage_users_address_goes_to_the_user_and_groups_screens(client, fake_db):
    r = client.get("/admin/users")
    assert r.status_code == 303 and r.headers["location"] == "/access/users"


def test_user_admin_can_add_a_user_with_a_name(client, fake_db):
    sign_in_as(client, fake_db, "User Admin", department=None)
    r = add(client, **NEW)
    assert r.status_code == 303
    made = fake_db.get_user_by_email("new.person@example.test")
    assert made["role"] == "Supervisor" and made["password_hash"] != PASSWORD


def test_the_same_email_cannot_be_added_twice(client, fake_db):
    sign_in_as(client, fake_db, "User Admin", department=None)
    assert add(client, **NEW).status_code == 303
    assert add(client, **NEW).status_code == 409


@pytest.mark.parametrize(
    "role", ["Supervisor", "Manager", "VP", "Contract Admin", "Legal", "Finance"]
)
def test_nobody_but_a_user_admin_may_use_the_users_page(client, fake_db, role):
    sign_in_as(client, fake_db, role)
    assert client.get("/access/users/new").status_code == 403


def test_signed_out_visitors_are_sent_to_log_in(client, fake_db):
    r = client.get("/access/users/new")
    assert r.status_code == 303 and r.headers["location"] == "/login"
