import logging
import secrets
from urllib.parse import urlencode

import pyodbc
from fastapi import Depends, FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from app import auth, uploads
from app.auth import NotAuthenticated, current_user, guard
from app.config import SESSION_MAX_AGE_SECONDS, get_secret_key, session_https_only
from app.web import (  # noqa: F401  (APP_DIR, display_date, pdf_base_dir are used by tests)
    APP_DIR,
    APP_NAME,
    display_date,
    pdf_base_dir,
    safe_pdf_path,
    templates,
)
from db.queries import (
    CATEGORY_NAMES,
    ENDING_WINDOWS,
    NOTICE_FILTERS,
    can_review_any,
    can_see_department,
    count_my_uploads_awaiting_review,
    count_uploads_awaiting_review,
    get_contract,
    get_contract_pdf_path,
    get_dashboard,
    list_contracts,
    list_department_summaries,
    list_departments,
)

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
app.include_router(uploads.router)
log = logging.getLogger(__name__)


ERROR_PAGES = {
    403: ("Request rejected", "The form could not be verified. Go back, reload the page and try again."),
    409: ("Not done", "This item changed in the meantime. Reload the page and try again."),
    413: ("File too large", "The file is too large to upload."),
    503: ("Unavailable", "The service is temporarily unavailable. Try again shortly."),
}
# A 403 whose detail starts with this is a permission message written for the user
# (app/uploads.py); it is shown as is. Other 403s (the CSRF check) show the generic text.
PERMISSION_DETAIL_PREFIX = "You cannot"


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    # HTML pages for 404, 403, 409, 413 and 503; anything else becomes plain text.
    if exc.status_code == 404:
        return templates.TemplateResponse(request, "404.html", {}, status_code=404)
    if exc.status_code in ERROR_PAGES:
        heading, message = ERROR_PAGES[exc.status_code]
        detail = str(exc.detail or "")
        if exc.status_code == 409 and detail and detail != "Conflict":
            message = detail
        if exc.status_code == 403 and detail.startswith(PERMISSION_DETAIL_PREFIX):
            heading, message = "Not allowed", detail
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


# Room for the form fields and multipart framing around the largest allowed file.
MAX_UPLOAD_REQUEST_BYTES = uploads.MAX_UPLOAD_BYTES + 64 * 1024


@app.middleware("http")
async def limit_upload_size(request: Request, call_next):
    # Refuse an oversized upload before its body is read. A request without a
    # Content-Length (chunked) is refused too, so the limit cannot be skipped.
    if request.method == "POST" and request.url.path == "/uploads/new":
        length = request.headers.get("content-length", "")
        if not length.isdigit() or int(length) > MAX_UPLOAD_REQUEST_BYTES:
            return templates.TemplateResponse(
                request,
                "error.html",
                {"heading": "File too large", "message": "The file is larger than 25 MB."},
                status_code=413,
            )
    return await call_next(request)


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


ATTENTION_LIMIT = 5


def _attention(dashboard: dict) -> list[dict]:
    """One prioritized list from the cancel-by and ending-soon lists, at most 5 rows.

    Missed cancel-by dates come first (the contract will renew), then the rest by how soon
    they are due. A contract appears once, with its most urgent reason; a cancel-by date
    always falls before the end date, so it wins over "ending soon".
    """
    notice = dashboard["notice"]["rows"]
    missed = [dict(r, kind="missed") for r in notice if r["days_left"] < 0]
    upcoming = [dict(r, kind="cancel") for r in notice if r["days_left"] >= 0]
    ending = [dict(r, kind="ending", cancel_by=None) for r in dashboard["ending_soon"]]
    rest = sorted(upcoming + ending, key=lambda r: (r["days_left"], r["contract_id"]))
    items, seen = [], set()
    for row in missed + rest:
        if row["contract_id"] not in seen:
            seen.add(row["contract_id"])
            items.append(row)
    return items[:ATTENTION_LIMIT]


def _department_param(user: dict, raw: str | None) -> int | None:
    """The department chosen in the URL, or None. A department the user may not see is a
    404, the same as one that does not exist."""
    if raw is None or raw == "":
        return None
    if not raw.isdigit() or not can_see_department(user, int(raw)):
        raise HTTPException(status_code=404)
    return int(raw)


