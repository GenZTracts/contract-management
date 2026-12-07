"""Sign up, log in, sign out, and Admin approval of new accounts.

Plain HTML forms only (no JavaScript). Every POST checks a CSRF token.
"""

import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from app import security
from app.templating import CSRF_COOKIE, SESSION_COOKIE, cookie_secure, render
from db import auth_queries as aq

LANDING_PAGE = "/about"  # where people go first, and after logging in
router = APIRouter()
throttle = security.LoginThrottle()

SESSION_HOURS = 8
MIN_PASSWORD = 12
MAX_PASSWORD = 128
ROLES = ("Employee", "Department Head", "Legal", "Finance", "Admin")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


async def read_form(request: Request) -> dict[str, str]:
    """Parse a small urlencoded form body and check its CSRF token."""
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > 8192:
        raise HTTPException(status_code=413)
    body = await request.body()
    if len(body) > 8192:
        raise HTTPException(status_code=413)
    parsed = parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)
    form = {k: v[0] for k, v in parsed.items()}
    if not security.csrf_is_valid(
        request.cookies.get(CSRF_COOKIE), form.get("csrf_token")
    ):
        raise HTTPException(status_code=403, detail="Invalid or missing form token.")
    return form


def dev_login_skipped() -> bool:
    """Local development only: lets you open pages without logging in.

    Needs BOTH APP_ENV=development and DEV_SKIP_LOGIN=1, so it cannot switch on
    by accident in production. Nothing is read from or written to the database.
    """
    return (
        os.environ.get("APP_ENV") == "development"
        and os.environ.get("DEV_SKIP_LOGIN") == "1"
    )


DEV_USER = {
    "user_id": 0,
    "email": "dev@example.test",
    "display_name": "Dev",
    "is_dev": True,  # the header shows no name, role or sign-out for this user
    "role": "Admin",  # sees every department
    "is_active": True,
    "department_id": None,
    "department_name": None,
}


LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def client_host(request: Request) -> str:
    """The address the request came from. Tests replace this to act as another device."""
    return request.client.host if request.client else ""


def is_local(request: Request) -> bool:
    """True only for the computer the app runs on."""
    return client_host(request) in LOOPBACK_HOSTS


def demo_mode() -> bool:
    """Read-only demo for other devices on the same network.

    Needs BOTH APP_ENV=development and DEMO_READONLY=1. Visitors from other
    computers can only look at the made-up data; see lan_demo_guard in main.py.
    """
    return (
        os.environ.get("APP_ENV") == "development"
        and os.environ.get("DEMO_READONLY") == "1"
    )


DEMO_USER = {
    "user_id": 0,
    "email": "demo@example.test",
    "display_name": "Demo",
    "is_dev": True,
    "is_demo": True,
    "role": "Legal",  # sees every department, but has no admin rights
    "is_active": True,
    "department_id": None,
    "department_name": None,
}


# --- Local login for development: one account from .env, no database ----------

LOCAL_PREFIX = "local."  # marks a session that lives only in this process
_local_sessions: dict[str, datetime] = {}  # sha256(token) -> expiry (UTC)


def local_login_email() -> str:
    """The local account's email, or "" if the local login is switched off.

    Needs APP_ENV=development plus LOCAL_LOGIN_EMAIL and LOCAL_LOGIN_PASSWORD_HASH.
    Only the computer the app runs on can use it.
    """
    if os.environ.get("APP_ENV") != "development":
        return ""
    if not os.environ.get("LOCAL_LOGIN_PASSWORD_HASH"):
        return ""
    return os.environ.get("LOCAL_LOGIN_EMAIL", "").strip().lower()


def _local_user(request: Request, token: str) -> dict | None:
    email = local_login_email()
    expires = _local_sessions.get(security.hash_token(token))
    if not email or not is_local(request) or expires is None:
        return None
    if expires <= datetime.now(timezone.utc):
        return None
    return {
        "user_id": 0,
        "email": email,
        "display_name": "Demo Admin",
        "role": "Admin",
        "is_active": True,
        "department_id": None,
        "department_name": None,
    }


def current_user(request: Request) -> dict | None:
    """The signed-in user.

    - Other computers in demo mode are a read-only viewer (no cookies, no database).
    - On this computer a real login wins over the dev shortcut.
    - The dev shortcut never applies to another computer.
    """
    local = is_local(request)
    if demo_mode() and not local:
        return dict(DEMO_USER)
    token = request.cookies.get(SESSION_COOKIE)
    if token and token.startswith(LOCAL_PREFIX):
        user = _local_user(request, token)  # never asks the database
    else:
        user = aq.get_user_by_session(security.hash_token(token)) if token else None
    if user is None and local and dev_login_skipped():
        return dict(DEV_USER)
    return user


def is_signed_in(user: dict | None) -> bool:
    """True for a real user. The dev shortcut user does not count as signed in."""
    return user is not None and not user.get("is_dev")


def _client_key(request: Request, email: str) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{email}|{host}"


