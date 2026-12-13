"""Role-based dashboard (written by Myra). Builds everything the dashboard shows from the contracts one user may see.

This module never decides who may see what: it is handed the contracts that
db.queries.list_visible_contracts already limited to that user, and every number
and chart is computed from those rows alone.
"""

from datetime import date, timedelta
from decimal import Decimal

from app.charts import bar_rows

# Our role names. The dashboard is built from the contracts a person may see (get_contracts
# in db/queries.py), so it never decides who sees what.
SUPERVISOR = "Supervisor"
MANAGER = "Manager"
VICE_PRESIDENT = "VP"
SUPERADMIN = "Contract Admin"  # the layout for anyone whose groups see all departments

EXPIRING_WINDOW_DAYS = 30


def contract_status(end_date: date, today: date) -> str:
    """Status label for an end date. The one place these cutoffs are defined.

    Expired:    before today
    Coming due: today through today + 30 days
    Active:     more than 30 days after today
    """
    if end_date < today:
        return "Expired"
    if end_date <= today + timedelta(days=EXPIRING_WINDOW_DAYS):
        return "Coming due"
    return "Active"


def status_counts(contracts: list[dict]) -> dict:
    """Count contracts by status (each needs a "status"). The groups never overlap."""
    counts = {"active": 0, "coming_due": 0, "expired": 0}
    for c in contracts:
        counts[c["status"].lower().replace(" ", "_")] += 1
    return counts


# What each role's dashboard contains. It shows statistics and charts only:
# never an individual contract.
VIEWS = {
    SUPERVISOR: {
        "heading": "My department's contracts",
        "breakdown": "contract_type",
        "breakdown_title": "Spending by contract type",
        "filter": False,
    },
    MANAGER: {
        "heading": "My department's contracts",
        "breakdown": "loaded_by",
        "breakdown_title": "Spending by supervisor",
        "filter": False,
    },
    VICE_PRESIDENT: {
        "heading": "My departments' contracts",
        "breakdown": None,  # the value-by-department bars below cover this
        "filter": True,
    },
    SUPERADMIN: {
        "heading": "All contracts",
        "breakdown": None,  # the value-by-department bars below cover this
        "filter": True,
    },
}


def scope_text(user: dict, vp_departments: list[str]) -> str:
    """One line telling the user whose contracts they are looking at."""
    role = user["role"]
    if user.get("all_departments"):
        return "All departments"
    if role in (SUPERVISOR, MANAGER):
        name = user.get("department_name")
        return f"All contracts in {name}" if name else "No department assigned"
    if role == VICE_PRESIDENT:
        if not vp_departments:
            return "No departments assigned"
        return "Departments: " + ", ".join(vp_departments)
    return "All departments"


def view_for(user: dict) -> dict | None:
    """The layout for this person, from the contracts they can see: everyone whose groups
    give all departments gets the all-contracts layout; otherwise a Supervisor, Manager
    or VP gets their own, and any other role with "view" gets the layout that fits how
    many departments it has. Someone who cannot view contracts has no dashboard."""
    if "view" not in (user.get("permissions") or ()):
        return None
    if user.get("all_departments"):
        return VIEWS[SUPERADMIN]
    if user["role"] in VIEWS:
        return VIEWS[user["role"]]
    many = len(user.get("department_ids") or []) > 1
    return VIEWS[VICE_PRESIDENT if many else MANAGER]


def _group_totals(contracts: list[dict], key: str) -> list[dict]:
    totals: dict[str, Decimal] = {}
    for c in contracts:
        totals[c[key]] = totals.get(c[key], Decimal(0)) + c["value"]
    rows = [{"label": label, "total": total} for label, total in totals.items()]
    rows.sort(key=lambda r: (-r["total"], r["label"].lower()))
    return rows


def build_dashboard(
    user: dict,
    contracts: list[dict],
    *,
    departments: list[str] | None = None,
    vp_departments: list[str] | None = None,
    today: date | None = None,
) -> dict | None:
    """The page's data, or None if this role has no dashboard.

    `contracts` must already be limited to what `user` may see.
    """
    view = view_for(user)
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
    # Names the user cannot see are ignored. Every box ticked (or none) means no filter.
    selected = [name for name in choices if name in (departments or [])]
    if len(selected) == len(choices):
        selected = []
    rows = [dict(c) for c in contracts if not selected or c["department"] in selected]
    for c in rows:
        c["status"] = contract_status(c["end_date"], today)

    bars = []
    if view["breakdown"]:
        bars = bar_rows(_group_totals(rows, view["breakdown"]))
    total = sum((c["value"] for c in rows), Decimal(0))
    live = sum((c["value"] for c in rows if c["status"] != "Expired"), Decimal(0))

    scope = scope_text(user, vp_departments)
    if selected:
        scope = ", ".join(selected)
    return {
        "view": view,
        "counts": status_counts(rows),
        "contract_count": len(rows),
        "total_value": total,
        "in_force_pct": round(live / total * 100) if total else 0,
        "bars": bars,
        "scope": scope,
        "department_choices": choices,
        "selected_departments": selected,
    }
