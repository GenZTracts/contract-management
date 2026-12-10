"""Only an Admin approves or declines account requests."""

import pytest
from fastapi.testclient import TestClient

from app import main
from tests.conftest import PASSWORD, PASSWORD_HASH
from tests.test_auth_flow import post

EMAIL = "new.user@example.test"
CARDIO, RADIO = "Synthetic Cardiology", "Synthetic Radiology"
NOT_ADMIN = [
    "Supervisor",
    "Manager",
    "VP",
    "Legal",
    "Finance",
    "Biomed",
    "IT",
    "Facilities",
]


def new_client():
    return TestClient(main.app, follow_redirects=False)


def ask_for_account(department_id="1"):
    data = {
        "email": EMAIL,
        "password": PASSWORD,
        "password_confirm": PASSWORD,
        "department_id": department_id,
    }
    return post(new_client(), "/signup", data)


def signed_in(db, role, department=CARDIO, departments=None):
    email = f"u{len(db.users)}@example.test"
    uid = db.add_user(email, role=role, department=department, departments=departments)
    client = new_client()
    client.cookies.set("session", db.start_session(uid, token=email))
    return client


def decide(client, action="approve", note="", role="Supervisor", **extra):
    data = {"note": note, "role": role, **extra}
    return post(client, f"/approvals/1/{action}", data, page="/contracts")


def admin_client(db):
    return signed_in(db, "User Admin", None)


def log_in(password=PASSWORD):
    client = new_client()
    return client, post(client, "/login", {"email": EMAIL, "password": password})


def test_super_admin_approval_creates_the_account(fake_db):
    ask_for_account()
    assert decide(admin_client(fake_db)).status_code == 303
    user = fake_db.get_user_by_email(EMAIL)
    assert user["role"] == "Supervisor" and user["department_names"] == [CARDIO]
    assert fake_db.requests[1]["status"] == "Approved"
    assert fake_db.requests[1]["password_hash"] is None


def test_a_vp_can_be_given_more_departments(fake_db):
    ask_for_account()
    assert decide(admin_client(fake_db), role="VP", dept_2="1").status_code == 303
    assert fake_db.get_user_by_email(EMAIL)["department_names"] == [CARDIO, RADIO]


def test_extra_departments_are_ignored_for_other_roles(fake_db):
    ask_for_account()
    decide(admin_client(fake_db), role="Manager", dept_2="1")
    assert fake_db.get_user_by_email(EMAIL)["department_names"] == [CARDIO]


@pytest.mark.parametrize("role", NOT_ADMIN)
def test_nobody_else_can_see_or_decide(fake_db, role):
    ask_for_account()
    client = signed_in(fake_db, role)
    assert client.get("/approvals").status_code == 403
    assert "Account requests" not in client.get("/contracts").text
    assert decide(client).status_code == 403
    assert decide(client, "decline", "x").status_code == 403
    assert fake_db.requests[1]["status"] == "Pending"


def test_decline_needs_a_reason_and_the_requester_sees_it(fake_db):
    ask_for_account()
    admin = admin_client(fake_db)
    assert decide(admin, "decline").status_code == 400
    assert decide(admin, "decline", "Synthetic reason here").status_code == 303
    assert fake_db.get_user_by_email(EMAIL) is None
    _, r = log_in()
    assert r.status_code == 403 and "was declined" in r.text
    assert "Synthetic reason here" in r.text
    assert decide(admin).status_code == 409


def test_wrong_password_learns_nothing_about_a_declined_request(fake_db):
    ask_for_account()
    decide(admin_client(fake_db), "decline", "Private reason")
    _, r = log_in("wrong-password-123")
    assert r.status_code == 401 and "Private reason" not in r.text


def test_requester_is_told_waiting_then_approved_once(fake_db):
    ask_for_account()
    _, r = log_in()
    assert r.status_code == 403 and "waiting for approval" in r.text
    decide(admin_client(fake_db))
    client, first = log_in()
    assert first.headers["location"] == "/?approved=1"
    assert "request was approved" in client.get(first.headers["location"]).text
    _, second = log_in()
    assert second.headers["location"] == "/"


