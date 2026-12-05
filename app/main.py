import logging
import os
import secrets
from datetime import date
from pathlib import Path

import pyodbc
from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app import auth
from app.auth import NotAuthenticated, current_user, guard
from app.config import SESSION_MAX_AGE_SECONDS, get_secret_key, session_https_only
from db.queries import (
    CATEGORY_NAMES,
    get_contract,
    get_contract_counts,
    get_contract_pdf_path,
    list_contracts,
    list_departments_with_counts,
)

APP_NAME = "Gifford HealthCare Contract Management System"
APP_DIR = Path(__file__).parent
DEFAULT_PDF_BASE_DIR = APP_DIR.parent / "sample_contracts"

# Read first: the app refuses to start without a usable SECRET_KEY.
SECRET_KEY = get_secret_key()

# guard() runs for every route: sign-in required except /login, CSRF checked on POST.
app = FastAPI(title=APP_NAME, dependencies=[Depends(guard)])
# The cookie holds only the user id and CSRF token, signed. Starlette always sets httponly.
app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    max_age=SESSION_MAX_AGE_SECONDS,
    same_site="lax",
    https_only=session_https_only(),
)
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")
templates.env.globals["APP_NAME"] = APP_NAME
templates.env.globals["csrf_token"] = auth.csrf_token
templates.env.filters["money"] = lambda v: f"${v:,.2f}"

MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)  # fixed names, so the server locale never matters


def display_date(value: date | None) -> str:
    """The one place the display format is defined: 'Dec 31, 2026'.

    Display only. Sorting and category rules use the real dates in the database.
    """
    if value is None:
        return ""
    return f"{MONTHS[value.month - 1]} {value.day}, {value.year}"


templates.env.filters["display_date"] = display_date
log = logging.getLogger(__name__)


ERROR_PAGES = {
    403: ("Request rejected", "The form could not be verified. Go back, reload the page and try again."),
    503: ("Unavailable", "The service is temporarily unavailable. Try again shortly."),
}


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    # HTML pages for 404, 403 and 503; any other error becomes a plain-text response.
    if exc.status_code == 404:
        return templates.TemplateResponse(request, "404.html", {}, status_code=404)
    if exc.status_code in ERROR_PAGES:
        heading, message = ERROR_PAGES[exc.status_code]
        return templates.TemplateResponse(
            request,
            "error.html",
            {"heading": heading, "message": message},
            status_code=exc.status_code,
        )
    return PlainTextResponse(str(exc.detail), status_code=exc.status_code)


@app.exception_handler(NotAuthenticated)
async def not_authenticated(request: Request, exc: NotAuthenticated):
    return RedirectResponse(auth.login_redirect_url(exc.next_url), status_code=303)


@app.middleware("http")
async def no_store(request: Request, call_next):
    # Pages and PDFs hold contract data: never keep them in a browser cache.
    response = await call_next(request)
    if not request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response


# --- Sign in and out ----------------------------------------------------------

LOGIN_FAILED = "Sign-in failed. Check your email and password and try again."
LOGIN_UNAVAILABLE = "Sign-in is unavailable right now. Try again shortly."


def _login_page(request: Request, next_url: str, error: str | None = None, status=200):
    return templates.TemplateResponse(
        request, "login.html", {"next": next_url, "error": error}, status_code=status
    )


@app.get("/login")
def login_form(request: Request, next: str | None = None):
    target = auth.safe_next(next)
    if request.state.user:
        return RedirectResponse(target, status_code=303)
    return _login_page(request, target)


