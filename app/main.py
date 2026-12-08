import logging
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

import pyodbc
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.charts import build_dashboard
from db.queries import (
    get_contract_list,
    get_contracts_for_department,
    get_department,
    get_filter_options,
    get_first_department,
    normalize_sort,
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


CHART_LEVELS = [("ok", "Active"), ("soon", "Coming due"), ("expired", "Expired")]


def value_by_department(contracts: list[dict]) -> list[dict]:
    """Per department: total value, contract count, and the value split by status.

    Contracts must already carry a "status" from contract_status(). Departments are
    sorted largest first. Segment widths are % of the longest bar, so the segments
    of one department add up to that department's bar length.
    """
    depts: dict[str, dict] = {}
    for c in contracts:
        d = depts.setdefault(
            c["department"],
            {"id": c["department_id"], "total": 0.0, "count": 0, "by_level": {}},
        )
        value = float(c["value"])
        level = c["status"]["level"]
        d["total"] += value
        d["count"] += 1
        seg = d["by_level"].setdefault(level, {"value": 0.0, "count": 0})
        seg["value"] += value
        seg["count"] += 1

    biggest = max((d["total"] for d in depts.values()), default=0)
    rows = []
    for name, d in sorted(depts.items(), key=lambda kv: -kv[1]["total"]):
        segments = [
            {
                "level": level,
                "label": label,
                "value": d["by_level"][level]["value"],
                "count": d["by_level"][level]["count"],
                "width": round(d["by_level"][level]["value"] / biggest * 100, 1),
            }
            for level, label in CHART_LEVELS
            if level in d["by_level"]
        ]
        rows.append(
            {
                "department": name,
                "department_id": d["id"],
                "total": d["total"],
                "count": d["count"],
                "segments": segments,
            }
        )
    return rows


COLUMNS = [
    ("counterparty", "Counterparty"),
    ("contract_type", "Contract type"),
    ("end_date", "End date"),
    ("status", "Status"),
    ("action", "Action"),
    ("value", "Value"),
    ("department", "Department"),
]

COMING_DUE_DAYS = 30


def today() -> date:
    return date.today()


def _days(n: int) -> str:
    return f"{n} day{'s' if n != 1 else ''}"


def contract_status(start_date: date, end_date: date, as_of: date) -> dict:
    """Status badge plus the Action details for one contract.

    Expired: end date is before today. Coming due: ends within the next 30 days
    (today included). Active: everything else. The start and end dates both count
    as days the contract is in force, so a term is (end - start) + 1 days.
    """
    days_left = (end_date - as_of).days
    if days_left < 0:
        level, label = "expired", "Expired"
        headline = f"Expired {_days(-days_left)} ago"
        detail = f"Was active {_days((end_date - start_date).days + 1)}"
        return {
            "level": level,
            "label": label,
            "headline": headline,
            "detail": detail,
            "days_left": days_left,
        }

    if days_left <= COMING_DUE_DAYS:
        level, label = "soon", "Coming due"
    else:
        level, label = "ok", "Active"
    headline = "Expires today" if days_left == 0 else f"{_days(days_left)} left"
    if start_date > as_of:
        detail = f"Starts in {_days((start_date - as_of).days)}"
    else:
        detail = f"Active for {_days((as_of - start_date).days + 1)} so far"
    return {
        "level": level,
        "label": label,
        "headline": headline,
        "detail": detail,
        "days_left": days_left,
    }


STATUS_CHOICES = [("ok", "Active"), ("soon", "Coming due"), ("expired", "Expired")]


def clean_filters(
    q: str | None,
    department: str | None,
    contract_type: str | None,
    status: str | None,
) -> tuple[dict, dict]:
    """Turn the search form's text into (query arguments, values to show again).

    Blank or invalid choices are dropped, so "All" simply means no filter.
    """
    args: dict = {}
    form: dict = {}
    text = (q or "").strip()[:100]
    if text:
        args["search"] = form["q"] = text
    if department and department.isdecimal() and len(department) <= 9:
        args["department_id"] = int(department)
        form["department"] = department
    if contract_type:
        args["contract_type"] = form["contract_type"] = contract_type[:50]
    if status in dict(STATUS_CHOICES):
        args["status"] = form["status"] = status
    return args, form


def load_contracts_view(
    sort: str | None,
    direction: str | None,
    base_path: str,
    filters: dict | None = None,
):
    """Sorted contracts with their status, shared by both contracts pages.

    Returns (template context, as-of date, HTTP status code).
    """
    sort_key, direction = normalize_sort(sort, direction)
    context = {
        "columns": COLUMNS,
        "sort": sort_key,
        "dir": direction,
        "base_path": base_path,
        "filter_qs": "",
    }
    as_of = today()
    extra = {}
    if filters:
        extra = {**filters, "as_of": as_of, "soon_days": COMING_DUE_DAYS}
    try:
        contracts = get_contract_list(sort_key, direction, **extra)
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load contracts")
        return {**context, "db_ok": False, "contracts": []}, as_of, 503
    contracts = [
        {**c, "status": contract_status(c["start_date"], c["end_date"], as_of)}
        for c in contracts
    ]
    return {**context, "db_ok": True, "contracts": contracts}, as_of, 200


@app.get("/contracts")
def contracts_page(request: Request, sort: str | None = None, dir: str | None = None):
    context, as_of, code = load_contracts_view(sort, dir, "/contracts")
    context["chart"] = value_by_department(context["contracts"])
    context["dash"] = build_dashboard(context["contracts"], as_of)
    return templates.TemplateResponse(
        request, "contracts.html", context, status_code=code
    )


@app.get("/contracts/list")
def contract_list_page(
    request: Request,
    sort: str | None = None,
    dir: str | None = None,
    q: str | None = None,
    department: str | None = None,
    contract_type: str | None = None,
    status: str | None = None,
):
    filters, form = clean_filters(q, department, contract_type, status)
    context, _, code = load_contracts_view(sort, dir, "/contracts/list", filters)
    context["filters"] = form
    # Keeps the search in place when a column is re-sorted.
    context["filter_qs"] = "&" + urlencode(form) if form else ""
    context["status_choices"] = STATUS_CHOICES
    context["options"] = {"departments": [], "contract_types": []}
    if context["db_ok"]:
        try:
            context["options"] = get_filter_options()
        except (pyodbc.Error, RuntimeError):
            log.exception("Could not load the filter choices")
    return templates.TemplateResponse(
        request, "contract_list.html", context, status_code=code
    )


def department_rows(contracts: list[dict], as_of: date) -> list[dict]:
    """Each contract with its status and a bar width (% of the department's largest)."""
    biggest = max((float(c["value"]) for c in contracts), default=0)
    return [
        {
            **c,
            "status": contract_status(c["start_date"], c["end_date"], as_of),
            "width": round(float(c["value"]) / biggest * 100, 1) if biggest else 0,
        }
        for c in contracts
    ]


def department_summary(rows: list[dict]) -> dict:
    counts = {level: 0 for level, _ in CHART_LEVELS}
    for r in rows:
        counts[r["status"]["level"]] += 1
    return {
        "count": len(rows),
        "total": sum(float(r["value"]) for r in rows),
        "counts": [(label, level, counts[level]) for level, label in CHART_LEVELS],
    }


@app.get("/departments/{department_id}")
def department_page(request: Request, department_id: int):
    empty = {"department": None, "rows": [], "summary": None}
    try:
        department = get_department(department_id)
        contracts = get_contracts_for_department(department_id) if department else []
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load department %s", department_id)
        return templates.TemplateResponse(
            request, "department.html", {**empty, "db_ok": False}, status_code=503
        )
    if department is None:
        return templates.TemplateResponse(
            request, "department.html", {**empty, "db_ok": True}, status_code=404
        )
    rows = department_rows(contracts, today())
    return templates.TemplateResponse(
        request,
        "department.html",
        {
            "db_ok": True,
            "department": department,
            "rows": rows,
            "summary": department_summary(rows),
        },
    )
