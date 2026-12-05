import logging
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

import pyodbc
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app import calendar_view, contract_status, dashboard
from db import queries
from db.queries import get_first_department

APP_DIR = Path(__file__).parent

app = FastAPI(title="Hospital Contract Management")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")
log = logging.getLogger(__name__)

# Every page we add lives at a URL ending in aditi-load-contracts/contracts.
TABLE_URL = "/aditi-load-contracts/contracts"
LANDING_URL = "/dashboard/aditi-load-contracts/contracts"
CALENDAR_URL = "/calendar/aditi-load-contracts/contracts"
templates.env.globals.update(
    nav_landing_url=LANDING_URL, nav_table_url=TABLE_URL, nav_calendar_url=CALENDAR_URL
)

THEMES = ("light", "dark")
SEARCH_MAX_LENGTH = 100


# --- Theme: light by default, dark by choice, remembered in a cookie ---------


@app.middleware("http")
async def remember_theme(request: Request, call_next):
    response = await call_next(request)
    chosen = request.query_params.get("theme")
    if chosen in THEMES:
        response.set_cookie("theme", chosen, max_age=365 * 24 * 3600, samesite="lax")
    return response


def _theme(request: Request) -> str:
    for value in (request.query_params.get("theme"), request.cookies.get("theme")):
        if value in THEMES:
            return value
    return "light"


def render(request: Request, name: str, context: dict, status_code: int = 200):
    theme = _theme(request)
    other = "light" if theme == "dark" else "dark"
    params = {**request.query_params, "theme": other}
    context = {
        **context,
        "theme": theme,
        "theme_toggle_href": f"{request.url.path}?{urlencode(params)}",
        "theme_toggle_label": "Light mode" if theme == "dark" else "Dark mode",
    }
    return templates.TemplateResponse(request, name, context, status_code=status_code)


# --- Home ---------------------------------------------------------------------


@app.get("/")
def home(request: Request):
    try:
        department = get_first_department()
    except (pyodbc.Error, RuntimeError):
        log.exception("Database connection check failed")
        return render(
            request, "home.html", {"db_ok": False, "department": None}, status_code=503
        )
    return render(
        request,
        "home.html",
        {
            "db_ok": True,
            "department": department,
            "landing_url": LANDING_URL,
            "table_url": TABLE_URL,
        },
    )


# --- Shared helpers -----------------------------------------------------------

CONTRACT_COLUMNS = [
    ("vendor", "Vendor"),
    ("contract_type", "Contract Type"),
    ("end_date", "End Date"),
    ("value", "Value"),
    ("department", "Department"),
]

# URL keys for the status filter. User input only selects a key from this map.
STATUS_FILTERS = {
    "expired": contract_status.EXPIRED,
    "due": contract_status.COMING_DUE,
    "active": contract_status.ACTIVE,
}

# Parameters the table page keeps in its links, in this order.
TABLE_PARAMS = ("sort", "direction", "status", "q", "department", "type")


def _table_href(state: dict, **changes) -> str:
    merged = {**state, **changes}
    pairs = [(key, merged[key]) for key in TABLE_PARAMS if merged.get(key)]
    return "?" + urlencode(pairs)


def _load_contracts(sort: str, direction: str) -> list[dict]:
    """Read contracts from the database and add the fields the pages show."""
    contracts = queries.get_contract_list(sort, direction)
    today = date.today()
    for c in contracts:
        c["status"] = contract_status.classify(c["end_date"], today)
        c["days_label"] = contract_status.days_label(c["end_date"], today)
        c["progress"] = contract_status.term_progress(
            c["start_date"], c["end_date"], today
        )
        c["notice"] = contract_status.notice_info(
            c["end_date"], c["auto_renew"], c["notice_period_days"], today
        )
    return contracts


def _matches_search(contract: dict, text: str) -> bool:
    needle = text.lower()
    return any(
        needle in contract[field].lower()
        for field in ("vendor", "contract_type", "department")
    )


# --- Landing page -------------------------------------------------------------


@app.get(LANDING_URL)
def landing_page(request: Request):
    """Dashboard landing page. Its tiles and button link to the contracts table."""
    context = {
        "db_ok": True,
        "dashboard": None,
        "table_url": TABLE_URL,
        "calendar_url": CALENDAR_URL,
        "status_links": {key: f"{TABLE_URL}?status={key}" for key in STATUS_FILTERS},
    }
    try:
        contracts = _load_contracts(
            queries.DEFAULT_CONTRACT_SORT, queries.DEFAULT_CONTRACT_DIRECTION
        )
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load contracts")
        context["db_ok"] = False
        return render(request, "dashboard.html", context, status_code=503)
    if contracts:
        context["dashboard"] = dashboard.build_dashboard(contracts)
    return render(request, "dashboard.html", context)


