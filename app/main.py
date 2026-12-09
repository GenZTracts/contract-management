import logging
import os
from pathlib import Path

import pyodbc
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from db.queries import (
    ACTIONS,
    PERMISSIONS,
    can,
    get_contract,
    get_contracts,
    get_first_department,
)

APP_DIR = Path(__file__).parent

app = FastAPI(title="Hospital Contract Management")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")
log = logging.getLogger(__name__)


def temporary_user(request: Request) -> dict | None:
    """A stand-in login for development, used only while there is no login module.

    Switched on in .env: needs APP_ENV=development and DEV_LOGIN_ROLE, and works
    only from the computer running the app. While it is on, the test links on the
    home page (?as=Manager) can change the role.
    """
    role = os.environ.get("DEV_LOGIN_ROLE")
    if os.environ.get("APP_ENV") != "development" or not role:
        return None
    host = request.client.host if request.client else None
    if host not in ("127.0.0.1", "::1"):
        return None
    if request.query_params.get("as") in PERMISSIONS:
        role = request.query_params["as"]
    user_id = os.environ.get("DEV_LOGIN_USER_ID", "")
    department_id = os.environ.get("DEV_LOGIN_DEPARTMENT_ID", "")
    return {
        "role": role,
        "user_id": int(user_id) if user_id.isdecimal() else None,
        "department_id": int(department_id) if department_id.isdecimal() else None,
        "is_temporary": True,
    }


def current_user(request: Request) -> dict | None:
    """The logged-in user, taken only from the login module (app/auth.py).

    The role comes from the user's account, never from anything the visitor can
    choose. Until the login module is added, only temporary_user() applies.
    """
    try:
        from app.auth import current_user as logged_in_user
    except ModuleNotFoundError as error:
        if error.name != "app.auth":
            raise
        return temporary_user(request)
    return logged_in_user(request)


def pdf_folder() -> Path | None:
    """Where contract PDFs are kept: PDF_BASE_DIR, or the samples in development."""
    folder = os.environ.get("PDF_BASE_DIR")
    if folder:
        return Path(folder)
    if os.environ.get("APP_ENV") == "development":
        return APP_DIR.parent / "sample_contracts"
    return None


@app.get("/contracts/{contract_id}/pdf")
def contract_pdf(request: Request, contract_id: int):
    """The PDF of one contract, only for someone who may view that contract.

    "Not yours" and "does not exist" give the same answer.
    """
    contract = get_contract(current_user(request), contract_id)
    folder = pdf_folder()
    if not contract or not contract["pdf_path"] or not folder:
        raise HTTPException(status_code=404)
    folder = folder.resolve()
    path = (folder / contract["pdf_path"]).resolve()
    inside = path.is_relative_to(folder) and path.suffix.lower() == ".pdf"
    if not inside or not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=path.name,
        content_disposition_type="inline",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/")
def home(request: Request):
    context = {"db_ok": True, "department": None, "user": None}
    try:
        context["department"] = get_first_department()
        user = current_user(request)
        if user:
            context.update(
                user=user,
                test_roles=list(PERMISSIONS),
                allowed=[a for a in ACTIONS if can(user, a)],
                contracts=get_contracts(user),
            )
    except (pyodbc.Error, RuntimeError):
        log.exception("Database connection check failed")
        context.update(db_ok=False, user=None)
        return templates.TemplateResponse(
            request, "home.html", context, status_code=503
        )
    return templates.TemplateResponse(request, "home.html", context)
