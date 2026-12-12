"""Numbers for the Home tab (written by Aditi). Pure functions, no database access.

Each contract arrives from app/main.py with_status(): "state" holds the status label
("Expired", "Coming due" or "Active") and the "headline" such as "12 days left".
The Home tab is limited to what the signed-in person may see before it gets here.
"""

from datetime import date
from decimal import Decimal

EXPIRED, COMING_DUE, ACTIVE = "Expired", "Coming due", "Active"
STATUS_ORDER = (EXPIRED, COMING_DUE, ACTIVE)
PENDING_LIMIT = 5

# A contract waiting for approval carries this value in the contracts.status column.
PENDING_APPROVAL = "Draft"
# Only an approved contract counts in the totals. A Draft or a Rejected one is not yet
# (or never will be) a real contract.
APPROVED = "Approved"


def money(value: Decimal) -> str:
    return f"${value:,.0f}"


HIGH, MEDIUM, LOW = "High", "Medium", "Low"
HIGH_WITHIN_DAYS, MEDIUM_WITHIN_DAYS = 60, 180


def deadline_info(end_date: date | None, today: date) -> dict:
    """Deadline text and priority. The deadline is the contract's end date: the sooner it
    is (or the more overdue), the higher the priority. No end date is the lowest."""
    if end_date is None:
        return {"priority": LOW, "rank": 3, "deadline": "Not set", "days_text": ""}
    days = (end_date - today).days
    priority = HIGH if days <= HIGH_WITHIN_DAYS else MEDIUM if days <= MEDIUM_WITHIN_DAYS else LOW
    if days < 0:
        text = f"{-days} days overdue" if days < -1 else "1 day overdue"
    else:
        text = "Due today" if days == 0 else f"{days} day{'s' if days != 1 else ''} left"
    return {
        "priority": priority,
        "rank": (HIGH, MEDIUM, LOW).index(priority),
        "deadline": end_date.strftime("%b %d, %Y"),
        "days_text": text,
        "days": days,
    }


def pending_approval(contracts: list[dict], today: date | None = None) -> dict:
    """Contracts still waiting for approval, highest priority (soonest deadline) first."""
    today = today or date.today()
    waiting = sorted(
        (c for c in contracts if c.get("status") == PENDING_APPROVAL),
        key=lambda c: c["end_date"] or date.max,
    )
    return {
        "count": len(waiting),
        "rows": [
            {
                "contract_id": c["contract_id"],
                "title": c["title"],
                "vendor": c["vendor"] or "",
                "contract_type": c["contract_type"] or "Draft",
                "end_date": c["end_date"].isoformat() if c["end_date"] else "not set",
                **deadline_info(c["end_date"], today),
            }
            for c in waiting[:PENDING_LIMIT]
        ],
    }


def build_summary(contracts: list[dict], today: date | None = None) -> dict:
    """Summarize contracts that carry a "state" and a numeric "value". The totals count
    Approved contracts only; the "pending" list is where Drafts are shown."""
    dated = [
        c
        for c in contracts
        if c["state"] and c["value"] is not None and c.get("status") == APPROVED
    ]
    status_counts = {s: 0 for s in STATUS_ORDER}
    status_values = {s: Decimal(0) for s in STATUS_ORDER}
    for c in dated:
        label = c["state"]["label"]
        status_counts[label] += 1
        status_values[label] += Decimal(str(c["value"]))
    total_value = sum(status_values.values(), Decimal(0))

    return {
        "total": len(dated),
        "total_value": money(total_value),
        "status_counts": status_counts,
        "status_values": {s: money(v) for s, v in status_values.items()},
        "pending": pending_approval(contracts, today),
    }
