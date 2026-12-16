"""Forgot password, one-time reset links, the lock after 3 wrong passwords, and the
User Admin's notifications. All against the in-memory fake database."""

import re

import pytest
from fastapi.testclient import TestClient

from app import main
from app.auth import DECLINED_MESSAGE, LOCKED_MESSAGE
from tests.access_helpers import login_as, send
from tests.conftest import PASSWORD, PASSWORD_HASH

WRONG = "not the right password"
NEW_PASSWORD = "a brand new password 123"


@pytest.fixture
def client():
    return TestClient(main.app, follow_redirects=False)


def anon(client, path, data=None):
    """POST as a signed-out visitor: read the form token from the login page first."""
    html = client.get("/login").text
    token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    return client.post(path, data={**(data or {}), "csrf_token": token})


def log_in(client, email, password):
    return anon(client, "/login", {"email": email, "password": password})


def person(fake_db, email="ann@example.test", **extra):
    return fake_db.add_user(email, password_hash=PASSWORD_HASH, **extra)


def fail(client, email="ann@example.test", times=1):
    return [log_in(client, email, WRONG) for _ in range(times)]


def link_from(response):
    return re.search(r'value="(http[^"]+/reset/[^"]+)"', response.text).group(1)


def path_of(link):
    return "/reset/" + link.rsplit("/reset/", 1)[1]


# --- the lock -------------------------------------------------------------------------------


def test_third_wrong_password_locks_the_account(client, fake_db):
    uid = person(fake_db)
    first, second, third = fail(client, times=3)
    assert first.status_code == second.status_code == 401
    assert "Invalid email or password." in first.text
    assert third.status_code == 403 and LOCKED_MESSAGE in third.text
    assert fake_db.users[uid]["locked_at"] is not None


def test_a_locked_account_is_refused_even_with_the_right_password(client, fake_db):
    person(fake_db)
    fail(client, times=3)
    r = log_in(client, "ann@example.test", PASSWORD)
    assert r.status_code == 403 and LOCKED_MESSAGE in r.text
    assert fake_db.sessions == {}


def test_a_good_password_resets_the_count(client, fake_db):
    uid = person(fake_db)
    fail(client, times=2)
    assert log_in(client, "ann@example.test", PASSWORD).status_code == 303
    assert fake_db.users[uid]["failed_login_count"] == 0
    client.cookies.clear()  # signed out again
    fail(client, times=2)  # 2 more is still not 3 in a row
    assert fake_db.users[uid]["locked_at"] is None


def test_an_unknown_email_never_locks_or_notifies(client, fake_db):
    person(fake_db)
    for _ in range(6):
        r = log_in(client, "nobody@example.test", WRONG)
        assert r.status_code == 401 and LOCKED_MESSAGE not in r.text
    assert fake_db.notifications == {}


def test_a_deactivated_account_is_not_locked_or_notified(client, fake_db):
    person(fake_db, active=False)
    fail(client, times=4)
    assert fake_db.notifications == {}


def test_one_notification_per_lock_not_per_attempt(client, fake_db):
    person(fake_db)
    fail(client, times=3)
    fail(client, times=4)  # already locked: no more notifications
    assert [n["kind"] for n in fake_db.notifications.values()] == ["AccountLocked"]


# --- notifications are for User Admins only ----------------------------------------------


@pytest.mark.parametrize(
    "role", ["Supervisor", "Manager", "VP", "Contract Admin", "Legal", "Finance"]
)
def test_only_a_user_admin_may_use_notifications(fake_db, role):
    other, _ = login_as(fake_db, role)
    uid = person(fake_db)
    fake_db.record_failed_login(uid)
    assert other.get("/admin/notifications").status_code == 403
    assert send(other, "/admin/notifications/1/unlock").status_code == 403
    assert send(other, "/admin/notifications/1/approve").status_code == 403
    assert send(other, "/admin/notifications/1/decline").status_code == 403


def test_signed_out_visitors_are_sent_to_log_in(client, fake_db):
    r = client.get("/admin/notifications")
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_the_admin_sees_a_lock_notification_and_the_header_count(client, fake_db):
    person(fake_db)
    fail(client, times=3)
    admin, _ = login_as(fake_db, "User Admin")
    page = admin.get("/admin/notifications").text
    assert (
        "Account locked after 3 wrong passwords" in page and "ann@example.test" in page
    )
    assert "Unlock and create reset link" in page
    assert 'href="/admin/notifications"' in admin.get("/").text