def test_unknown_role_is_refused(fake_db):
    ask_for_account()
    assert decide(admin_client(fake_db), role="Owner").status_code == 400
    assert fake_db.requests[1]["status"] == "Pending"


def test_signed_out_visitors_are_sent_to_log_in(fake_db):
    assert new_client().get("/approvals").status_code == 303
    assert new_client().get("/admin/users").status_code == 303
    assert new_client().post("/approvals/1/approve").status_code == 303


# --- Admin adds users ---------------------------------------------------


def add(client, role, *departments, email="staff@example.test", password=PASSWORD):
    data = {"email": email, "password": password, "role": role}
    data.update({f"dept_{d}": "1" for d in departments})
    return post(client, "/admin/users", data, page="/admin/users")


def test_super_admin_adds_a_vp_with_two_departments(fake_db):
    admin = signed_in(fake_db, "User Admin", None)
    assert add(admin, "VP", 1, 2).status_code == 303
    assert fake_db.get_user_by_email("staff@example.test")["department_names"] == [
        CARDIO,
        RADIO,
    ]


def test_legal_gets_no_department(fake_db):
    admin = signed_in(fake_db, "User Admin", None)
    assert add(admin, "Legal", 1).status_code == 303
    assert fake_db.get_user_by_email("staff@example.test")["department_names"] == []


@pytest.mark.parametrize(
    "role,departments",
    [
        ("VP", ()),
        ("Manager", ()),
        ("Supervisor", (1, 2)),
        ("Owner", (1,)),
        ("Biomed", ()),  # not an account role
    ],
)
def test_bad_role_or_department_choices_are_refused(fake_db, role, departments):
    admin = signed_in(fake_db, "User Admin", None)
    assert add(admin, role, *departments).status_code == 400
    assert fake_db.get_user_by_email("staff@example.test") is None


def test_cannot_add_over_a_pending_request(fake_db):
    ask_for_account()
    admin = signed_in(fake_db, "User Admin", None)
    assert add(admin, "Legal", email=EMAIL).status_code == 409


@pytest.mark.parametrize("role", ["Supervisor", "Manager", "VP", "IT"])
def test_only_super_admin_manages_users(fake_db, role):
    fake_db.add_user("a@example.test", password_hash=PASSWORD_HASH)
    client = signed_in(fake_db, role)
    assert client.get("/admin/users").status_code == 403
    r = post(client, "/admin/users", {"role": "User Admin"}, page="/contracts")
    assert r.status_code == 403


# --- the "User and Groups" tab ---------------------------------------------


def login_as(role, fake_db):
    uid = fake_db.add_user(
        f"{role.replace(' ', '').lower()}@example.test",
        role=role,
        department=None,
        password_hash=PASSWORD_HASH,
    )
    fake_db.start_session(uid)
    client = new_client()
    client.cookies.set("session", "test-session-token")
    return client


@pytest.mark.parametrize("section", ["users", "permissions", "groups"])
def test_user_admin_sees_each_section(fake_db, section):
    fake_db.add_user("sup@example.test", role="Supervisor")
    client = login_as("User Admin", fake_db)
    r = client.get(f"/access/{section}")
    assert r.status_code == 200
    assert "User and Groups" in r.text
    for label in ("Users", "Permissions", "Groups"):
        assert f">{label}</a>" in r.text


def test_sections_show_their_content(fake_db):
    fake_db.add_user("sup@example.test", role="Supervisor")
    client = login_as("User Admin", fake_db)
    assert "sup@example.test" in client.get("/access/users").text
    assert "Facilities only" in client.get("/access/permissions").text
    groups = client.get("/access/groups").text
    assert "Synthetic Cardiology" in groups and "sup@example.test" in groups


@pytest.mark.parametrize("role", NOT_ADMIN + ["Contract Admin"])
def test_everyone_else_gets_403(fake_db, role):
    client = login_as(role, fake_db)
    assert client.get("/access/users").status_code == 403


def test_logged_out_goes_to_login_and_bad_section_is_404(fake_db):
    assert new_client().get("/access/users").headers["location"] == "/login"
    assert login_as("User Admin", fake_db).get("/access/nothing").status_code == 404
    assert login_as("User Admin", fake_db).get("/access").headers["location"] == "/access/users"
