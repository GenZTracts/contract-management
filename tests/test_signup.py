from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main
from tests.conftest import PASSWORD
from tests.test_auth_flow import post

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
    r = send(client, role="User Admin")  # a smuggled role is ignored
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
