"""Shared Jinja2 setup and page rendering (adds the signed-in user and CSRF token)."""

import os
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.security import csrf_token_is_signed, new_csrf_token

APP_DIR = Path(__file__).parent
templates = Jinja2Templates(directory=APP_DIR / "templates")


def short_money(value) -> str:
    """$2,400,000 -> $2.4M, $415,000 -> $415K, $18,250 -> $18.3K."""
    v = float(value)
    if v >= 1_000_000:
        return f"${v / 1_000_000:.1f}M".replace(".0M", "M")
    if v >= 1_000:
        return f"${v / 1_000:.1f}K".replace(".0K", "K")
    return f"${v:.0f}"


templates.env.filters["short_money"] = short_money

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
