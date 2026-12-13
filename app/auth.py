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
from db import password_reset as pr

LANDING_PAGE = "/"  # where people go after logging in
ADMIN_LANDING_PAGE = "/access/users"  # a User admin sees no contracts, so they start here


def landing_page(user: dict | None) -> str:
    return ADMIN_LANDING_PAGE if user and user["role"] == "User Admin" else LANDING_PAGE
router = APIRouter()

LOCKED_MESSAGE = "Please contact the User Admin to reset your password."
DECLINED_MESSAGE = (
    "Your password reset request was declined. Please contact the User Admin."
)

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
# Departments: a Supervisor or Manager has exactly one, a VP one or more. A role from a
# core group that sees all departments, or gives no permissions, has none.
ONE_DEPARTMENT_ROLES = ("Supervisor", "Manager")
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


# --- Log in / sign out ------------------------------------------------------


def _text(form: dict[str, str], name: str) -> str:
    """A form field with line endings tidied and spaces trimmed (used by the user admin pages)."""
    return form.get(name, "").replace("\r\n", "\n").strip()


@router.get("/login")
def login_form(request: Request):
    signed_in = current_user(request)
    if is_signed_in(signed_in):
        return RedirectResponse(landing_page(signed_in), status_code=303)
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


def _login_error(request, email, message, status_code=401):
    return render(
        request, "login.html", {"email": email, "error": message}, status_code=status_code
    )


@router.post("/login")
async def login(request: Request):
    form = await read_form(request)
    email = form.get("email", "").strip().lower()
    password = form.get("password", "")

    user = aq.get_user_by_email(email)
    stored = (user or {}).get("password_hash") or security.dummy_hash()
    password_ok = security.verify_password(password, stored)
    if user is None or not user.get("password_hash"):
        # Unknown emails never lock or notify anyone, and look like a wrong password.
        return _login_error(request, email, "Invalid email or password.")
    if user.get("locked_at"):
        # Locked until a User Admin unlocks it, even if this password is right.
        return _login_error(request, email, LOCKED_MESSAGE, 403)
    if pr.consume_declined_notice(user["user_id"]):
        return _login_error(request, email, DECLINED_MESSAGE, 403)
    if not password_ok:
        if pr.record_failed_login(user["user_id"]):
            return _login_error(request, email, LOCKED_MESSAGE, 403)
        return _login_error(request, email, "Invalid email or password.")
    if not user["is_active"]:
        return _login_error(
            request,
            email,
            "Your account is not active. Contact a user admin.",
            403,
        )

    if user.get("failed_login_count"):
        pr.reset_failed_logins(user["user_id"])
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(
        hours=SESSION_HOURS
    )
    aq.create_session(user["user_id"], security.hash_token(token), expires)
    return _signed_in_response(token, landing_page(user))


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


def needs_departments(group: dict) -> bool:
    """A core group's members are tied to departments unless it gives all of them
    or gives no permissions at all."""
    return not group["all_departments"] and bool(group["permissions"])


def role_department_error(role: str, chosen: list, core: dict | None = None) -> str | None:
    """The rule for how many departments a role needs, shared by every user form.

    core maps each core group's name to the group (see access_queries.list_groups).
    """
    group = (core or {}).get(role)
    if group is None:
        return "Choose a role."
    if not needs_departments(group):
        return None
    if role in ONE_DEPARTMENT_ROLES and len(chosen) != 1:
        return "Tick exactly one department for this role."
    if not chosen:
        return "Tick at least one department for this role."
    return None


def check_new_user(
    email: str, password: str, role: str, chosen: list, core: dict | None = None
) -> list[str]:
    errors = []
    if not _EMAIL.match(email) or len(email) > 255:
        errors.append("Enter a valid email address.")
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        errors.append(
            f"Password must be {MIN_PASSWORD} to {MAX_PASSWORD} characters long."
        )
    problem = role_department_error(role, chosen, core)
    if problem:
        errors.append(problem)
    return errors


@router.get("/admin/users")
def users(request: Request):
    """The old Manage users page moved into the User and Groups screens (app/access.py)."""
    return RedirectResponse("/access/users", status_code=303)

