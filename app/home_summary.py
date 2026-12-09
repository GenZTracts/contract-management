"""Numbers for the Home tab (written by Aditi). Pure functions, no database access.

Each contract arrives from app/main.py with_status(): "state" holds the status label
("Expired", "Coming due" or "Active") and the "headline" such as "12 days left".
The Home tab is limited to what the signed-in person may see before it gets here.
"""

from datetime import date
from decimal import Decimal

EXPIRED, COMING_DUE, ACTIVE = "Expired", "Coming due", "Active"
STATUS_ORDER = (EXPIRED, COMING_DUE, ACTIVE)
UPCOMING_LIMIT = 5

# A contract waiting for approval carries this value in the contracts.status column.
PENDING_APPROVAL = "Draft"


def money(value: Decimal) -> str:
    return f"${value:,.0f}"


def pending_approval(contracts: list[dict]) -> dict:
    """Contracts still waiting for approval, soonest end date first."""
    waiting = sorted(
        (c for c in contracts if c.get("status") == PENDING_APPROVAL),
        key=lambda c: c["end_date"] or date.max,
    )
    return {
        "count": len(waiting),
        "rows": [
            {
                "contract_id": c["contract_id"],
                "vendor": c["vendor"] or c["title"],
                "contract_type": c["contract_type"] or "Draft",
                "end_date": c["end_date"].isoformat() if c["end_date"] else "not set",
            }
            for c in waiting[:UPCOMING_LIMIT]
        ],
    }


def build_summary(contracts: list[dict]) -> dict:
    """Summarize contracts that carry a "state" and a numeric "value"."""
    dated = [c for c in contracts if c["state"] and c["value"] is not None]
    status_counts = {s: 0 for s in STATUS_ORDER}
    status_values = {s: Decimal(0) for s in STATUS_ORDER}
    for c in dated:
        label = c["state"]["label"]
        status_counts[label] += 1
        status_values[label] += Decimal(str(c["value"]))
    total_value = sum(status_values.values(), Decimal(0))

    upcoming = sorted(
        (c for c in dated if c["state"]["label"] != EXPIRED), key=lambda c: c["end_date"]
    )[:UPCOMING_LIMIT]

    return {
        "total": len(dated),
        "total_value": money(total_value),
        "status_counts": status_counts,
        "status_values": {s: money(v) for s, v in status_values.items()},
        "pending": pending_approval(contracts),
        "upcoming": [
            {
                "contract_id": c["contract_id"],
                "vendor": c["vendor"],
                "end_date": c["end_date"].isoformat(),
                "days_label": c["state"]["headline"],
                "status": c["state"]["label"],
            }
            for c in upcoming
        ],
    }
