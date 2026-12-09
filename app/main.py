import logging
import os
from pathlib import Path
from urllib.parse import parse_qs

import pyodbc
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from db.queries import (
    ACTIONS,
    ROLES,
    can,
    get_contracts,
    get_dev_picker_options,
    get_first_department,
)

APP_DIR = Path(__file__).parent

app = FastAPI(title="Hospital Contract Management")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
templates = Jinja2Templates(directory=APP_DIR / "templates")
log = logging.getLogger(__name__)


DEV_COOKIE = "dev_user"


def dev_mode() -> bool:
    return os.environ.get("APP_ENV") == "development"


def current_user(request: Request) -> dict | None:
    """Who is using the app. Contract pages must get the user from here.

    There is no login yet, so outside development this is always nobody. In
    development it is whatever was chosen in the role picker on the home page.
    Replace the body with the real login when it is ready.
    """
    if not dev_mode():
        return None
    try:
        role, user_id, department_id = (
            int(part) for part in request.cookies.get(DEV_COOKIE, "").split("-")
        )
        return {
            "role": ROLES[role],
            "user_id": user_id,
            "department_id": department_id,
        }
    except (ValueError, IndexError):
        return None


@app.post("/dev/role")
async def choose_dev_role(request: Request):
    """Development only: act as a role, a person and a department."""
    if not dev_mode():
        raise HTTPException(status_code=404)
    form = parse_qs((await request.body()).decode("utf-8", "replace"))
    role, user_id, department_id = (
        form.get(name, [""])[0] for name in ("role", "user_id", "department_id")
    )
    if role not in ROLES or not (user_id.isdecimal() and department_id.isdecimal()):
        raise HTTPException(status_code=400, detail="Choose all three.")
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        DEV_COOKIE,
        f"{ROLES.index(role)}-{user_id}-{department_id}",
        httponly=True,
        samesite="strict",
    )
    return response


@app.get("/")
def home(request: Request):
    context = {"db_ok": True, "department": None, "dev": None}
    try:
        context["department"] = get_first_department()
        if dev_mode():
            user = current_user(request)
            context["dev"] = {
                "user": user,
                "roles": ROLES,
                "allowed": [a for a in ACTIONS if can(user, a)],
                "contracts": get_contracts(user) if user else [],
                **get_dev_picker_options(),
            }
    except (pyodbc.Error, RuntimeError):
        log.exception("Database connection check failed")
        context.update(db_ok=False, dev=None)
        return templates.TemplateResponse(
            request, "home.html", context, status_code=503
        )
    return templates.TemplateResponse(request, "home.html", context)
