import logging
from datetime import date
from pathlib import Path

import pyodbc
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app import contract_status, dashboard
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
        request,
        "home.html",
        {
            "db_ok": True,
            "department": department,
            "landing_url": LANDING_URL,
            "table_url": TABLE_URL,
        },
    )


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


def _contracts_url(sort: str, direction: str, status: str) -> str:
    url = f"?sort={sort}&direction={direction}"
    return f"{url}&status={status}" if status else url


def _load_contracts(sort: str, direction: str) -> list[dict]:
    """Read contracts from the database and attach status and days label."""
    contracts = queries.get_contract_list(sort, direction)
    today = date.today()
    for c in contracts:
        c["status"] = contract_status.classify(c["end_date"], today)
        c["days_label"] = contract_status.days_label(c["end_date"], today)
    return contracts


@app.get(LANDING_URL)
def landing_page(request: Request):
    """Dashboard landing page. Its tiles and button link to the contracts table."""
    context = {
        "db_ok": True,
        "dashboard": None,
        "table_url": TABLE_URL,
        "status_links": {key: f"{TABLE_URL}?status={key}" for key in STATUS_FILTERS},
    }
    try:
        contracts = _load_contracts(
            queries.DEFAULT_CONTRACT_SORT, queries.DEFAULT_CONTRACT_DIRECTION
        )
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load contracts")
        context["db_ok"] = False
        return templates.TemplateResponse(
            request, "dashboard.html", context, status_code=503
        )
    if contracts:
        context["dashboard"] = dashboard.build_dashboard(contracts)
    return templates.TemplateResponse(request, "dashboard.html", context)


@app.get(TABLE_URL)
def contracts_page(
    request: Request,
    sort: str = "end_date",
    direction: str = "asc",
    status: str = "",
):
    if sort not in queries.CONTRACT_SORT_COLUMNS:
        sort = queries.DEFAULT_CONTRACT_SORT
    if direction not in queries.CONTRACT_SORT_DIRECTIONS:
        direction = queries.DEFAULT_CONTRACT_DIRECTION
    if status not in STATUS_FILTERS:
        status = ""
    # Clicking the sorted column flips its direction; any other column starts ascending.
    columns = [
        {
            "label": label,
            "numeric": key == "value",
            "active": key == sort,
            "arrow": ("▲" if direction == "asc" else "▼") if key == sort else "",
            "href": _contracts_url(
                key, "desc" if key == sort and direction == "asc" else "asc", status
            ),
        }
        for key, label in CONTRACT_COLUMNS
    ]
    context = {
        "columns": columns,
        "contracts": [],
        "total_count": 0,
        "db_ok": True,
        "status_filter": status,
        "status_filter_label": STATUS_FILTERS.get(status, ""),
        "all_link": _contracts_url(sort, direction, ""),
        "landing_url": LANDING_URL,
    }
    try:
        contracts = _load_contracts(sort, direction)
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load contracts")
        context["db_ok"] = False
        return templates.TemplateResponse(
            request, "contracts.html", context, status_code=503
        )
    context["total_count"] = len(contracts)
    tabs = [
        {
            "label": "All Contracts",
            "tone": "all",
            "count": len(contracts),
            "href": _contracts_url(sort, direction, ""),
            "selected": not status,
        }
    ]
    for key, label in STATUS_FILTERS.items():
        tabs.append(
            {
                "label": label,
                "tone": key,
                "count": sum(1 for c in contracts if c["status"] == label),
                "href": _contracts_url(sort, direction, key),
                "selected": status == key,
            }
        )
    context["status_tabs"] = tabs
    if status:
        contracts = [c for c in contracts if c["status"] == STATUS_FILTERS[status]]
    context["contracts"] = contracts
    return templates.TemplateResponse(request, "contracts.html", context)
