import logging
from datetime import date
from pathlib import Path

import pyodbc
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.charts import department_spending, spending_by_year
from app.summary import STATE_LABELS, contract_state, contract_summary
from db.queries import get_first_department, list_contracts

APP_DIR = Path(__file__).parent

app = FastAPI(title="Hospital Contract Management")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")
log = logging.getLogger(__name__)


def today() -> date:
    """Today's date on the server. Tests replace this to pin the date."""
    return date.today()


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


# Columns the contracts page can be sorted by, in display order, with labels.
CONTRACT_COLUMNS = {
    "counterparty": "Counterparty",
    "end_date": "End date",
    "value": "Value",
    "contract_type": "Contract type",
    "department": "Department",
    # Worked out from end_date (see app/summary.py); not stored in the database.
    "state": "Status",
}


# Plain-language names for each column's two sort directions.
SORT_DIRECTIONS = {
    "counterparty": {"asc": "A to Z", "desc": "Z to A"},
    "end_date": {"asc": "earliest first", "desc": "latest first"},
    "value": {"asc": "lowest first", "desc": "highest first"},
    "contract_type": {"asc": "A to Z", "desc": "Z to A"},
    "department": {"asc": "A to Z", "desc": "Z to A"},
    "state": {"asc": "active first", "desc": "expired first"},
}

# Default: highest contract value first.
DEFAULT_SORT = "value"
# Columns that sort highest first when first selected; all others sort A to Z.
DESCENDING_FIRST = {"value"}


def first_order(column: str) -> str:
    return "desc" if column in DESCENDING_FIRST else "asc"


def sort_options() -> list[dict]:
    """Every column in both directions, for the "Sort by" dropdown."""
    options = []
    for column, label in CONTRACT_COLUMNS.items():
        first = first_order(column)
        for order in (first, "asc" if first == "desc" else "desc"):
            options.append(
                {
                    "value": f"{column}-{order}",
                    "label": f"{label} ({SORT_DIRECTIONS[column][order]})",
                }
            )
    return options


@app.get("/contracts")
def contracts(
    request: Request,
    sort: str = DEFAULT_SORT,
    order: str = "",
    sort_by: str = "",
):
    # sort_by comes from the "Sort by" dropdown, e.g. "value-desc".
    # Column heading links send sort and order separately.
    if sort_by:
        sort, _, order = sort_by.partition("-")
    # Unknown values fall back to the defaults. Sorting happens in Python,
    # so nothing from the query string ever reaches SQL.
    if sort not in CONTRACT_COLUMNS:
        sort, order = DEFAULT_SORT, ""
    if order not in ("asc", "desc"):
        order = first_order(sort)
    context = {
        "columns": CONTRACT_COLUMNS,
        "sort": sort,
        "order": order,
        "first_order": first_order,
        "sort_options": sort_options(),
        "sort_label": f"{CONTRACT_COLUMNS[sort].lower()} "
        f"({SORT_DIRECTIONS[sort][order]})",
    }
    try:
        rows = list_contracts()
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load contracts")
        return templates.TemplateResponse(
            request,
            "contracts.html",
            {**context, "db_ok": False, "contracts": []},
            status_code=503,
        )
    current_day = today()
    for c in rows:
        c["state"] = contract_state(c["end_date"], current_day)
    rows.sort(
        key=lambda c: (c[sort].casefold() if isinstance(c[sort], str) else c[sort]),
        reverse=order == "desc",
    )
    return templates.TemplateResponse(
        request,
        "contracts.html",
        {
            **context,
            "db_ok": True,
            "contracts": rows,
            "spending": department_spending(rows),
            "trend": spending_by_year(rows),
            "spending_total": sum(c["value"] for c in rows),
            "summary": contract_summary(rows, current_day),
            "state_labels": STATE_LABELS,
        },
    )
