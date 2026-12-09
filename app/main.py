import logging

import pyodbc
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import auth
from app.auth import current_user
from app.dashboard import DEFAULT_ORDER, DEFAULT_SORT, build_dashboard
from app.templating import APP_DIR, render, templates
from db.queries import (
    VICE_PRESIDENT,
    get_first_department,
    list_user_departments,
    list_visible_contracts,
)

app = FastAPI(title="Gifford contracts")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
app.include_router(auth.router)
log = logging.getLogger(__name__)


@app.exception_handler(pyodbc.Error)
def database_unavailable(request: Request, exc: pyodbc.Error):
    log.exception("Database error")
    return HTMLResponse(
        "The database is unavailable. Try again shortly.", status_code=503
    )


@app.get("/")
def home(request: Request):
    try:
        department = get_first_department()
    except (pyodbc.Error, RuntimeError):
        log.exception("Database connection check failed")
        return templates.TemplateResponse(
            request, "home.html", {"db_ok": False, "department": None}, status_code=503
        )
    return templates.TemplateResponse(
        request, "home.html", {"db_ok": True, "department": department}
    )


@app.get("/contracts")
def contracts():
    """The old address. The contracts page is now the dashboard."""
    return RedirectResponse("/dashboard", status_code=303)


@app.get("/dashboard")
def dashboard(
    request: Request,
    sort: str = DEFAULT_SORT,
    order: str = DEFAULT_ORDER,
    department: str = "",
):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    # Only the contracts this user may see ever leave the database layer.
    visible = list_visible_contracts(user)
    vp_departments = (
        list_user_departments(user["user_id"]) if user["role"] == VICE_PRESIDENT else []
    )
    page = build_dashboard(
        user,
        visible,
        sort=sort,
        order=order,
        department=department,
        vp_departments=vp_departments,
    )
    if page is None:
        raise HTTPException(status_code=403)  # a role with no dashboard
    return render(request, "dashboard.html", page, user=user)
