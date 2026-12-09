import logging

import pyodbc
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import auth
from app.auth import current_user
from app.paging import DEFAULT_PER_PAGE, PER_PAGE_OPTIONS, paginate
from app.charts import pie_slices, scatter_chart, with_percent
from app.templating import APP_DIR, render, templates
from db.queries import (
    DEFAULT_ORDER,
    DEFAULT_SORT,
    SORT_COLUMNS,
    ALL_DEPARTMENT_ROLES,
    EXPIRING_WINDOW_DAYS,
    STATUS_FILTERS,
    contract_status_counts,
    expirations_by_month,
    get_contract,
    get_first_department,
    list_contracts_for_table,
    notice_alerts,
    scatter_points,
    spend_by_contract_type,
    spend_by_department,
    top_vendors_by_spend,
    value_histogram,
    visible_departments,
)

app = FastAPI(title="Gifford Contracts")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
app.include_router(auth.router)

# Pages another computer may open in read-only demo mode (GET and HEAD only).
DEMO_PAGES = frozenset({"/", "/about", "/dashboard", "/contracts"})


@app.middleware("http")
async def lan_demo_guard(request: Request, call_next):
    """In demo mode, other computers may only look. Everything else is refused."""
    if auth.demo_mode() and not auth.is_local(request):
        path = request.url.path
        allowed = request.method in ("GET", "HEAD") and (
            path in DEMO_PAGES
            or path.startswith("/contracts/")
            or path.startswith("/static/")
        )
        if not allowed:
            return HTMLResponse(
                "<!doctype html><title>Read-only demo</title>"
                "<p>This is a read-only demo. Logging in, signing up and approving "
                'users are switched off. <a href="/about">Back to the app</a></p>',
                status_code=403,
            )
    return await call_next(request)


log = logging.getLogger(__name__)


@app.exception_handler(pyodbc.Error)
def database_unavailable(request: Request, exc: pyodbc.Error):
    log.exception("Database error")
    return HTMLResponse(
        "The database is unavailable. Try again shortly.", status_code=503
    )


@app.get("/")
def landing():
    """The first thing people see is the About page."""
    return RedirectResponse(auth.LANDING_PAGE, status_code=303)


@app.get("/health")
def health(request: Request):
    """Checks the database connection by reading one department row."""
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


def _scope(departments: list[str] | None) -> str:
    if departments is None:
        return "All departments"
    return ", ".join(departments) or "No department assigned"


@app.get("/about")
def about(request: Request):
    """What the app is for. Open to everyone, including people not logged in."""
    user = current_user(request)
    return render(
        request,
        "about.html",
        {
            "just_approved": request.query_params.get("approved") == "1"
            and auth.is_signed_in(user),
            "active": "about",
            "window_days": EXPIRING_WINDOW_DAYS,
            "all_roles": sorted(ALL_DEPARTMENT_ROLES),
        },
        user=user,
    )


@app.get("/dashboard")
def dashboard(request: Request):
    """The visual page: status counts and charts."""
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    departments = visible_departments(user)  # None = every department
    return render(
        request,
        "dashboard.html",
        {
            "active": "dashboard",
            "counts": contract_status_counts(departments=departments),
            "slices": pie_slices(spend_by_department(departments=departments)),
            "types": with_percent(
                spend_by_contract_type(departments=departments), "total"
            ),
            "vendors": with_percent(
                top_vendors_by_spend(departments=departments), "total"
            ),
            "months": with_percent(
                expirations_by_month(departments=departments), "count"
            ),
            "histogram": with_percent(
                value_histogram(departments=departments), "count"
            ),
            "scatter": scatter_chart(scatter_points(departments=departments)),
            "alerts": notice_alerts(departments=departments),
            "scope": _scope(departments),
        },
        user=user,
    )


@app.get("/contracts")
def contracts(
    request: Request,
    sort: str = DEFAULT_SORT,
    order: str = DEFAULT_ORDER,
    status: str = "",
    page: str = "1",
    per_page: str = str(DEFAULT_PER_PAGE),
):
    """The table page. `status` limits it to Active, Expiring or Expired.

    The table is split into pages of `per_page` contracts (see app/paging.py).
    """
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    if sort not in SORT_COLUMNS:
        sort = DEFAULT_SORT
    if order not in ("asc", "desc"):
        order = DEFAULT_ORDER
    status = status.strip().lower()
    if status not in STATUS_FILTERS:
        status = ""
    departments = visible_departments(user)
    counts = contract_status_counts(departments=departments)
    rows = list_contracts_for_table(
        sort=sort, order=order, departments=departments, status=status
    )
    paged = paginate(rows, page, per_page)
    return render(
        request,
        "contracts.html",
        {
            "active": "contracts",
            "contracts": paged["items"],
            "paged": paged,
            "per_page": paged["per_page"],
            "per_page_options": PER_PAGE_OPTIONS,
            "default_per_page": DEFAULT_PER_PAGE,
            "sort": sort,
            "order": order,
            "status": status,
            "counts": counts,
            "total": sum(counts.values()),
            "scope": _scope(departments),
        },
        user=user,
    )


@app.get("/contracts/{contract_id}")
def contract_detail(request: Request, contract_id: str):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    contract = get_contract(contract_id, departments=visible_departments(user))
    if contract is None:  # also what a contract in another department looks like
        return render(request, "contract_not_found.html", user=user, status_code=404)
    return render(
        request,
        "contract_detail.html",
        {"c": contract, "active": "contracts"},
        user=user,
    )
