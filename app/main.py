import logging
from pathlib import Path

import pyodbc
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.charts import pie_slices
from db.queries import (
    DEFAULT_ORDER,
    DEFAULT_SORT,
    SORT_COLUMNS,
    contract_status_counts,
    get_first_department,
    list_contracts_for_table,
    spend_by_department,
)

APP_DIR = Path(__file__).parent

app = FastAPI(title="Hospital Contract Management")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")
log = logging.getLogger(__name__)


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
    if sort not in SORT_COLUMNS:
        sort = DEFAULT_SORT
    if order not in ("asc", "desc"):
        order = DEFAULT_ORDER
    return templates.TemplateResponse(
        request,
        "contracts.html",
        {
            "contracts": list_contracts_for_table(sort=sort, order=order),
            "sort": sort,
            "order": order,
            "counts": contract_status_counts(),
            "slices": pie_slices(spend_by_department()),
        },
    )
