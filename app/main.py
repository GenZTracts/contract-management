import logging
from pathlib import Path

import pyodbc
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from db.queries import ACTIONS, can, get_contracts, get_first_department

APP_DIR = Path(__file__).parent

app = FastAPI(title="Hospital Contract Management")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")
log = logging.getLogger(__name__)


def current_user(request: Request) -> dict | None:
    """The logged-in user, taken only from the login module (app/auth.py).

    The role comes from the user's account, never from anything the visitor can
    choose. Until the login module is added, nobody is logged in.
    """
    try:
        from app.auth import current_user as logged_in_user
    except ModuleNotFoundError as error:
        if error.name != "app.auth":
            raise
        return None
    return logged_in_user(request)


@app.get("/")
def home(request: Request):
    context = {"db_ok": True, "department": None, "user": None}
    try:
        context["department"] = get_first_department()
        user = current_user(request)
        if user:
            context.update(
                user=user,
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