def test_unlock_clears_the_lock_and_shows_a_one_time_link(client, fake_db):
    uid = person(fake_db)
    fail(client, times=3)
    admin, _ = login_as(fake_db, "User Admin")
    r = send(admin, "/admin/notifications/1/unlock")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    link = link_from(r)
    assert fake_db.users[uid]["locked_at"] is None
    assert link not in admin.get("/admin/notifications").text  # never shown again
    # handled once only
    assert send(admin, "/admin/notifications/1/unlock").status_code == 409
    # the person sets a new password with the link and can sign in with it
    assert (
        anon(
            client,
            path_of(link),
            {"password": NEW_PASSWORD, "password_confirm": NEW_PASSWORD},
        ).status_code
        == 200
    )
    assert log_in(client, "ann@example.test", NEW_PASSWORD).status_code == 303


# --- forgot password --------------------------------------------------------------------------


def forgot(client, email, note=""):
    return anon(client, "/forgot", {"email": email, "note": note})


def test_forgot_page_is_open_and_login_links_to_it(client, fake_db):
    assert client.get("/forgot").status_code == 200
    assert 'href="/forgot"' in client.get("/login").text


def test_forgot_creates_one_request_and_notifies(client, fake_db):
    person(fake_db)
    r = forgot(client, "Ann@Example.test", "It is really me, Ann in Cardiology")
    assert r.status_code == 200 and "a User Admin has been notified" in r.text
    forgot(client, "ann@example.test")  # asking again does not pile up
    assert [n["kind"] for n in fake_db.notifications.values()] == ["PasswordRequest"]
    admin, _ = login_as(fake_db, "User Admin")
    page = admin.get("/admin/notifications").text
    assert "Forgot password request" in page and "really me" in page


def test_forgot_looks_the_same_for_unknown_and_deactivated_emails(client, fake_db):
    person(fake_db)
    person(fake_db, "gone@example.test", active=False)
    known = forgot(client, "ann@example.test")
    unknown = forgot(client, "nobody@example.test")
    gone = forgot(client, "gone@example.test")
    assert known.status_code == unknown.status_code == gone.status_code == 200
    assert known.text == unknown.text == gone.text
    assert len(fake_db.notifications) == 1  # only the real, active account


def test_forgot_checks_the_email_and_the_note_length(client, fake_db):
    assert forgot(client, "not-an-email").status_code == 400
    assert forgot(client, "ann@example.test", "x" * 501).status_code == 400
    assert forgot(client, "ann@example.test", "x" * 500).status_code == 200


def test_forgot_needs_a_form_token(client, fake_db):
    r = client.post("/forgot", data={"email": "ann@example.test"})
    assert r.status_code == 403


def test_approve_gives_a_link_that_works_once(client, fake_db):
    uid = person(fake_db)
    forgot(client, "ann@example.test")
    admin, _ = login_as(fake_db, "User Admin")
    r = send(admin, "/admin/notifications/1/approve")
    link = link_from(r)
    assert fake_db.requests[1]["status"] == "Approved"
    form = client.get(path_of(link))
    assert form.status_code == 200 and "Set a new password" in form.text
    body = {"password": NEW_PASSWORD, "password_confirm": NEW_PASSWORD}
    assert "Password changed" in anon(client, path_of(link), body).text
    assert fake_db.users[uid]["password_hash"] != PASSWORD_HASH
    assert client.get(path_of(link)).status_code == 404  # used
    assert anon(client, path_of(link), body).status_code == 404


def test_the_link_expires_after_24_hours(client, fake_db):
    person(fake_db)
    forgot(client, "ann@example.test")
    admin, _ = login_as(fake_db, "User Admin")
    link = link_from(send(admin, "/admin/notifications/1/approve"))
    fake_db.advance(hours=23)
    assert client.get(path_of(link)).status_code == 200
    fake_db.advance(hours=2)
    assert client.get(path_of(link)).status_code == 404


