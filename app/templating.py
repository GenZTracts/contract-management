"""Shared Jinja2 setup and page rendering (adds the signed-in user and CSRF token)."""

import os
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.security import csrf_token_is_signed, new_csrf_token

APP_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=APP_DIR / "templates")

SESSION_COOKIE = "session"
CSRF_COOKIE = "csrf_token"


def cookie_secure() -> bool:
    """Set COOKIE_SECURE=1 in production (HTTPS). Leave unset for local http."""
    return os.environ.get("COOKIE_SECURE", "0").lower() in ("1", "true", "yes")


def render(
    request: Request,
    name: str,
    context: dict | None = None,
    *,
    user: dict | None = None,
    status_code: int = 200,
):
    token = request.cookies.get(CSRF_COOKIE)
    fresh = not csrf_token_is_signed(token)
    if fresh:
        token = new_csrf_token()
    ctx = {"user": user, "csrf_token": token, **(context or {})}
    response = templates.TemplateResponse(request, name, ctx, status_code=status_code)
    if fresh:
        response.set_cookie(
            CSRF_COOKIE,
            token,
            httponly=True,
            samesite="lax",
            secure=cookie_secure(),
            path="/",
        )
    return response
