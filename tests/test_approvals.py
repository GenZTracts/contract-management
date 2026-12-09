"""The approval chain: Manager, VP, then Biomed, IT, Facilities and Finance."""

import pytest
from fastapi.testclient import TestClient

from app import main
from db.queries import visible_departments
from tests.conftest import PASSWORD, PASSWORD_HASH
from tests.test_auth_flow import post

EMAIL = "new.user@example.test"
CARDIO, RADIO = "Synthetic Cardiology", "Synthetic Radiology"
FINAL = ["Biomed", "IT", "Facilities", "Finance"]
ROLE = {"Manager": "Department Head", "VP": "VP", **{s: s for s in FINAL}}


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


def decide(client, action="approve", note=""):
    return post(client, f"/approvals/1/{action}", {"note": note}, page="/contracts")


def approve_as(db, *steps):
    for step in steps:
        assert decide(signed_in(db, ROLE[step])).status_code == 303, step


def log_in(password=PASSWORD):
    client = new_client()
    return client, post(client, "/login", {"email": EMAIL, "password": password})


@pytest.mark.parametrize("final_order", [FINAL, FINAL[::-1]])
def test_account_exists_only_after_every_step(fake_db, final_order):
    ask_for_account()
    for step in ["Manager", "VP", *final_order]:
        assert fake_db.get_user_by_email(EMAIL) is None
        approve_as(fake_db, step)
    user = fake_db.get_user_by_email(EMAIL)
    assert user["role"] == "Employee" and user["department_name"] == CARDIO
    assert fake_db.requests[1]["status"] == "Approved"
    assert fake_db.requests[1]["password_hash"] is None


@pytest.mark.parametrize("step", ["VP", *FINAL])
def test_nobody_can_decide_before_the_manager(fake_db, step):
    ask_for_account()
    assert decide(signed_in(fake_db, ROLE[step])).status_code == 409
    assert fake_db.requests[1]["approvals"] == []


@pytest.mark.parametrize("step", FINAL)
def test_final_teams_wait_for_the_vp(fake_db, step):
    ask_for_account()
    approve_as(fake_db, "Manager")
    assert decide(signed_in(fake_db, ROLE[step])).status_code == 409


def test_a_step_cannot_be_decided_twice(fake_db):
    ask_for_account()
    approve_as(fake_db, "Manager", "VP", "IT")
    assert decide(signed_in(fake_db, "IT")).status_code == 409
    assert len(fake_db.requests[1]["approvals"]) == 3


@pytest.mark.parametrize("steps_before", range(6))
def test_a_decline_at_any_step_ends_it_and_tells_the_requester(fake_db, steps_before):
    chain = ["Manager", "VP", *FINAL]
    ask_for_account()
    approve_as(fake_db, *chain[:steps_before])
    step = chain[steps_before]
    reviewer = signed_in(fake_db, ROLE[step])
    assert decide(reviewer, "decline", "Synthetic reason here").status_code == 303
    assert fake_db.requests[1]["status"] == "Denied"
    assert fake_db.get_user_by_email(EMAIL) is None
    _, r = log_in()
    assert r.status_code == 403 and "was declined" in r.text
    assert f"{step} step" in r.text and "Synthetic reason here" in r.text
    later = signed_in(fake_db, "Finance")
    assert decide(later).status_code == 409


def test_decline_needs_a_reason(fake_db):
    ask_for_account()
    assert decide(signed_in(fake_db, "Department Head"), "decline").status_code == 400
    assert fake_db.requests[1]["status"] == "Pending"


def test_wrong_password_learns_nothing_about_a_declined_request(fake_db):
    ask_for_account()
    decide(signed_in(fake_db, "Department Head"), "decline", "Private reason")
    _, r = log_in("wrong-password-123")
    assert r.status_code == 401 and "Private reason" not in r.text


def test_requester_sees_progress_then_one_approval_notice(fake_db):
    ask_for_account()
    approve_as(fake_db, "Manager")
    _, r = log_in()
    assert "Manager: Approved" in r.text and "VP: Waiting" in r.text
    approve_as(fake_db, "VP", *FINAL)
    client, first = log_in()
    assert first.headers["location"] == "/about?approved=1"
    assert "request was approved" in client.get(first.headers["location"]).text
    _, second = log_in()
    assert second.headers["location"] == "/about"