# --- Sign up --------------------------------------------------------------


@router.get("/signup")
def signup_form(request: Request):
    if is_signed_in(current_user(request)):
        return RedirectResponse(LANDING_PAGE, status_code=303)
    return render(
        request, "signup.html", {"departments": aq.list_departments(), "form": {}}
    )


@router.post("/signup")
async def signup(request: Request):
    form = await read_form(request)
    departments = aq.list_departments()
    email = form.get("email", "").strip().lower()
    name = form.get("display_name", "").strip()
    password = form.get("password", "")
    dept_ids = {str(d["department_id"]) for d in departments}

    errors = []
    if not _EMAIL.match(email) or len(email) > 255:
        errors.append("Enter a valid email address.")
    if not 1 <= len(name) <= 100:
        errors.append("Enter your name (up to 100 characters).")
    if form.get("department_id") not in dept_ids:
        errors.append("Choose your department.")
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        errors.append(
            f"Password must be {MIN_PASSWORD} to {MAX_PASSWORD} characters long."
        )
    elif password != form.get("password_confirm", ""):
        errors.append("The two passwords do not match.")
    if errors:
        shown = {
            "email": form.get("email", ""),
            "display_name": name,
            "department_id": form.get("department_id", ""),
        }
        return render(
            request,
            "signup.html",
            {"departments": departments, "form": shown, "errors": errors},
            status_code=400,
        )

    # Hash first so the response time is the same whether or not the email exists.
    password_hash = security.hash_password(password)
    if aq.get_user_by_email(email) is None:
        aq.create_user(email, name, password_hash, int(form["department_id"]))
    # Same page either way, so it does not reveal which emails are registered.
    return render(request, "signup_done.html")


# --- Log in / sign out ------------------------------------------------------


@router.get("/login")
def login_form(request: Request):
    if is_signed_in(current_user(request)):
        return RedirectResponse(LANDING_PAGE, status_code=303)
    return render(request, "login.html", {"email": ""})


def _signed_in_response(token: str) -> RedirectResponse:
    response = RedirectResponse(LANDING_PAGE, status_code=303)
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_HOURS * 3600,
        httponly=True,
        samesite="lax",
        secure=cookie_secure(),
        path="/",
    )
    return response


@router.post("/login")
async def login(request: Request):
    form = await read_form(request)
    email = form.get("email", "").strip().lower()
    password = form.get("password", "")
    key = _client_key(request, email)

    if throttle.blocked(key):
        return render(
            request,
            "login.html",
            {"email": email, "error": "Too many attempts. Try again in 15 minutes."},
            status_code=429,
        )

    if is_local(request) and email and email == local_login_email():
        if not security.verify_password(
            password, os.environ["LOCAL_LOGIN_PASSWORD_HASH"]
        ):
            throttle.record_failure(key)
            return render(
                request,
                "login.html",
                {"email": email, "error": "Invalid email or password."},
                status_code=401,
            )
        throttle.reset(key)
        token = LOCAL_PREFIX + secrets.token_urlsafe(32)
        _local_sessions[security.hash_token(token)] = datetime.now(
            timezone.utc
        ) + timedelta(hours=SESSION_HOURS)
        return _signed_in_response(token)

    user = aq.get_user_by_email(email)
    stored = (user or {}).get("password_hash") or security.dummy_hash()
    password_ok = security.verify_password(password, stored)
    if user is None or not user.get("password_hash") or not password_ok:
        throttle.record_failure(key)
        return render(
            request,
            "login.html",
            {"email": email, "error": "Invalid email or password."},
            status_code=401,
        )
    if not user["is_active"]:
        return render(
            request,
            "login.html",
            {
                "email": email,
                "error": "Your account is waiting for Admin approval.",
            },
            status_code=403,
        )

    throttle.reset(key)
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(
        hours=SESSION_HOURS
    )
    aq.create_session(user["user_id"], security.hash_token(token), expires)
    return _signed_in_response(token)


@router.post("/logout")
async def logout(request: Request):
    await read_form(request)
    token = request.cookies.get(SESSION_COOKIE)
    if token and token.startswith(LOCAL_PREFIX):
        _local_sessions.pop(security.hash_token(token), None)
    elif token:
        aq.delete_session(security.hash_token(token))
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


# --- Admin: approve new accounts -------------------------------------------


@router.get("/admin/users")
def pending_users(request: Request):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    if user["role"] != "Admin":
        raise HTTPException(status_code=403)
    return render(
        request,
        "admin_users.html",
        {"pending": aq.list_pending_users(), "roles": ROLES},
        user=user,
    )


@router.post("/admin/users/{user_id}/approve")
async def approve_user(request: Request, user_id: int):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    if user["role"] != "Admin":
        raise HTTPException(status_code=403)
    form = await read_form(request)
    role = form.get("role", "")
    if role not in ROLES:
        raise HTTPException(status_code=400, detail="Unknown role.")
    aq.approve_user(user_id, role)
    return RedirectResponse("/admin/users", status_code=303)
