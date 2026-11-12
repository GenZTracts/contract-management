import logging
from pathlib import Path

import pyodbc
from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from db.queries import (
    CATEGORY_NAMES,
    get_contract,
    get_contract_counts,
    get_contract_pdf_filename,
    get_first_department,
    list_contracts,
)

APP_DIR = Path(__file__).parent
SAMPLE_CONTRACTS_DIR = (APP_DIR.parent / "sample_contracts").resolve()

app = FastAPI(title="Hospital Contract Management")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")
templates.env.filters["money"] = lambda v: f"${v:,.2f}"
log = logging.getLogger(__name__)


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException):
    # A proper HTML page for 404; every other error keeps the default response.
    if exc.status_code == 404:
        return templates.TemplateResponse(request, "404.html", {}, status_code=404)
    return await http_exception_handler(request, exc)


@app.get("/")
def home(request: Request):
    try:
        department = get_first_department()
        counts = get_contract_counts()
    except (pyodbc.Error, RuntimeError):
        log.exception("Home page database check failed")
        return templates.TemplateResponse(
            request,
            "home.html",
            {"db_ok": False, "department": None, "counts": None},
            status_code=503,
        )
    return templates.TemplateResponse(
        request,
        "home.html",
        {"db_ok": True, "department": department, "counts": counts},
    )


@app.get("/contracts")
def contracts(request: Request, category: str | None = None):
    if category is not None and category not in CATEGORY_NAMES:
        raise HTTPException(status_code=404)
    heading = CATEGORY_NAMES[category] if category else "All"
    try:
        rows = list_contracts(category)
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load contracts")
        return templates.TemplateResponse(
            request,
            "contracts.html",
            {"db_ok": False, "contracts": [], "heading": heading},
            status_code=503,
        )
    return templates.TemplateResponse(
        request,
        "contracts.html",
        {"db_ok": True, "contracts": rows, "heading": heading},
    )


@app.get("/contracts/{contract_id}")
def contract_detail(request: Request, contract_id: int):
    try:
        contract = get_contract(contract_id)
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load contract %s", contract_id)
        return templates.TemplateResponse(
            request,
            "contract_detail.html",
            {"db_ok": False, "contract": None},
            status_code=503,
        )
    if contract is None:
        raise HTTPException(status_code=404)
    return templates.TemplateResponse(
        request, "contract_detail.html", {"db_ok": True, "contract": contract}
    )


def _safe_pdf_path(filename: str | None) -> Path | None:
    """The file inside sample_contracts/, or None if the name is unsafe."""
    if not filename or "/" in filename or "\\" in filename:
        return None
    if ".." in filename or "\0" in filename:
        return None
    path = (SAMPLE_CONTRACTS_DIR / filename).resolve()
    if path.parent != SAMPLE_CONTRACTS_DIR or not path.is_file():
        return None
    return path


@app.get("/contracts/{contract_id}/pdf")
def contract_pdf(contract_id: int):
    # The file name comes from the database, never from the URL.
    try:
        filename = get_contract_pdf_filename(contract_id)
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load PDF name for contract %s", contract_id)
        raise HTTPException(status_code=503, detail="Database unavailable")
    path = _safe_pdf_path(filename)
    if path is None:
        raise HTTPException(status_code=404)
    return FileResponse(
        path,
        media_type="application/pdf",
        headers={"Content-Disposition": "inline"},
    )
