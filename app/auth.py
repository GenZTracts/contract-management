"""Sign-in, sessions and request protection.

authenticate() is the only place credentials are checked. Hospital Active
Directory can replace it later without touching the routes.

The session holds only the user id and a CSRF token. The user is loaded from the
database on every request, so a deactivated user is signed out at once.
"""

import hmac
import logging
import secrets
from urllib.parse import quote, urlsplit

import pyodbc
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import HTTPException, Request

from app import config
from db import queries

log = logging.getLogger(__name__)

PUBLIC_PATHS = frozenset({"/login"})  # /static is a separate mount, outside the app routes
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

_hasher = PasswordHasher()
# Verified when the email is unknown, so the response takes about the same time.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


# --- Passwords ----------------------------------------------------------------


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def _verify(stored_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(stored_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def authenticate(email: str, password: str) -> dict | None:
    """The user if the email and password are right and the account is active, else None.

    Never says which of the two was wrong. Database errors are not caught here.
    """
    user = queries.get_user_for_login(email.strip())
    stored_hash = user["password_hash"] if user else None
    if not stored_hash:
        _verify(_DUMMY_HASH, password)
        return None
    if not _verify(stored_hash, password) or not user["is_active"]:
        return None
    return {k: v for k, v in user.items() if k != "password_hash"}


# --- Redirect targets ---------------------------------------------------------


def safe_next(value: str | None) -> str:
    """`value` if it is a local path, else "/". Blocks //host, /\\host and full URLs."""
    if not value or not value.startswith("/") or value.startswith(("//", "/\\")):
        return "/"
    if "\\" in value or any(ord(ch) < 32 or ch == "\x7f" for ch in value):
        return "/"
    parts = urlsplit(value)
    if parts.scheme or parts.netloc or parts.path.startswith("/login"):
        return "/"
    return value


# --- CSRF ---------------------------------------------------------------------


def csrf_token(request: Request) -> str:
    """The session's CSRF token, created on first use. Templates call this."""
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


async def _check_csrf(request: Request) -> None:
    expected = request.session.get("csrf")
    form = await request.form()
    given = form.get("csrf_token")
    if (
        not expected
        or not isinstance(given, str)
        or not hmac.compare_digest(expected.encode(), given.encode())
    ):
        raise HTTPException(status_code=403, detail="Invalid or missing CSRF token.")


# --- The guard ----------------------------------------------------------------


class NotAuthenticated(Exception):
    """Raised for a protected page with no signed-in user; handled as a redirect."""

    def __init__(self, next_url: str | None = None):
        self.next_url = next_url


def login_redirect_url(next_url: str | None) -> str:
    return f"/login?next={quote(next_url, safe='')}" if next_url else "/login"


def _load_user(request: Request) -> dict | None:
    user_id = request.session.get("user_id")
    if isinstance(user_id, int):
        user = queries.get_user_by_id(user_id)
        if user is not None:
            return user
    return _demo_auto_login(request)


def _demo_auto_login(request: Request) -> dict | None:
    """Development-only demo bypass: sign in as DEMO_AUTO_LOGIN with no password.

    Does nothing unless APP_ENV=development and DEMO_AUTO_LOGIN names an active user.
    """
    email = config.demo_auto_login_email()
    if email is None:
        return None
    user = queries.get_user_for_login(email)
    if user is None or not user["is_active"]:
        return None
    log.warning("DEMO_AUTO_LOGIN: signed in as %s without a password", email)
    request.session["user_id"] = user["user_id"]
    return {k: v for k, v in user.items() if k != "password_hash"}


async def guard(request: Request) -> None:
    """App-wide dependency: every route needs a signed-in user except PUBLIC_PATHS,
    and every POST needs a valid CSRF token. New routes are protected automatically."""
    public = request.url.path in PUBLIC_PATHS
    request.state.user = None
    try:
        request.state.user = _load_user(request)
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load the signed-in user")
        if not public:
            raise HTTPException(status_code=503, detail="Database unavailable")
    if request.state.user is None and not public:
        request.session.pop("user_id", None)
        target = request.url.path
        if request.url.query:
            target += "?" + request.url.query
        raise NotAuthenticated(target if request.method == "GET" else None)
    if request.method not in SAFE_METHODS:
        await _check_csrf(request)


def current_user(request: Request) -> dict:
    """The signed-in user. Use as a dependency in routes."""
    user = getattr(request.state, "user", None)
    if user is None:
        raise NotAuthenticated()
    return user
