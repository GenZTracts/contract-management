import logging
from pathlib import Path

import pyodbc
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from db.queries import get_first_department, list_contracts

APP_DIR = Path(__file__).parent

app = FastAPI(title="Hospital Contract Management")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")
templates.env.filters["money"] = lambda v: f"${v:,.2f}"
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
def contracts(request: Request):
    try:
        rows = list_contracts()
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load contracts")
        return templates.TemplateResponse(
            request, "contracts.html", {"db_ok": False, "contracts": []}, status_code=503
        )
    return templates.TemplateResponse(
        request, "contracts.html", {"db_ok": True, "contracts": rows}
    )
