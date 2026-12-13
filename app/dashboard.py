"""Dashboard (written by Myra). Builds everything the dashboard shows from the contracts one user may see.

This module never decides who may see what: it is handed the contracts that
db.queries.list_visible_contracts already limited to that user, and every number
and chart is computed from those rows alone.
"""

from datetime import date, timedelta
from decimal import Decimal

from app.charts import bar_rows

# The dashboard is built from the contracts a person may see (get_contracts in
# db/queries.py), so it never decides who sees what. Its layout follows only the person's
# scope: all departments, several, or one. It never looks at the role name.
ALL, SEVERAL, ONE = "all", "several", "one"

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


# What each layout contains. It shows statistics and charts only: never an individual contract.
VIEWS = {
    ONE: {
        "heading": "My department's contracts",
        "breakdowns": (
            ("contract_type", "Spending by contract type"),
            ("loaded_by", "Spending by supervisor"),
        ),
        "filter": False,
    },
    SEVERAL: {
        "heading": "My departments' contracts",
        "breakdowns": (),  # the value-by-department bars below cover this
        "filter": True,
    },
    ALL: {
        "heading": "All contracts",
        "breakdowns": (),  # the value-by-department bars below cover this
        "filter": True,
    },
}


def scope_of(user: dict) -> str:
    """ALL if their groups give every department, SEVERAL if they have more than one."""
    if user.get("all_departments"):
        return ALL
    return SEVERAL if len(user.get("department_ids") or []) > 1 else ONE


def view_for(user: dict) -> dict | None:
    """The layout for this person's scope. Someone who cannot view contracts has none."""
    if "view" not in (user.get("permissions") or ()):
        return None
    return VIEWS[scope_of(user)]


def scope_text(user: dict, vp_departments: list[str]) -> str:
    """One line telling the user whose contracts they are looking at."""
    scope = scope_of(user)
    if scope == ALL:
        return "All departments"
    if scope == SEVERAL:
        return "Departments: " + ", ".join(vp_departments) if vp_departments else "No departments assigned"
    name = user.get("department_name")
    return f"All contracts in {name}" if name else "No department assigned"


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
    """The page's data, or None if this person has no dashboard.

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

    breakdowns = [
        {"key": key, "title": title, "bars": bar_rows(_group_totals(rows, key))}
        for key, title in view["breakdowns"]
    ]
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
        "breakdowns": breakdowns,
        "scope": scope,
        "department_choices": choices,
        "selected_departments": selected,
    }
