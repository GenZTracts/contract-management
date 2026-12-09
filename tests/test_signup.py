from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main
from tests.conftest import PASSWORD, PASSWORD_HASH
from tests.test_auth_flow import csrf, post

PAGE = "/signup"
FORM = {
    "email": "New.User@Example.test",
    "department_id": "1",
    "password": PASSWORD,
    "password_confirm": PASSWORD,
}
EMAIL = "new.user@example.test"


@pytest.fixture
def client():
    return TestClient(main.app, follow_redirects=False)


def send(client, **changes):
    return post(client, PAGE, {**FORM, **changes}, page=PAGE)


def sign_in_as(client, fake_db, role="Admin"):
    uid = fake_db.add_user("boss@example.test", role=role)
    client.cookies.set("session", fake_db.start_session(uid))


def decide(client, action, **data):
    return post(client, f"/admin/users/1/{action}", data, page="/admin/users")


def log_in():
    other = TestClient(main.app, follow_redirects=False)
    return post(other, "/login", {"email": EMAIL, "password": PASSWORD})


def test_page_has_the_fields_and_no_role_choice_or_javascript(client, fake_db):
    html = client.get(PAGE).text
    for name in ("email", "password", "password_confirm", "department_id"):
        assert f'name="{name}"' in html
    assert 'name="role"' not in html and "<script" not in html.lower()
    assert 'name="display_name"' not in html and 'name="reason"' not in html


def test_old_request_address_redirects(client, fake_db):
    r = client.get("/request-access")
    assert r.status_code == 303 and r.headers["location"] == PAGE


def test_development_seed_has_the_five_departments():
    seed = (Path(__file__).parent.parent / "db" / "seed_dev.sql").read_text()
    for name in ("Cardiology", "Emergency", "Laboratory", "Pharmacy", "Radiology"):
        assert f"VALUES (N'Synthetic {name}')" in seed


def test_request_is_saved_as_pending_without_creating_a_user(client, fake_db):
    r = send(client, role="Admin")  # a smuggled role is ignored
    assert r.status_code == 200
    message = "An admin will review your request and you can log in once you are approved"
    assert message in r.text
    saved = fake_db.requests[1]
    assert saved["email"] == EMAIL and saved["status"] == "Pending"
    assert saved["password_hash"].startswith("scrypt$") and "role" not in saved
    assert fake_db.users == {}


@pytest.mark.parametrize(
    "change",
    [
        {"email": "not-an-email"},
        {"email": "someone@elsewhere.test"},
        {"email": "someone@example.test.elsewhere.test"},
        {"department_id": "99"},
        {"department_id": ""},
        {"password": "short", "password_confirm": "short"},
        {"password_confirm": "something else entirely"},
    ],
)
def test_invalid_requests_are_rejected(client, fake_db, change):
    r = send(client, **change)
    assert r.status_code == 400 and fake_db.requests == {}
    assert PASSWORD not in r.text


def test_nothing_is_accepted_when_no_domain_is_configured(client, fake_db, monkeypatch):
    monkeypatch.delenv("ACCESS_EMAIL_DOMAINS")
    assert send(client).status_code == 400 and fake_db.requests == {}


def test_duplicates_look_identical_and_save_nothing(client, fake_db):
    first = send(client)
    again = send(client)
    fake_db.add_user("old@example.test", active=False)
    deactivated = send(client, email="old@example.test")
    assert first.text == again.text == deactivated.text
    assert len(fake_db.requests) == 1


def test_sixth_request_in_an_hour_is_blocked(client, fake_db):
    for n in range(5):
        assert send(client, email=f"u{n}@example.test").status_code == 200
    assert send(client, email="u9@example.test").status_code == 429
    assert len(fake_db.requests) == 5


def test_typos_do_not_count_toward_the_limit(client, fake_db):
    for _ in range(8):
        send(client, department_id="")
    assert send(client).status_code == 200


def test_request_needs_a_csrf_token(client, fake_db):
    assert client.post(PAGE, data=FORM).status_code == 403
    assert fake_db.requests == {}


def test_pending_requester_is_told_they_are_waiting(client, fake_db):
    send(client)
    r = log_in()
    assert r.status_code == 403 and "waiting for Admin approval" in r.text
    wrong = post(client, "/login", {"email": EMAIL, "password": "wrong" * 4})
    assert wrong.status_code == 401 and "Invalid email or password." in wrong.text
    assert fake_db.sessions == {}


def test_admin_approves_with_a_role_and_it_is_recorded(client, fake_db):
    send(client)
    sign_in_as(client, fake_db)
    page = client.get("/admin/users").text
    assert EMAIL in page and "Synthetic Cardiology" in page
    assert decide(client, "approve", role="Finance", note="").status_code == 303
    user = fake_db.get_user_by_email(EMAIL)
    assert user["role"] == "Finance" and user["is_active"]
    saved = fake_db.requests[1]
    assert saved["status"] == "Approved" and saved["password_hash"] is None
    assert saved["decided_by"] == "boss@example.test" and saved["decided_at"]
    assert "boss@example.test" in client.get("/admin/users").text
    assert log_in().status_code == 303


def test_deny_needs_a_reason_then_records_it(client, fake_db):
    send(client)
    sign_in_as(client, fake_db)
    assert decide(client, "deny", note="  ").status_code == 400
    assert fake_db.requests[1]["status"] == "Pending"
    assert decide(client, "deny", note="Not on this project").status_code == 303
    saved = fake_db.requests[1]
    assert saved["status"] == "Denied" and saved["password_hash"] is None
    assert saved["decision_note"] == "Not on this project"
    assert fake_db.get_user_by_email(EMAIL) is None
    assert log_in().status_code == 401


def test_denied_person_can_ask_again(client, fake_db):
    send(client)
    fake_db.deny_request(1, "boss@example.test", "Too early")
    send(client)
    assert [r["status"] for r in fake_db.requests.values()] == ["Denied", "Pending"]


def test_a_decided_request_cannot_be_decided_again(client, fake_db):
    send(client)
    sign_in_as(client, fake_db)
    decide(client, "deny", note="No")
    assert decide(client, "approve", role="Employee").status_code == 409
    assert decide(client, "deny", note="No").status_code == 409
    assert fake_db.get_user_by_email(EMAIL) is None


def test_unknown_role_is_refused(client, fake_db):
    send(client)
    sign_in_as(client, fake_db)
    assert decide(client, "approve", role="Superuser").status_code == 400
    assert fake_db.requests[1]["status"] == "Pending"


@pytest.mark.parametrize("role", ["Employee", "Department Head", "Legal", "Finance"])
def test_only_admins_can_see_or_decide(client, fake_db, role):
    send(client)
    sign_in_as(client, fake_db, role)
    assert client.get("/admin/users").status_code == 403
    token = csrf(client, "/contracts")
    for action in ("approve", "deny"):
        r = client.post(
            f"/admin/users/1/{action}",
            data={"role": "Admin", "note": "x", "csrf_token": token},
        )
        assert r.status_code == 403
    assert fake_db.requests[1]["status"] == "Pending"


def test_signed_out_visitors_cannot_decide(client, fake_db):
    fake_db.add_user("a@example.test", password_hash=PASSWORD_HASH)
    assert client.get("/admin/users").status_code == 303
    for action in ("approve", "deny"):
        assert client.post(f"/admin/users/1/{action}", data={}).status_code == 303
