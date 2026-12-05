import logging
from datetime import date
from pathlib import Path

import pyodbc
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.contracts_view import build_view
from app.stats_view import build_stats
from db.queries import (
    get_contracts_for_stats,
    get_contracts_overview,
    get_first_department,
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
def contracts(
    request: Request,
    sort: str | None = None,
    dir: str | None = None,
    filter: str | None = None,
):
    # Today is read on every request, so statuses and day counts update daily.
    today = date.today()
    try:
        rows = get_contracts_overview(today)
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load contracts")
        return templates.TemplateResponse(
            request, "contracts.html", {"db_ok": False, "view": None}, status_code=503
        )
    view = build_view(rows, today, sort, dir, filter)
    return templates.TemplateResponse(
        request, "contracts.html", {"db_ok": True, "view": view, "today": today}
    )


@app.get("/stats")
def stats(request: Request, metric: str | None = None):
    today = date.today()
    try:
        rows = get_contracts_for_stats()
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load statistics")
        return templates.TemplateResponse(
            request, "stats.html", {"db_ok": False, "stats": None}, status_code=503
        )
    return templates.TemplateResponse(
        request,
        "stats.html",
        {"db_ok": True, "stats": build_stats(rows, today, metric), "today": today},
    )