@app.post("/login")
def login(
    request: Request,
    email: str = Form(""),
    password: str = Form(""),
    next: str = Form(""),
):
    target = auth.safe_next(next)
    try:
        user = auth.authenticate(email, password)
    except (pyodbc.Error, RuntimeError):
        log.exception("Sign-in could not reach the database")
        return _login_page(request, target, LOGIN_UNAVAILABLE, 503)
    if user is None:
        log.info("Failed sign-in attempt")  # never log the email or password
        return _login_page(request, target, LOGIN_FAILED, 401)
    request.session.clear()  # a new session on sign-in
    request.session["user_id"] = user["user_id"]
    request.session["csrf"] = secrets.token_urlsafe(32)
    return RedirectResponse(target, status_code=303)


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@app.get("/")
def home(request: Request, user: dict = Depends(current_user)):
    try:
        counts = get_contract_counts(user)
        departments = list_departments_with_counts(user)
    except (pyodbc.Error, RuntimeError):
        log.exception("Dashboard could not load")
        return templates.TemplateResponse(
            request,
            "home.html",
            {"db_ok": False, "user_name": None, "counts": None, "departments": []},
            status_code=503,
        )
    return templates.TemplateResponse(
        request,
        "home.html",
        {
            "db_ok": True,
            "user_name": user["display_name"],
            "counts": counts,
            "departments": departments,
        },
    )


@app.get("/contracts")
def contracts(
    request: Request,
    category: str | None = None,
    user: dict = Depends(current_user),
):
    if category is not None and category not in CATEGORY_NAMES:
        raise HTTPException(status_code=404)
    heading = CATEGORY_NAMES[category] if category else "All"
    try:
        rows = list_contracts(user, category)
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load contracts")
        return templates.TemplateResponse(
            request,
            "contracts.html",
            {"db_ok": False, "contracts": [], "heading": heading},
            status_code=503,
        )
    return templates.TemplateResponse(
        request,
        "contracts.html",
        {"db_ok": True, "contracts": rows, "heading": heading},
    )


@app.get("/contracts/{contract_id}")
def contract_detail(
    request: Request, contract_id: int, user: dict = Depends(current_user)
):
    try:
        contract = get_contract(user, contract_id)
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load contract %s", contract_id)
        return templates.TemplateResponse(
            request,
            "contract_detail.html",
            {"db_ok": False, "contract": None},
            status_code=503,
        )
    if contract is None:
        raise HTTPException(status_code=404)
    return templates.TemplateResponse(
        request, "contract_detail.html", {"db_ok": True, "contract": contract}
    )


def pdf_base_dir() -> Path:
    """The folder PDFs are read from: PDF_BASE_DIR, or sample_contracts if unset.

    Read on every call. A relative value is relative to the project folder.
    """
    value = os.environ.get("PDF_BASE_DIR", "").strip()
    if not value:
        return DEFAULT_PDF_BASE_DIR
    path = Path(value)
    return path if path.is_absolute() else APP_DIR.parent / path


def _safe_pdf_path(stored_path: str | None) -> Path | None:
    """The file for a stored relative path, or None if it is unsafe or missing."""
    if not stored_path:
        return None
    if "\\" in stored_path or "\0" in stored_path or ".." in stored_path:
        return None
    if stored_path.startswith("/") or stored_path[1:2] == ":":
        return None  # absolute, or a Windows drive path such as C:/x
    if any(part in ("", ".") for part in stored_path.split("/")):
        return None
    base = pdf_base_dir().resolve()
    target = (base / stored_path).resolve()  # follows symlinks
    if not target.is_relative_to(base) or not target.is_file():
        return None
    return target


@app.get("/contracts/{contract_id}/pdf")
def contract_pdf(contract_id: int, user: dict = Depends(current_user)):
    # The path comes from the database, never from the URL. A contract the user
    # may not see gives the same 404 as one that does not exist.
    try:
        stored_path = get_contract_pdf_path(user, contract_id)
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load PDF path for contract %s", contract_id)
        raise HTTPException(status_code=503, detail="Database unavailable")
    path = _safe_pdf_path(stored_path)
    if path is None:
        raise HTTPException(status_code=404)
    return FileResponse(
        path,
        media_type="application/pdf",
        headers={"Content-Disposition": "inline"},
    )
