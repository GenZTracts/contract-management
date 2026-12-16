"""Forgot password, one-time reset links, and the User Admin's notifications.

Plain HTML forms only (no JavaScript). Every POST checks a CSRF token.
"""

import logging
import os
import secrets

import pyodbc
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from app import security
from app.auth import (
    _EMAIL,
    MAX_PASSWORD,
    MIN_PASSWORD,
    _text,
    current_user,
    read_form,
)
from app.templating import render, templates
from db import auth_queries as aq
from db import password_reset as pr

log = logging.getLogger(__name__)
router = APIRouter()

MAX_NOTE = 500
LOCKED_KIND = "AccountLocked"


def _open_count() -> int:
    """The number in the header badge. A database problem must not break every page."""
    try:
        return pr.count_open_notifications()
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not count notifications")
        return 0


templates.env.globals["open_notification_count"] = _open_count


def _admin(request: Request):
    """(user, None) for a User Admin, else (None, a redirect). Anyone else gets a 403."""
    user = current_user(request)
    if user is None:
        return None, RedirectResponse("/login", status_code=303)
    if user["role"] != "User Admin":
        raise HTTPException(status_code=403)
    return user, None


# --- Forgot password (open to everyone) -------------------------------------


@router.get("/forgot")
def forgot_form(request: Request):
    return render(request, "forgot.html", {"email": "", "note": ""})


@router.post("/forgot")
async def forgot(request: Request):
    form = await read_form(request)
    email = form.get("email", "").strip().lower()
    note = _text(form, "note")
    errors = []
    if not _EMAIL.match(email) or len(email) > 255:
        errors.append("Enter a valid email address.")
    if len(note) > MAX_NOTE:
        errors.append(f"The note can be up to {MAX_NOTE} characters.")
    if errors:
        return render(
            request,
            "forgot.html",
            {"email": email, "note": note, "errors": errors},
            status_code=400,
        )
    user = aq.get_user_by_email(email)
    if user is not None and user["is_active"]:
        pr.create_reset_request(user["user_id"], note)
    # The same page whether or not the account exists, so it reveals nothing.
    return render(request, "forgot_done.html")


# --- Notifications (User Admin only) ----------------------------------------


def _notifications_page(request, user, error="", status_code=200):
    return render(
        request,
        "notifications.html",
        {"items": pr.list_open_notifications(), "error": error, "locked": LOCKED_KIND},
        user=user,
        status_code=status_code,
    )


@router.get("/admin/notifications")
def notifications(request: Request):
    user, redirect = _admin(request)
    if redirect:
        return redirect
    return _notifications_page(request, user)


def _app_address(request: Request) -> str:
    """The address people use to reach the app: APP_BASE_URL if set, else the one
    the User Admin has open (which may only work on their own computer).
    """
    configured = os.environ.get("APP_BASE_URL", "").strip()
    if configured.lower().startswith(("https://", "http://")):
        return configured.rstrip("/")
    return str(request.base_url).rstrip("/")


def _link_page(request, user, token: str, email_note: str):
    """Shown once: the link is not stored anywhere (only its hash is)."""
    link = _app_address(request) + "/reset/" + token
    response = render(
        request,
        "reset_link.html",
        {"link": link, "hours": pr.LINK_HOURS, "what": email_note},
        user=user,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/admin/notifications/{notification_id}/approve")
async def approve(request: Request, notification_id: int):
    user, redirect = _admin(request)
    if redirect:
        return redirect
    await read_form(request)
    token = secrets.token_urlsafe(32)
    if not pr.approve_request(
        notification_id, user["user_id"], user["email"], security.hash_token(token)
    ):
        return _notifications_page(request, user, "That was already handled.", 409)
    return _link_page(request, user, token, "Request approved.")


@router.post("/admin/notifications/{notification_id}/decline")
async def decline(request: Request, notification_id: int):
    user, redirect = _admin(request)
    if redirect:
        return redirect
    await read_form(request)
    if not pr.decline_request(notification_id, user["user_id"], user["email"]):
        return _notifications_page(request, user, "That was already handled.", 409)
    return RedirectResponse("/admin/notifications", status_code=303)


@router.post("/admin/notifications/{notification_id}/unlock")
async def unlock(request: Request, notification_id: int):
    user, redirect = _admin(request)
    if redirect:
        return redirect
    await read_form(request)
    token = secrets.token_urlsafe(32)
    if not pr.unlock_with_link(
        notification_id, user["user_id"], user["email"], security.hash_token(token)
    ):
        return _notifications_page(request, user, "That was already handled.", 409)
    return _link_page(request, user, token, "Account unlocked.")


# --- The one-time reset link (open to everyone who has it) ------------------


def _bad_link(request: Request):
    return render(request, "reset_bad.html", status_code=404)


@router.get("/reset/{token}")
def reset_form(request: Request, token: str):
    if pr.find_valid_link(security.hash_token(token)) is None:
        return _bad_link(request)
    return render(request, "reset.html", {"token": token})


@router.post("/reset/{token}")
async def reset(request: Request, token: str):
    form = await read_form(request)
    token_hash = security.hash_token(token)
    if pr.find_valid_link(token_hash) is None:
        return _bad_link(request)
    password = form.get("password", "")
    errors = []
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        errors.append(
            f"Password must be {MIN_PASSWORD} to {MAX_PASSWORD} characters long."
        )
    elif password != form.get("password_confirm", ""):
        errors.append("The two passwords do not match.")
    if errors:
        return render(
            request, "reset.html", {"token": token, "errors": errors}, status_code=400
        )
    if not pr.use_link(token_hash, security.hash_password(password)):
        return _bad_link(request)
    return render(request, "reset_done.html")
