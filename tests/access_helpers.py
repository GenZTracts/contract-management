"""Small helpers for the User and Groups tests."""

from fastapi.testclient import TestClient

from app import main
from tests.conftest import PASSWORD_HASH

DEPT = {"cardiology": "1", "radiology": "2"}  # ids in the fake database


def new_client() -> TestClient:
    return TestClient(main.app, follow_redirects=False)


def login_as(fake_db, role, email=None, token=None, department=None, **extra):
    """A client signed in as a new user with this role. Returns (client, user_id)."""
    email = email or f"{role.replace(' ', '').lower()}@example.test"
    uid = fake_db.add_user(
        email,
        role=role,
        department=department,
        password_hash=PASSWORD_HASH,
        **extra,
    )
    token = token or f"token-{uid}"
    fake_db.start_session(uid, token)
    client = new_client()
    client.cookies.set("session", token)
    return client, uid


def csrf(client) -> str:
    """The form token. Any page sets the cookie; the token is the cookie's value."""
    if not client.cookies.get("csrf_token"):
        client.get("/")
    return client.cookies.get("csrf_token")


def send(client, path, data=None, token=None):
    body = dict(data or {})
    body["csrf_token"] = csrf(client) if token is None else token
    return client.post(path, data=body)
