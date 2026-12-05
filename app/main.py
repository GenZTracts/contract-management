import logging

import pyodbc
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import auth
from app.auth import current_user
from app.charts import pie_slices
from app.templating import APP_DIR, render, templates
from db.queries import (
    DEFAULT_ORDER,
    DEFAULT_SORT,
    SORT_COLUMNS,
    contract_status_counts,
    get_first_department,
    list_contracts_for_table,
    spend_by_department,
    visible_departments,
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
def contracts(request: Request, sort: str = DEFAULT_SORT, order: str = DEFAULT_ORDER):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    if sort not in SORT_COLUMNS:
        sort = DEFAULT_SORT
    if order not in ("asc", "desc"):
        order = DEFAULT_ORDER
    departments = visible_departments(user)  # None = every department
    return render(
        request,
        "contracts.html",
        {
            "contracts": list_contracts_for_table(
                sort=sort, order=order, departments=departments
            ),
            "sort": sort,
            "order": order,
            "counts": contract_status_counts(departments=departments),
            "slices": pie_slices(spend_by_department(departments=departments)),
            "scope": "All departments"
            if departments is None
            else ", ".join(departments) or "No department assigned",
        },
        user=user,
    )
