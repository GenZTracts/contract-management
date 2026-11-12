import logging
import os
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
    get_contract_pdf_path,
    get_first_department,
    list_contracts,
)

APP_DIR = Path(__file__).parent
DEFAULT_PDF_BASE_DIR = APP_DIR.parent / "sample_contracts"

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


def pdf_base_dir() -> Path:
    """The folder PDFs are read from: PDF_BASE_DIR, or sample_contracts if unset.

    Read on every call. A relative value is relative to the project folder.
    """
    value = os.environ.get("PDF_BASE_DIR", "").strip()
    if not value:
        return DEFAULT_PDF_BASE_DIR
    path = Path(value)
    return path if path.is_absolute() else APP_DIR.parent / path


def _safe_pdf_path(stored_path: str | None) -> Path | None:
    """The file for a stored relative path, or None if it is unsafe or missing."""
    if not stored_path:
        return None
    if "\\" in stored_path or "\0" in stored_path or ".." in stored_path:
        return None
    if stored_path.startswith("/") or stored_path[1:2] == ":":
        return None  # absolute, or a Windows drive path such as C:/x
    if any(part in ("", ".") for part in stored_path.split("/")):
        return None
    base = pdf_base_dir().resolve()
    target = (base / stored_path).resolve()  # follows symlinks
    if not target.is_relative_to(base) or not target.is_file():
        return None
    return target


@app.get("/contracts/{contract_id}/pdf")
def contract_pdf(contract_id: int):
    # The path comes from the database, never from the URL.
    try:
        stored_path = get_contract_pdf_path(contract_id)
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load PDF path for contract %s", contract_id)
        raise HTTPException(status_code=503, detail="Database unavailable")
    path = _safe_pdf_path(stored_path)
    if path is None:
        raise HTTPException(status_code=404)
    return FileResponse(
        path,
        media_type="application/pdf",
        headers={"Content-Disposition": "inline"},
    )
