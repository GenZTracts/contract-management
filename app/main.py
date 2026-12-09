import logging
from datetime import date
from pathlib import Path

import pyodbc
from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from app import auth
from app.contracts_view import build_view
from app.stats_view import build_stats
from db.queries import (
    get_contracts_for_stats,
    get_contracts_overview,
    get_first_department,
)

APP_DIR = Path(__file__).parent

app = FastAPI(title="Hospital Contract Management")
app.add_middleware(
    SessionMiddleware,
    secret_key=auth.secret_key(),
    session_cookie="session",
    max_age=8 * 60 * 60,  # hard limit; the 30-minute idle limit is in auth.py
    same_site="lax",
    https_only=auth.cookies_https_only(),
)
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")
templates.env.globals["csrf_token"] = auth.csrf_token
log = logging.getLogger(__name__)

# Pages anyone can open without logging in. Everything else needs a login;
# tests/test_login.py checks every route against this list.
# /request-access is built by another team member; people asking for access
# cannot log in yet, so their page must not use auth.current_user.
PUBLIC_PATHS = {"/login", "/request-access"}


@app.exception_handler(auth.NotAuthenticated)
def redirect_to_login(request: Request, exc: auth.NotAuthenticated):
    url = "/login?expired=1" if exc.reason == "expired" else "/login"
    return RedirectResponse(url, status_code=303)


@app.exception_handler(pyodbc.Error)
def database_unavailable(request: Request, exc: pyodbc.Error):
    log.exception("Database error", exc_info=exc)
    return templates.TemplateResponse(
        request, "error.html", {"user": None}, status_code=503
    )


@app.get("/login")
def login_form(request: Request, expired: str | None = None):
    message = "Your session timed out. Please log in again." if expired else None
    return templates.TemplateResponse(
        request,
        "login.html",
        {"user": None, "error": None, "message": message, "email": ""},
    )


@app.post("/login")
def login(
    request: Request,
    email: str = Form(""),
    password: str = Form(""),
    csrf: str = Form(""),
):
    auth.check_csrf(request, csrf)
    try:
        user_id = auth.authenticate(email, password)
    except (pyodbc.Error, RuntimeError):
        log.exception("Login check failed")
        return templates.TemplateResponse(
            request,
            "login.html",
            {
                "user": None,
                "error": "Login is not available right now. Please try again later.",
                "message": None,
                "email": email,
            },
            status_code=503,
        )
    if user_id is None:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"user": None, "error": auth.LOGIN_ERROR, "message": None, "email": email},
            status_code=401,
        )
    auth.start_session(request, user_id)
    return RedirectResponse("/", status_code=303)


@app.post("/logout")
def logout(request: Request, csrf: str = Form("")):
    auth.check_csrf(request, csrf)
    auth.end_session(request)
    return RedirectResponse("/login", status_code=303)


@app.get("/")
def home(request: Request, user: dict = Depends(auth.current_user)):
    try:
        department = get_first_department()
    except (pyodbc.Error, RuntimeError):
        log.exception("Database connection check failed")
        return templates.TemplateResponse(
            request,
            "home.html",
            {"user": user, "db_ok": False, "department": None},
            status_code=503,
        )
    return templates.TemplateResponse(
        request, "home.html", {"user": user, "db_ok": True, "department": department}
    )


@app.get("/contracts")
def contracts(
    request: Request,
    sort: str | None = None,
    dir: str | None = None,
    filter: str | None = None,
    user: dict = Depends(auth.current_user),
):
    # Today is read on every request, so statuses and day counts update daily.
    today = date.today()
    try:
        rows = get_contracts_overview(today)
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load contracts")
        return templates.TemplateResponse(
            request,
            "contracts.html",
            {"user": user, "db_ok": False, "view": None},
            status_code=503,
        )
    view = build_view(rows, today, sort, dir, filter)
    return templates.TemplateResponse(
        request,
        "contracts.html",
        {"user": user, "db_ok": True, "view": view, "today": today},
    )


@app.get("/stats")
def stats(
    request: Request,
    metric: str | None = None,
    user: dict = Depends(auth.current_user),
):
    today = date.today()
    try:
        rows = get_contracts_for_stats()
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load statistics")
        return templates.TemplateResponse(
            request,
            "stats.html",
            {"user": user, "db_ok": False, "stats": None},
            status_code=503,
        )
    return templates.TemplateResponse(
        request,
        "stats.html",
        {
            "user": user,
            "db_ok": True,
            "stats": build_stats(rows, today, metric),
            "today": today,
        },
    )