@pytest.mark.parametrize("role", ["Department Head", "VP"])
def test_managers_and_vps_cannot_see_or_decide_other_departments(fake_db, role):
    ask_for_account("2")  # Radiology
    if role == "VP":
        manager = signed_in(fake_db, "Department Head", RADIO)
        assert decide(manager).status_code == 303
    before = len(fake_db.requests[1]["approvals"])
    outsider = signed_in(fake_db, role, CARDIO)
    assert EMAIL not in outsider.get("/approvals").text
    assert decide(outsider).status_code == 409
    assert decide(outsider, "decline", "x").status_code == 409
    assert len(fake_db.requests[1]["approvals"]) == before


def test_a_vp_covers_every_assigned_department(fake_db):
    ask_for_account("2")
    assert decide(signed_in(fake_db, "Department Head", RADIO)).status_code == 303
    vp = signed_in(fake_db, "VP", CARDIO, departments=[CARDIO, RADIO])
    assert EMAIL in vp.get("/approvals").text
    assert decide(vp).status_code == 303


def test_vp_sees_contracts_of_all_assigned_departments_only():
    user = {"role": "VP", "department_name": CARDIO, "department_names": [CARDIO, RADIO]}
    assert visible_departments(user) == [CARDIO, RADIO]


def test_super_admin_sees_all_requests_but_cannot_decide(fake_db):
    ask_for_account()
    admin = signed_in(fake_db, "Admin", None)
    page = admin.get("/approvals").text
    assert EMAIL in page and "/approve" not in page
    assert decide(admin).status_code == 403


@pytest.mark.parametrize("role", ["Employee", "Legal"])
def test_other_roles_have_no_approval_access(fake_db, role):
    ask_for_account()
    client = signed_in(fake_db, role)
    assert client.get("/approvals").status_code == 403
    assert decide(client).status_code == 403


def test_signed_out_visitors_are_sent_to_log_in(fake_db):
    assert new_client().get("/approvals").status_code == 303
    assert new_client().get("/admin/users").status_code == 303
    assert new_client().post("/approvals/1/approve").status_code == 303


# --- Super Admin adds users ---------------------------------------------------


def add(client, role, *departments, email="staff@example.test", password=PASSWORD):
    data = {"email": email, "password": password, "role": role}
    data.update({f"dept_{d}": "1" for d in departments})
    return post(client, "/admin/users", data, page="/admin/users")


def test_super_admin_adds_a_vp_with_two_departments(fake_db):
    admin = signed_in(fake_db, "Admin", None)
    assert add(admin, "VP", 1, 2).status_code == 303
    assert fake_db.get_user_by_email("staff@example.test")["department_names"] == [
        CARDIO,
        RADIO,
    ]


def test_reviewer_teams_get_no_department(fake_db):
    admin = signed_in(fake_db, "Admin", None)
    assert add(admin, "Biomed", 1).status_code == 303
    assert fake_db.get_user_by_email("staff@example.test")["department_names"] == []


@pytest.mark.parametrize(
    "role,departments",
    [("VP", ()), ("Department Head", ()), ("Employee", (1, 2)), ("Owner", (1,))],
)
def test_bad_role_or_department_choices_are_refused(fake_db, role, departments):
    admin = signed_in(fake_db, "Admin", None)
    assert add(admin, role, *departments).status_code == 400
    assert fake_db.get_user_by_email("staff@example.test") is None


def test_cannot_add_over_a_pending_request(fake_db):
    ask_for_account()
    admin = signed_in(fake_db, "Admin", None)
    assert add(admin, "IT", email=EMAIL).status_code == 409


@pytest.mark.parametrize("role", ["Employee", "Department Head", "VP", "IT"])
def test_only_super_admin_manages_users(fake_db, role):
    fake_db.add_user("a@example.test", password_hash=PASSWORD_HASH)
    client = signed_in(fake_db, role)
    assert client.get("/admin/users").status_code == 403
    r = post(client, "/admin/users", {"role": "Admin"}, page="/contracts")
    assert r.status_code == 403
