"""Sign up, log in, sign out, and Superadmin approval of new accounts.

Plain HTML forms only (no JavaScript). Every POST checks a CSRF token.
"""

import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from app import security
from app.templating import CSRF_COOKIE, SESSION_COOKIE, cookie_secure, render
from db import auth_queries as aq
from db.queries import ROLES, SUPERADMIN, VICE_PRESIDENT

router = APIRouter()
throttle = security.LoginThrottle()

SESSION_HOURS = 8
MIN_PASSWORD = 12
MAX_PASSWORD = 128
# Messages the approval page can show, chosen by a fixed code in the address
# (so a crafted link cannot put its own text on the page).
APPROVAL_ERRORS = {
    "vp_departments": "Choose at least one department for a Vice President."
}
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


async def read_form_lists(request: Request) -> dict[str, list[str]]:
    """Parse a small urlencoded form body (every value as a list) and check its
    CSRF token. Use this for fields that can be sent more than once."""
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > 8192:
        raise HTTPException(status_code=413)
    body = await request.body()
    if len(body) > 8192:
        raise HTTPException(status_code=413)
    parsed = parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)
    token = parsed.get("csrf_token", [None])[0]
    if not security.csrf_is_valid(request.cookies.get(CSRF_COOKIE), token):
        raise HTTPException(status_code=403, detail="Invalid or missing form token.")
    return parsed


async def read_form(request: Request) -> dict[str, str]:
    """Parse a small urlencoded form body and check its CSRF token."""
    return {k: v[0] for k, v in (await read_form_lists(request)).items()}


def current_user(request: Request) -> dict | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    return aq.get_user_by_session(security.hash_token(token))


def _client_key(request: Request, email: str) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{email}|{host}"


# --- Sign up --------------------------------------------------------------


@router.get("/signup")
def signup_form(request: Request):
    if current_user(request):
        return RedirectResponse("/dashboard", status_code=303)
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
    if current_user(request):
        return RedirectResponse("/dashboard", status_code=303)
    return render(request, "login.html", {"email": ""})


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
                "error": "Your account is waiting for Superadmin approval.",
            },
            status_code=403,
        )

    throttle.reset(key)
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(
        hours=SESSION_HOURS
    )
    aq.create_session(user["user_id"], security.hash_token(token), expires)
    response = RedirectResponse("/dashboard", status_code=303)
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


@router.post("/logout")
async def logout(request: Request):
    await read_form(request)
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        aq.delete_session(security.hash_token(token))
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


# --- Superadmin: approve new accounts -------------------------------------------


@router.get("/admin/users")
def pending_users(request: Request):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    if user["role"] != SUPERADMIN:
        raise HTTPException(status_code=403)
    return render(
        request,
        "admin_users.html",
        {
            "pending": aq.list_pending_users(),
            "roles": ROLES,
            "departments": aq.list_departments(),
            "vice_president": VICE_PRESIDENT,
            "error": APPROVAL_ERRORS.get(request.query_params.get("error", "")),
        },
        user=user,
    )


@router.post("/admin/users/{user_id}/approve")
async def approve_user(request: Request, user_id: int):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    if user["role"] != SUPERADMIN:
        raise HTTPException(status_code=403)
    form = await read_form_lists(request)
    role = form.get("role", [""])[0]
    if role not in ROLES:
        raise HTTPException(status_code=400, detail="Unknown role.")
    department_ids = ()
    if role == VICE_PRESIDENT:
        known = {d["department_id"] for d in aq.list_departments()}
        chosen = {int(v) for v in form.get("vp_departments", []) if v.isdigit()}
        if not chosen or not chosen <= known:
            # A Vice President with no departments could see nothing, so ask again.
            return RedirectResponse(
                "/admin/users?error=vp_departments", status_code=303
            )
        department_ids = tuple(sorted(chosen))
    aq.approve_user(user_id, role, department_ids)
    return RedirectResponse("/admin/users", status_code=303)
