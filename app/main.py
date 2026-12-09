import logging
from datetime import date
from pathlib import Path

import pyodbc
from fastapi import FastAPI, Query, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app import contract_status, dashboard
from db import queries

APP_DIR = Path(__file__).parent

app = FastAPI(title="Hospital Contract Management")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")
log = logging.getLogger(__name__)

# "/" is the home page. Every other page we add lives at a URL ending in
# aditi-load-contracts/contracts.
HOME_URL = "/"
DASHBOARD_URL = "/dashboard/aditi-load-contracts/contracts"
TABLE_URL = "/aditi-load-contracts/contracts"
UPLOADS_URL = "/uploads/aditi-load-contracts/contracts"
CONTRACT_DETAIL_URL = "/contract/{contract_id}/aditi-load-contracts/contracts"
REQUEST_ACCESS_URL = "/request-access/aditi-load-contracts/contracts"
LOGOUT_URL = "/logout/aditi-load-contracts/contracts"
templates.env.globals.update(
    nav_home_url=HOME_URL,
    nav_dashboard_url=DASHBOARD_URL,
    nav_table_url=TABLE_URL,
    nav_uploads_url=UPLOADS_URL,
    nav_request_access_url=REQUEST_ACCESS_URL,
    nav_logout_url=LOGOUT_URL,
)


def new_access_request_count() -> int:
    """How many new access requests are waiting. Placeholder until requests exist."""
    return 0


# Looked up each time the page renders, so the count is always current.
templates.env.globals["new_access_requests"] = lambda: new_access_request_count()


def contract_url(contract_id: int) -> str:
    return CONTRACT_DETAIL_URL.format(contract_id=contract_id)


templates.env.globals["contract_url"] = contract_url


def render(request: Request, name: str, context: dict, status_code: int = 200):
    return templates.TemplateResponse(request, name, context, status_code=status_code)


def _load_contracts() -> list[dict]:
    today = date.today()
    contracts = queries.get_contract_list(
        queries.DEFAULT_CONTRACT_SORT, queries.DEFAULT_CONTRACT_DIRECTION
    )
    for c in contracts:
        c["status"] = contract_status.classify(c["end_date"], today)
        c["days_label"] = contract_status.days_label(c["end_date"], today)
    return contracts


@app.get(HOME_URL)
def home(request: Request, department: list[str] = Query(default=[])):
    """Home page: contracts by status, next to expire, and pending approval.

    Repeat ?department=Name to show the same statistics for only those departments.
    """
    context = {
        "db_ok": True,
        "summary": None,
        "departments": [],
        "selected_departments": [],
    }
    try:
        contracts = _load_contracts()
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load contracts")
        context["db_ok"] = False
        return render(request, "home.html", context, status_code=503)

    names = sorted({c["department"] for c in contracts})
    # Only names that really exist are used; anything else is ignored.
    chosen = [n for n in names if n in department]
    if len(chosen) == len(names):
        chosen = []  # every box checked means no filter
    if chosen:
        contracts = [c for c in contracts if c["department"] in chosen]
    context["departments"] = names
    context["selected_departments"] = chosen
    context["summary"] = dashboard.build_summary(contracts)
    return render(request, "home.html", context)


# --- Request access and log out -----------------------------------------------
# Sign-in is not built yet (the roles section of CLAUDE.md is still empty), so these
# pages only explain that.


@app.get(REQUEST_ACCESS_URL)
def request_access_page(request: Request):
    return render(request, "info.html", {"page": "request_access"})


@app.post(LOGOUT_URL)
def logout(request: Request):
    return render(request, "info.html", {"page": "logout"})


@app.get(CONTRACT_DETAIL_URL)
def contract_detail_page(request: Request, contract_id: int):
    # Placeholder: the contract detail page is not built yet.
    return render(
        request, "info.html", {"page": "contract", "contract_id": contract_id}
    )
