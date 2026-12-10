"""Sign up, log in, sign out, account approvals and user management.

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
from app.templating import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    cookie_secure,
    render,
    templates,
)
from db import auth_queries as aq
from db.queries import ACTIONS, CONTRACT_ADMIN_APPROVES, PERMISSIONS

LANDING_PAGE = "/"  # where people go after logging in
router = APIRouter()
throttle = security.LoginThrottle()
# Sign up is open to people who are not logged in: 5 an hour per computer.
request_throttle = security.LoginThrottle(max_failures=5, window_seconds=3600)

SESSION_HOURS = 8
MIN_PASSWORD = 12
MAX_PASSWORD = 128
MAX_TEXT = 500  # note on a decision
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


# --- Sign up ----------------------------------------------------------------


def allowed_domains() -> list[str]:
    """Email domains that may sign up, from ACCESS_EMAIL_DOMAINS.

    Comma separated. If it is not set, nobody can sign up.
    """
    raw = os.environ.get("ACCESS_EMAIL_DOMAINS", "")
    return [d.strip().lower().lstrip("@") for d in raw.split(",") if d.strip()]


def _text(form: dict[str, str], name: str) -> str:
    return form.get(name, "").replace("\r\n", "\n").strip()


def _signup_page(
    request: Request,
    departments: list[dict],
    form: dict,
    errors: list[str] | None = None,
    status_code: int = 200,
):
    return render(
        request,
        "signup.html",
        {
            "departments": departments,
            "form": form,
            "errors": errors,
            "domains": allowed_domains(),
        },
        status_code=status_code,
    )


@router.get("/request-access")
def old_request_address():
    return RedirectResponse("/signup", status_code=303)


@router.get("/signup")
def signup_form(request: Request):
    if is_signed_in(current_user(request)):
        return RedirectResponse(LANDING_PAGE, status_code=303)
    return _signup_page(request, aq.list_departments(), {})


@router.post("/signup")
async def signup(request: Request):
    form = await read_form(request)
    departments = aq.list_departments()
    email = form.get("email", "").strip().lower()
    password = form.get("password", "")
    dept_ids = {str(d["department_id"]) for d in departments}
    domains = allowed_domains()

    errors = []
    if not _EMAIL.match(email) or len(email) > 255:
        errors.append("Enter a valid email address.")
    elif email.rsplit("@", 1)[1] not in domains:
        errors.append("Use your hospital email address.")
    if form.get("department_id") not in dept_ids:
        errors.append("Choose your department.")
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        errors.append(
            f"Password must be {MIN_PASSWORD} to {MAX_PASSWORD} characters long."
        )
    elif password != form.get("password_confirm", ""):
        errors.append("The two passwords do not match.")

    shown = {
        "email": form.get("email", ""),
        "department_id": form.get("department_id", ""),
    }
    if errors:
        return _signup_page(request, departments, shown, errors, 400)

    key = client_host(request)
    if request_throttle.blocked(key):
        return _signup_page(
            request,
            departments,
            shown,
            ["Too many requests from this computer. Try again in an hour."],
            429,
        )
    request_throttle.record_failure(key)  # counts every request, not only failures

    # Hashed every time, and the same page is shown whether or not it was saved,
    # so neither reveals which emails already have an account or a request.
    aq.create_access_request(
        email,
        email[:100],  # the username doubles as the display name
        int(form["department_id"]),
        "",  # sign up does not ask for a reason
        security.hash_password(password),
    )
    return render(request, "signup_done.html")


# --- Log in / sign out ------------------------------------------------------


@router.get("/login")
def login_form(request: Request):
    if is_signed_in(current_user(request)):
        return RedirectResponse(LANDING_PAGE, status_code=303)
    return render(request, "login.html", {"email": ""})


def _status_page(request: Request, found: dict):
    """Where a request that is not approved stands, with any decline reason."""
    return render(
        request,
        "request_status.html",
        {
            "declined": found["status"] == "Denied",
            "reason": found["decision_note"],
        },
        status_code=403,
    )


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
    waiting = None
    if user is None:
        found = aq.get_latest_request(email)
        if found and found["status"] != "Approved" and found["password_hash"]:
            waiting = found
            stored = found["password_hash"]
    password_ok = security.verify_password(password, stored)
    if waiting is not None and password_ok:
        # Only someone who knows the password learns how the request is going.
        return _status_page(request, waiting)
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
    if aq.mark_notified(email):
        return _signed_in_response(token, LANDING_PAGE + "?approved=1")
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


# --- Admin: decide on account requests --------------------------------


def _require_admin(user: dict) -> None:
    if user["role"] != "User Admin":
        raise HTTPException(status_code=403)


def _approvals_page(
    request: Request, user: dict, error: str = "", status_code: int = 200
):
    return render(
        request,
        "approvals.html",
        {
            "pending": aq.list_pending_requests(),
            "decided": aq.list_decided_requests(),
            "departments": aq.list_departments(),
            "error": error,
        },
        user=user,
        status_code=status_code,
    )


@router.get("/approvals")
def approvals(request: Request):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    _require_admin(user)
    return _approvals_page(request, user)


@router.post("/approvals/{request_id}/approve")
async def approve(request: Request, request_id: int):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    _require_admin(user)
    form = await read_form(request)
    role = form.get("role", "")
    note = _text(form, "note")
    if role not in ROLE_LABELS:
        return _approvals_page(request, user, "Choose a role to approve.", 400)
    if len(note) > MAX_TEXT:
        return _approvals_page(request, user, "The note is too long.", 400)

    found = aq.get_request(request_id)
    extra = []
    if role == "VP" and found:  # a VP can cover more than the requested department
        extra = [
            d["department_id"]
            for d in aq.list_departments()
            if f"dept_{d['department_id']}" in form
            and d["department_id"] != found["department_id"]
        ]
    keep_department = role in DEPARTMENT_ROLES
    if not found or not aq.approve_request(
        request_id, role, keep_department, extra, user["email"], note
    ):
        return _approvals_page(
            request,
            user,
            "Not approved. The request was already decided, or that email "
            "already has an account.",
            409,
        )
    return RedirectResponse("/approvals", status_code=303)


@router.post("/approvals/{request_id}/decline")
async def decline(request: Request, request_id: int):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    _require_admin(user)
    form = await read_form(request)
    note = _text(form, "note")
    if not 1 <= len(note) <= MAX_TEXT:
        return _approvals_page(
            request,
            user,
            f"To decline a request, give a reason (up to {MAX_TEXT} characters).",
            400,
        )
    if not aq.deny_request(request_id, user["email"], note):
        return _approvals_page(request, user, "That request was already decided.", 409)
    return RedirectResponse("/approvals", status_code=303)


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

    errors = []
    if not _EMAIL.match(email) or len(email) > 255:
        errors.append("Enter a valid email address.")
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        errors.append(
            f"Password must be {MIN_PASSWORD} to {MAX_PASSWORD} characters long."
        )
    if role not in ROLE_LABELS:
        errors.append("Choose a role.")
    elif role == "VP" and not chosen:
        errors.append("Tick at least one department for a VP.")
    elif role in ("Supervisor", "Manager") and len(chosen) != 1:
        errors.append("Tick exactly one department for this role.")
    if errors:
        return _users_page(request, user, errors, 400)

    if role not in DEPARTMENT_ROLES:
        chosen = []  # these roles are not tied to a department
    if not aq.create_user(email, role, chosen, security.hash_password(password)):
        return _users_page(
            request, user, ["That email already has an account or a request."], 409
        )
    return RedirectResponse("/admin/users", status_code=303)


# --- Admin: the "User and Groups" tab -----------------------------------
# Three read-only sections. Adding people and deciding requests stay on
# /admin/users and /approvals.

ACCESS_SECTIONS = (
    ("users", "Users"),
    ("permissions", "Permissions"),
    ("groups", "Groups"),
)
# What each role sees. Written once here, shown on the Permissions section.
ROLE_SCOPE = {
    "Supervisor": "Contracts they uploaded",
    "Manager": "Their department",
    "VP": "Their departments",
    "Contract Admin": "Every contract",
    "User Admin": "No contracts",
    "Legal": "Every contract",
    "Finance": "Every contract",
}


def _permission_rows() -> list[dict]:
    rows = []
    for role, label in ROLE_LABELS.items():
        allowed = PERMISSIONS.get(role, frozenset())
        rows.append(
            {
                "label": label,
                "scope": ROLE_SCOPE[role],
                "actions": {a: a in allowed for a in ACTIONS},
                "approve_note": (
                    f"{CONTRACT_ADMIN_APPROVES[0]} only"
                    if role == "Contract Admin"
                    else ""
                ),
                "manages_users": role == "User Admin",
            }
        )
    return rows


def _group_rows(people: list[dict], departments: list[dict]) -> list[dict]:
    """One group per department, with the people who belong to it."""
    return [
        {
            "name": d["name"],
            "members": [
                p for p in people if d["name"] in (p.get("department_names") or [])
            ],
        }
        for d in departments
    ]


@router.get("/access")
def access_index():
    return RedirectResponse("/access/users", status_code=303)


@router.get("/access/{section}")
def access(request: Request, section: str):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    _require_admin(user)
    if section not in dict(ACCESS_SECTIONS):
        raise HTTPException(status_code=404)
    context = {"section": section, "sections": ACCESS_SECTIONS}
    if section in ("users", "groups"):
        people = aq.list_users()
        context["users"] = people
        if section == "groups":
            context["groups"] = _group_rows(people, aq.list_departments())
    else:
        context["permission_rows"] = _permission_rows()
        context["actions"] = ACTIONS
    return render(request, "access.html", context, user=user)
