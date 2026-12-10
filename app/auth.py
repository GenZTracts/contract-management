"""Log in, sign out and user management (only a User Admin adds users).

Plain HTML forms only (no JavaScript). Every POST checks a CSRF token.
"""

import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from app import security
from app.templating import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    cookie_secure,
    render,
    templates,
)
from db import auth_queries as aq

LANDING_PAGE = "/"  # where people go after logging in
router = APIRouter()
throttle = security.LoginThrottle()

SESSION_HOURS = 8
MIN_PASSWORD = 12
MAX_PASSWORD = 128
# Role stored in the database -> name shown on screen.
ROLE_LABELS = {
    "Supervisor": "Supervisor",
    "Manager": "Manager",
    "VP": "VP",
    "Contract Admin": "Contract admin",
    "User Admin": "User admin",
    "Legal": "Legal",
    "Finance": "Finance",
}
# Roles tied to one department (a VP may have several). Other roles have none.
DEPARTMENT_ROLES = ("Supervisor", "Manager", "VP")
templates.env.globals["role_labels"] = ROLE_LABELS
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


def client_host(request: Request) -> str:
    """The address the request came from. Tests replace this to act as another device."""
    return request.client.host if request.client else ""


def current_user(request: Request) -> dict | None:
    """The signed-in user, or None. Every request asks the database, so a deactivated
    user is out on their next click. There is no shortcut around the login."""
    token = request.cookies.get(SESSION_COOKIE)
    return aq.get_user_by_session(security.hash_token(token)) if token else None


def is_signed_in(user: dict | None) -> bool:
    """True when someone is signed in."""
    return user is not None


def _client_key(request: Request, email: str) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{email}|{host}"


# --- Log in / sign out ------------------------------------------------------


def _text(form: dict[str, str], name: str) -> str:
    """A form field with line endings tidied and spaces trimmed (used by the user admin pages)."""
    return form.get(name, "").replace("\r\n", "\n").strip()


@router.get("/login")
def login_form(request: Request):
    if is_signed_in(current_user(request)):
        return RedirectResponse(LANDING_PAGE, status_code=303)
    return render(request, "login.html", {"email": ""})


def _signed_in_response(token: str, location: str = LANDING_PAGE) -> RedirectResponse:
    response = RedirectResponse(location, status_code=303)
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
                "error": "Your account is not active. Contact a user admin.",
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
    if token:
        aq.delete_session(security.hash_token(token))
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


# --- Admin ---------------------------------------------------------------


def _require_admin(user: dict) -> None:
    if user["role"] != "User Admin":
        raise HTTPException(status_code=403)


# --- Admin: users -------------------------------------------------------


def _users_page(
    request: Request, user: dict, errors: list[str] | None = None, status_code: int = 200
):
    return render(
        request,
        "admin_users.html",
        {
            "users": aq.list_users(),
            "departments": aq.list_departments(),
            "errors": errors,
        },
        user=user,
        status_code=status_code,
    )


def role_department_error(role: str, chosen: list) -> str | None:
    """The rule for how many departments a role needs, shared by every user form."""
    if role not in ROLE_LABELS:
        return "Choose a role."
    if role == "VP" and not chosen:
        return "Tick at least one department for a VP."
    if role in ("Supervisor", "Manager") and len(chosen) != 1:
        return "Tick exactly one department for this role."
    return None


def check_new_user(email: str, password: str, role: str, chosen: list) -> list[str]:
    errors = []
    if not _EMAIL.match(email) or len(email) > 255:
        errors.append("Enter a valid email address.")
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        errors.append(
            f"Password must be {MIN_PASSWORD} to {MAX_PASSWORD} characters long."
        )
    problem = role_department_error(role, chosen)
    if problem:
        errors.append(problem)
    return errors


@router.get("/admin/users")
def users(request: Request):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    _require_admin(user)
    return _users_page(request, user)


@router.post("/admin/users")
async def add_user(request: Request):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    _require_admin(user)
    form = await read_form(request)
    email = form.get("email", "").strip().lower()
    password = form.get("password", "")
    role = form.get("role", "")
    chosen = [
        d["department_id"]
        for d in aq.list_departments()
        if f"dept_{d['department_id']}" in form
    ]

    errors = check_new_user(email, password, role, chosen)
    if errors:
        return _users_page(request, user, errors, 400)

    if role not in DEPARTMENT_ROLES:
        chosen = []  # these roles are not tied to a department
    if not aq.create_user(
        email, role, chosen, security.hash_password(password), user["email"]
    ):
        return _users_page(
            request, user, ["That email already has an account."], 409
        )
    return RedirectResponse("/admin/users", status_code=303)

