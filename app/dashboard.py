"""Builds everything the dashboard shows from the contracts one user may see.

This module never decides who may see what: it is handed the contracts that
db.queries.list_visible_contracts already limited to that user, and every number
and chart is computed from those rows alone.
"""

from datetime import date, timedelta
from decimal import Decimal

from app.charts import bar_rows, pie_slices, spending_by_year
from db.queries import MANAGER, SUPERADMIN, SUPERVISOR, VICE_PRESIDENT

EXPIRING_WINDOW_DAYS = 30
STATUS_RANK = {"Expired": 0, "Expiring": 1, "Active": 2}


def contract_status(end_date: date, today: date) -> str:
    """Status label for an end date. The one place these cutoffs are defined.

    Expired:  before today
    Expiring: today through today + 30 days
    Active:   more than 30 days after today
    """
    if end_date < today:
        return "Expired"
    if end_date <= today + timedelta(days=EXPIRING_WINDOW_DAYS):
        return "Expiring"
    return "Active"


def status_counts(contracts: list[dict]) -> dict:
    """Count contracts by status (each needs a "status"). The groups never overlap."""
    counts = {"active": 0, "expiring": 0, "expired": 0}
    for c in contracts:
        counts[c["status"].lower()] += 1
    return counts


# What each role's dashboard contains. Columns are (key, heading, is_number).
_BASE_COLUMNS = [
    ("department", "Department", False),
    ("contract_type", "Contract type", False),
    ("vendor", "Vendor", False),
    ("end_date", "End date", True),
    ("status", "Status", False),
    ("value", "Value", True),
]
_LOADED_BY = ("loaded_by", "Loaded by", False)

VIEWS = {
    SUPERVISOR: {
        "heading": "My contracts",
        "breakdown": "contract_type",
        "breakdown_title": "Spending by contract type",
        "breakdown_kind": "bars",
        "trend": True,
        "filter": False,
        "columns": _BASE_COLUMNS,
    },
    MANAGER: {
        "heading": "My department's contracts",
        "breakdown": "loaded_by",
        "breakdown_title": "Spending by supervisor",
        "breakdown_kind": "bars",
        "trend": True,
        "filter": False,
        "columns": _BASE_COLUMNS[:3] + [_LOADED_BY] + _BASE_COLUMNS[3:],
    },
    VICE_PRESIDENT: {
        "heading": "My departments' contracts",
        "breakdown": "department",
        "breakdown_title": "Spending by department",
        "breakdown_kind": "pie",
        "trend": False,
        "filter": True,
        "columns": _BASE_COLUMNS[:3] + [_LOADED_BY] + _BASE_COLUMNS[3:],
    },
    SUPERADMIN: {
        "heading": "All contracts",
        "breakdown": "department",
        "breakdown_title": "Spending by department",
        "breakdown_kind": "pie",
        "trend": False,
        "filter": True,
        "columns": _BASE_COLUMNS[:3] + [_LOADED_BY] + _BASE_COLUMNS[3:],
    },
}

DEFAULT_SORT = "end_date"
DEFAULT_ORDER = "asc"


def scope_text(user: dict, vp_departments: list[str]) -> str:
    """One line telling the user whose contracts they are looking at."""
    role = user["role"]
    if role == SUPERVISOR:
        return "Contracts you loaded"
    if role == MANAGER:
        name = user.get("department_name")
        return f"All contracts in {name}" if name else "No department assigned"
    if role == VICE_PRESIDENT:
        if not vp_departments:
            return "No departments assigned"
        return "Departments: " + ", ".join(vp_departments)
    return "All departments"


def _group_totals(contracts: list[dict], key: str) -> list[dict]:
    totals: dict[str, Decimal] = {}
    for c in contracts:
        totals[c[key]] = totals.get(c[key], Decimal(0)) + c["value"]
    rows = [{"label": label, "total": total} for label, total in totals.items()]
    rows.sort(key=lambda r: (-r["total"], r["label"].lower()))
    return rows


def _sorted(contracts: list[dict], sort: str, order: str) -> list[dict]:
    def key(c):
        if sort == "status":  # Expired, then Expiring, then Active
            return STATUS_RANK[c["status"]]
        v = c[sort]
        return v.lower() if isinstance(v, str) else v

    ordered = sorted(contracts, key=lambda c: (c["vendor"].lower(), c["end_date"]))
    # Two passes keep the tie-break (vendor, end date) ascending in both directions.
    return sorted(ordered, key=key, reverse=(order == "desc"))


def build_dashboard(
    user: dict,
    contracts: list[dict],
    *,
    sort: str = DEFAULT_SORT,
    order: str = DEFAULT_ORDER,
    department: str = "",
    vp_departments: list[str] | None = None,
    today: date | None = None,
) -> dict | None:
    """The page's data, or None if this role has no dashboard.

    `contracts` must already be limited to what `user` may see.
    """
    view = VIEWS.get(user["role"])
    if view is None:
        return None
    today = today or date.today()
    vp_departments = vp_departments or []

    # The department filter can only choose among departments the user can see.
    choices: list[str] = []
    if view["filter"]:
        choices = sorted(
            {c["department"] for c in contracts} | set(vp_departments), key=str.lower
        )
    selected = department if department in choices else ""
    rows = [dict(c) for c in contracts if not selected or c["department"] == selected]
    for c in rows:
        c["status"] = contract_status(c["end_date"], today)

    column_keys = [k for k, _, _ in view["columns"]]
    if sort not in column_keys:
        sort = DEFAULT_SORT
    if order not in ("asc", "desc"):
        order = DEFAULT_ORDER

    groups = _group_totals(rows, view["breakdown"])
    if view["breakdown_kind"] == "pie":
        breakdown = {
            "slices": pie_slices(
                [{"department": g["label"], "total": g["total"]} for g in groups]
            )
        }
    else:
        breakdown = {"bars": bar_rows(groups)}

    scope = scope_text(user, vp_departments)
    if selected:
        scope += f" (showing {selected} only)"
    return {
        "view": view,
        "columns": view["columns"],
        "contracts": _sorted(rows, sort, order),
        "counts": status_counts(rows),
        "total_value": sum((c["value"] for c in rows), Decimal(0)),
        "breakdown": breakdown,
        "trend": spending_by_year(rows) if view["trend"] else None,
        "scope": scope,
        "sort": sort,
        "order": order,
        "department_choices": choices,
        "department": selected,
        "filter_all_label": (
            "All departments" if user["role"] == SUPERADMIN else "All of my departments"
        ),
    }