@app.get("/")
def home(request: Request, department: str | None = None, user: dict = Depends(current_user)):
    department_id = _department_param(user, department)
    try:
        dashboard = get_dashboard(user, department_id)
        departments = list_departments(user)
        summaries = (
            list_department_summaries(user)
            if department_id is None and len(departments) > 1
            else []
        )
        awaiting_review = count_uploads_awaiting_review(user)
        my_awaiting = count_my_uploads_awaiting_review(user)
    except (pyodbc.Error, RuntimeError):
        log.exception("Dashboard could not load")
        return templates.TemplateResponse(
            request,
            "home.html",
            {"db_ok": False, "user_name": None, "dashboard": None, "departments": [],
             "awaiting_review": 0, "my_awaiting": 0, "reviewer": False},
            status_code=503,
        )
    names = {d["department_id"]: d["name"] for d in departments}
    if department_id is not None:
        if department_id not in names:  # a global role may "see" any id, but it must exist
            raise HTTPException(status_code=404)
        title = names[department_id]
    else:
        title = departments[0]["name"] if len(departments) == 1 else "All departments"
    return templates.TemplateResponse(
        request,
        "home.html",
        {
            "db_ok": True,
            "user_name": user["display_name"],
            "dashboard": dashboard,
            "attention": _attention(dashboard),
            "title": title,
            "departments": departments,
            "department_id": department_id,
            "summaries": summaries,
            "awaiting_review": awaiting_review,
            "my_awaiting": my_awaiting,
            "reviewer": can_review_any(user),
        },
    )


def _filter_chips(params: dict, department_names: dict) -> list[dict]:
    """One removable chip per active filter on the contracts list. `params` holds only
    the filters that are set; each chip links to the same list without its own filter."""
    labels = {
        "category": lambda v: CATEGORY_NAMES[v],
        "department": lambda v: department_names.get(int(v), "Department"),
        "type": lambda v: f"Type: {v}",
        "counterparty": lambda v: f"Counterparty: {v}",
        "ending": lambda v: f"Ends within {v} days",
        "notice": lambda v: "Cancel-by date missed" if v == "missed" else "Cancel-by date within 90 days",
    }
    chips = []
    for key, label in labels.items():
        if key in params:
            rest = {k: v for k, v in params.items() if k != key}
            chips.append({"label": label(params[key]), "href": "/contracts" + ("?" + urlencode(rest) if rest else "")})
    return chips


@app.get("/contracts")
def contracts(
    request: Request,
    category: str | None = None,
    department: str | None = None,
    contract_type: str | None = Query(None, alias="type"),
    counterparty: str | None = None,
    ending: str | None = None,
    notice: str | None = None,
    user: dict = Depends(current_user),
):
    if category is not None and category not in CATEGORY_NAMES:
        raise HTTPException(status_code=404)
    if ending is not None and not (ending.isdigit() and int(ending) in ENDING_WINDOWS):
        raise HTTPException(status_code=404)
    if notice is not None and notice not in NOTICE_FILTERS:
        raise HTTPException(status_code=404)
    department_id = _department_param(user, department)
    heading = CATEGORY_NAMES[category] if category else "All"
    chosen = {
        k: str(v)
        for k, v in (
            ("category", category), ("department", department_id), ("type", contract_type),
            ("counterparty", counterparty), ("ending", ending), ("notice", notice),
        )
        if v not in (None, "")
    }
    try:
        names = {d["department_id"]: d["name"] for d in list_departments(user)} if department_id else {}
        if department_id and department_id not in names:
            raise HTTPException(status_code=404)  # no such department
        rows = list_contracts(
            user, category,
            department_id=department_id,
            contract_type=contract_type or None,
            counterparty=counterparty or None,
            ending_within=int(ending) if ending else None,
            notice=notice,
        )
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load contracts")
        return templates.TemplateResponse(
            request,
            "contracts.html",
            {"db_ok": False, "contracts": [], "heading": heading, "chips": []},
            status_code=503,
        )
    return templates.TemplateResponse(
        request,
        "contracts.html",
        {
            "db_ok": True,
            "contracts": rows,
            "heading": heading,
            "chips": _filter_chips(chosen, names),
            "show_cancel_by": notice is not None,
        },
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


@app.get("/contracts/{contract_id}/pdf")
def contract_pdf(contract_id: int, user: dict = Depends(current_user)):
    # The path comes from the database, never from the URL. A contract the user
    # may not see gives the same 404 as one that does not exist.
    try:
        stored_path = get_contract_pdf_path(user, contract_id)
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load PDF path for contract %s", contract_id)
        raise HTTPException(status_code=503, detail="Database unavailable")
    path = safe_pdf_path(stored_path)
    if path is None:
        raise HTTPException(status_code=404)
    return FileResponse(
        path,
        media_type="application/pdf",
        headers={"Content-Disposition": "inline"},
    )