def test_a_made_up_link_is_not_valid(client, fake_db):
    assert client.get("/reset/not-a-real-token").status_code == 404
    r = anon(
        client,
        "/reset/not-a-real-token",
        {"password": NEW_PASSWORD, "password_confirm": NEW_PASSWORD},
    )
    assert r.status_code == 404


def test_the_new_password_is_checked_and_the_link_survives_a_typo(client, fake_db):
    person(fake_db)
    forgot(client, "ann@example.test")
    admin, _ = login_as(fake_db, "User Admin")
    link = link_from(send(admin, "/admin/notifications/1/approve"))
    short = anon(
        client, path_of(link), {"password": "short", "password_confirm": "short"}
    )
    assert short.status_code == 400
    mismatch = anon(
        client,
        path_of(link),
        {"password": NEW_PASSWORD, "password_confirm": NEW_PASSWORD + "x"},
    )
    assert mismatch.status_code == 400 and "do not match" in mismatch.text
    assert client.get(path_of(link)).status_code == 200  # still usable


def test_reset_signs_the_person_out_everywhere_and_clears_a_lock(client, fake_db):
    uid = person(fake_db)
    fake_db.start_session(uid, "old-session")
    fail(client, times=3)
    admin, _ = login_as(fake_db, "User Admin")
    link = link_from(send(admin, "/admin/notifications/1/unlock"))
    fake_db.start_session(uid, "another-session")
    anon(
        client,
        path_of(link),
        {"password": NEW_PASSWORD, "password_confirm": NEW_PASSWORD},
    )
    assert all(e[0] != uid for e in fake_db.sessions.values())
    assert fake_db.users[uid]["locked_at"] is None


def test_a_deactivated_person_cannot_use_a_link(client, fake_db):
    uid = person(fake_db)
    forgot(client, "ann@example.test")
    admin, _ = login_as(fake_db, "User Admin")
    link = link_from(send(admin, "/admin/notifications/1/approve"))
    fake_db.users[uid]["is_active"] = False
    assert client.get(path_of(link)).status_code == 404


def test_decline_is_recorded_and_the_person_is_told_once(client, fake_db):
    ann = person(fake_db)
    forgot(client, "ann@example.test")
    admin, _ = login_as(fake_db, "User Admin")
    assert send(admin, "/admin/notifications/1/decline").status_code == 303
    assert fake_db.requests[1]["status"] == "Declined"
    assert send(admin, "/admin/notifications/1/decline").status_code == 409
    first = log_in(client, "ann@example.test", PASSWORD)
    assert first.status_code == 403 and DECLINED_MESSAGE in first.text
    assert all(e[0] != ann for e in fake_db.sessions.values())  # not signed in
    second = log_in(client, "ann@example.test", PASSWORD)
    assert second.status_code == 303  # the message is shown once


def test_decisions_are_written_to_the_activity_log(client, fake_db):
    person(fake_db)
    forgot(client, "ann@example.test")
    fail(client, times=3)
    admin, _ = login_as(fake_db, "User Admin")
    send(admin, "/admin/notifications/1/decline")
    send(admin, "/admin/notifications/2/unlock")
    actions = [a["action"] for a in fake_db.audit]
    assert actions == ["password.decline", "user.unlock"]


def test_every_post_needs_a_form_token(client, fake_db):
    person(fake_db)
    forgot(client, "ann@example.test")
    admin, _ = login_as(fake_db, "User Admin")
    for action in ("approve", "decline", "unlock"):
        r = admin.post(f"/admin/notifications/1/{action}", data={"csrf_token": "x"})
        assert r.status_code == 403
    assert fake_db.requests[1]["status"] == "Pending"


@pytest.mark.parametrize(
    "setting, start",
    [
        ("https://contracts.example.test/", "https://contracts.example.test/reset/"),
        ("", "http://testserver/reset/"),
        ("javascript:alert(1)", "http://testserver/reset/"),
    ],
)
def test_reset_links_use_the_shared_address_when_set(
    client, fake_db, monkeypatch, setting, start
):
    monkeypatch.setenv("APP_BASE_URL", setting)
    person(fake_db)
    forgot(client, "ann@example.test")
    admin, _ = login_as(fake_db, "User Admin")
    assert link_from(send(admin, "/admin/notifications/1/approve")).startswith(start)
