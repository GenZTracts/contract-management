"""Login, logout and "who is logged in" for every page.

Rules (see CLAUDE.md):
- The email is the login name: trimmed and lowercase, so case does not matter.
- The password is case sensitive and checked against an argon2 hash.
- Every failure shows the same message, so nobody can tell which emails exist.
- Inactive users cannot log in, and are logged out on their next click.
- A session ends after 30 minutes without a request.
- The user and role are read from the database on every request.
All SQL lives in db/queries.py.

Not yet: locking an account after 5 wrong passwords. It needs the columns from
migration 009, which has not been approved for the shared database yet.
"""

import hmac
import logging
import os
import secrets
import time

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import HTTPException, Request

from db import queries

log = logging.getLogger(__name__)

IDLE_TIMEOUT_SECONDS = 30 * 60
LOGIN_ERROR = "Email or password is incorrect."

_hasher = PasswordHasher()
# Checked when the email is unknown, so that case takes as long as a wrong password.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


class NotAuthenticated(Exception):
    """Raised by current_user; main.py turns it into a redirect to /login."""

    def __init__(self, reason: str | None = None):
        self.reason = reason


def now() -> float:
    """Seconds since the epoch. A function so tests can move the clock."""
    return time.time()


def normalize_email(email: str) -> str:
    return email.strip().lower()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def _password_matches(stored_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(stored_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def authenticate(email: str, password: str) -> int | None:
    """Return the user_id if the email and password are right, else None."""
    email = normalize_email(email)
    if not email or not password:
        return None
    user = queries.get_user_for_login(email)
    if user is None or user["password_hash"] is None:
        _password_matches(_DUMMY_HASH, password)
        return None
    if not user["is_active"]:
        return None
    if not _password_matches(user["password_hash"], password):
        return None
    return user["user_id"]


def start_session(request: Request, user_id: int) -> None:
    # A fresh session on login, so an old session cookie can never be reused.
    request.session.clear()
    request.session["user_id"] = user_id
    request.session["last_seen"] = now()


def end_session(request: Request) -> None:
    request.session.clear()


def csrf_token(request: Request) -> str:
    """The form token for this session, created on first use.

    Every POST form carries it in a hidden field, so another website cannot
    submit our forms on a user's behalf.
    """
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


def check_csrf(request: Request, submitted: str) -> None:
    expected = request.session.get("csrf", "")
    if not expected or not hmac.compare_digest(expected, submitted or ""):
        raise HTTPException(
            status_code=400, detail="The form expired. Please try again."
        )


def current_user(request: Request) -> dict:
    """FastAPI dependency for every page that needs a logged-in user."""
    user_id = request.session.get("user_id")
    if user_id is None:
        raise NotAuthenticated()
    last_seen = request.session.get("last_seen", 0)
    if now() - last_seen > IDLE_TIMEOUT_SECONDS:
        end_session(request)
        raise NotAuthenticated("expired")
    user = queries.get_active_user(user_id)
    if user is None:
        end_session(request)
        raise NotAuthenticated()
    request.session["last_seen"] = now()
    return user


def secret_key() -> str:
    key = os.environ.get("SECRET_KEY", "")
    if len(key) < 32:
        raise RuntimeError(
            "SECRET_KEY must be set to at least 32 random characters. See .env.example."
        )
    return key


def cookies_https_only() -> bool:
    """Session cookies need HTTPS everywhere except a developer's own machine."""
    return os.environ.get("APP_ENV") != "development"
