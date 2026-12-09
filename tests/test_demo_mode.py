import pytest
from fastapi.testclient import TestClient

from app import auth, main

PHONE = "192.168.1.50"  # another device on the Wi-Fi


@pytest.fixture
def demo(monkeypatch, fake_db):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEMO_READONLY", "1")
    return fake_db


def visitor(monkeypatch, host=PHONE):
    monkeypatch.setattr(auth, "client_host", lambda request: host)
    return TestClient(main.app, follow_redirects=False)


# --- what visitors can see --------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/about",
        "/dashboard",
        "/contracts",
        "/contracts?status=expired&per_page=5",
        "/contracts/c01_equipment_lease_pinegrove",
        "/static/css/banking.css",
    ],
)
def test_visitors_can_view_the_pages(demo, monkeypatch, path):
    r = visitor(monkeypatch).get(path)
    assert r.status_code == 200


def test_the_address_still_lands_on_about(demo, monkeypatch):
    r = visitor(monkeypatch).get("/")
    assert r.status_code == 303 and r.headers["location"] == "/about"


def test_visitor_sees_every_department_labelled_as_a_read_only_demo(demo, monkeypatch):
    text = visitor(monkeypatch).get("/contracts").text
    assert "Showing: All departments" in text and "Read-only demo" in text
    for hidden in (
        "Manage users",
        "Sign out",
        'href="/login"',
        'href="/signup"',
        "Dev mode",
    ):
        assert hidden not in text


# --- what visitors cannot do ------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/login",
        "/signup",
        "/admin/users",
        "/health",
        "/logout",
        "/approvals",
        "/approvals/1/approve",
        "/nonexistent",
    ],
)
def test_everything_else_is_refused_for_visitors(demo, monkeypatch, path):
    r = visitor(monkeypatch).get(path)
    assert r.status_code == 403 and "read-only demo" in r.text.lower()


@pytest.mark.parametrize(
    "method,path",
    [
        ("post", "/login"),
        ("post", "/signup"),
        ("post", "/logout"),
        ("post", "/admin/users"),
        ("post", "/approvals/1/approve"),
        ("post", "/contracts"),
        ("put", "/contracts"),
        ("delete", "/contracts"),
        ("patch", "/about"),
        ("post", "/about"),
    ],
)
def test_visitors_cannot_send_anything(demo, monkeypatch, method, path):
    c = visitor(monkeypatch)
    r = c.request(method.upper(), path, data={"role": "Admin", "csrf_token": "x"})
    assert r.status_code == 403


def test_nothing_is_written_or_read_from_the_database(demo, monkeypatch):
    demo.add_user("pending@example.test", "Synthetic Pending", "hash", active=False)
    before = (dict(demo.users), dict(demo.sessions))
    c = visitor(monkeypatch)
    for path in (
        "/about",
        "/dashboard",
        "/contracts",
        "/admin/users",
        "/signup",
    ):
        c.get(path)
    c.post("/admin/users/1/approve", data={"role": "Admin"})
    assert (demo.users, demo.sessions) == before
    assert demo.users[1]["is_active"] is False  # the pending user was not approved


def test_a_visitor_cannot_pose_as_a_real_user(demo, monkeypatch):
    admin = demo.add_user("admin@example.test", "Real Admin", role="Admin")
    c = visitor(monkeypatch)
    c.cookies.set("session", demo.start_session(admin))  # even a valid session cookie
    assert c.get("/admin/users").status_code == 403
    assert "Real Admin" not in c.get("/contracts").text


def test_tricky_addresses_do_not_get_past_the_guard(demo, monkeypatch):
    c = visitor(monkeypatch)
    for path in (
        "/admin/users?next=/about",
        "//admin/users",
        "/about/../admin/users",
        "/ADMIN/users",
        "/admin%2Fusers",
    ):
        assert c.get(path).status_code in (403, 404), path
    assert "Approve" not in c.get("/admin/users?next=/contracts").text


# --- the laptop itself is unaffected ----------------------------------------


def test_the_laptop_keeps_full_access_in_demo_mode(demo, monkeypatch):
    monkeypatch.setenv("DEV_SKIP_LOGIN", "1")
    c = visitor(monkeypatch, "127.0.0.1")
    for host in ("127.0.0.1", "::1", "localhost"):
        monkeypatch.setattr(auth, "client_host", lambda request, h=host: h)
        assert c.get("/admin/users").status_code == 200
        assert c.get("/signup").status_code == 200
    text = c.get("/contracts").text
    assert "Read-only demo" not in text and "Manage users" in text


# --- the switch itself is safe ----------------------------------------------


def test_demo_mode_does_nothing_outside_development(monkeypatch, fake_db):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DEMO_READONLY", "1")
    c = visitor(monkeypatch)
    r = c.get("/contracts")
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert (
        c.get("/login").status_code == 200
    )  # the normal rules, not the demo's refusal


@pytest.mark.parametrize("value", ["0", "", "true", "yes", "2"])
def test_demo_mode_needs_exactly_one(monkeypatch, fake_db, value):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEMO_READONLY", value)
    assert visitor(monkeypatch).get("/contracts").status_code == 303


def test_skip_login_never_applies_to_another_computer(monkeypatch, fake_db):
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DEV_SKIP_LOGIN", "1")  # no demo flag at all
    c = visitor(monkeypatch)
    for path in ("/contracts", "/dashboard", "/admin/users"):
        r = c.get(path)
        assert r.status_code == 303 and r.headers["location"] == "/login"