# --- Contracts table ----------------------------------------------------------


@app.get(TABLE_URL)
def contracts_page(
    request: Request,
    sort: str = "end_date",
    direction: str = "asc",
    status: str = "",
    q: str = "",
    department: str = "",
    type: str = "",  # noqa: A002 - the URL parameter is called "type"
):
    if sort not in queries.CONTRACT_SORT_COLUMNS:
        sort = queries.DEFAULT_CONTRACT_SORT
    if direction not in queries.CONTRACT_SORT_DIRECTIONS:
        direction = queries.DEFAULT_CONTRACT_DIRECTION
    if status not in STATUS_FILTERS:
        status = ""
    q = q.strip()[:SEARCH_MAX_LENGTH]

    context = {
        "columns": [],
        "contracts": [],
        "total_count": 0,
        "base_count": 0,
        "db_ok": True,
        "status_filter": status,
        "status_filter_label": STATUS_FILTERS.get(status, ""),
        "landing_url": LANDING_URL,
    }
    try:
        everything = _load_contracts(sort, direction)
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load contracts")
        context["db_ok"] = False
        return render(request, "contracts.html", context, status_code=503)

    # Department and type must be real values; anything else is ignored.
    departments = sorted({c["department"] for c in everything})
    types = sorted({c["contract_type"] for c in everything})
    if department not in departments:
        department = ""
    if type not in types:
        type = ""

    state = {
        "sort": sort,
        "direction": direction,
        "status": status,
        "q": q,
        "department": department,
        "type": type,
    }

    # Search and the department/type filters narrow the list; status tabs count
    # within that, so every tab always matches what clicking it would show.
    base = everything
    if q:
        base = [c for c in base if _matches_search(c, q)]
    if department:
        base = [c for c in base if c["department"] == department]
    if type:
        base = [c for c in base if c["contract_type"] == type]
    shown = (
        [c for c in base if c["status"] == STATUS_FILTERS[status]] if status else base
    )

    tabs = [
        {
            "label": "All Contracts",
            "tone": "all",
            "count": len(base),
            "href": _table_href(state, status=""),
            "selected": not status,
        }
    ]
    for key, label in STATUS_FILTERS.items():
        tabs.append(
            {
                "label": label,
                "tone": key,
                "count": sum(1 for c in base if c["status"] == label),
                "href": _table_href(state, status=key),
                "selected": status == key,
            }
        )

    chips = []
    if status:
        chips.append(
            {
                "label": f"Status: {STATUS_FILTERS[status]}",
                "href": _table_href(state, status=""),
            }
        )
    if q:
        chips.append({"label": f"Search: {q}", "href": _table_href(state, q="")})
    if department:
        chips.append(
            {
                "label": f"Department: {department}",
                "href": _table_href(state, department=""),
            }
        )
    if type:
        chips.append({"label": f"Type: {type}", "href": _table_href(state, type="")})

    context.update(
        {
            "columns": [
                {
                    "label": label,
                    "numeric": key == "value",
                    "active": key == sort,
                    "arrow": ("▲" if direction == "asc" else "▼")
                    if key == sort
                    else "",
                    "href": _table_href(
                        state,
                        sort=key,
                        direction="desc"
                        if key == sort and direction == "asc"
                        else "asc",
                    ),
                }
                for key, label in CONTRACT_COLUMNS
            ],
            "contracts": shown,
            "total_count": len(everything),
            "base_count": len(base),
            "status_tabs": tabs,
            "chips": chips,
            "clear_all_href": _table_href({"sort": sort, "direction": direction}),
            "all_link": _table_href(state, status=""),
            "departments": departments,
            "types": types,
            "q": q,
            "department": department,
            "type": type,
            "sort": sort,
            "direction": direction,
        }
    )
    return render(request, "contracts.html", context)


# --- Calendar -----------------------------------------------------------------


@app.get(CALENDAR_URL)
def calendar_page(request: Request, month: str = ""):
    today = date.today()
    year, month_number = calendar_view.parse_month(month, today)
    context = {
        "db_ok": True,
        "month": None,
        "landing_url": LANDING_URL,
        "table_url": TABLE_URL,
        "calendar_url": CALENDAR_URL,
        "today_key": calendar_view.month_key(today.year, today.month),
    }
    try:
        contracts = _load_contracts(
            queries.DEFAULT_CONTRACT_SORT, queries.DEFAULT_CONTRACT_DIRECTION
        )
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load contracts")
        context["db_ok"] = False
        return render(request, "calendar.html", context, status_code=503)
    context["month"] = calendar_view.build_month(year, month_number, contracts, today)
    return render(request, "calendar.html", context)
