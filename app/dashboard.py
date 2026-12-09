"""Numbers for the home page. Pure functions, no database access."""

from decimal import Decimal

from app.contract_status import ACTIVE, COMING_DUE, EXPIRED

STATUS_ORDER = (EXPIRED, COMING_DUE, ACTIVE)
UPCOMING_LIMIT = 5

# The contracts table already has a status column for approval. Contracts waiting
# for approval carry this exact value; none are loaded yet, so the count is zero.
PENDING_APPROVAL = "Pending Approval"


def money(value: Decimal) -> str:
    return f"${value:,.0f}"


def pending_approval(contracts: list[dict]) -> dict:
    """Contracts whose approval status is 'Pending Approval', soonest end date first."""
    waiting = sorted(
        (c for c in contracts if c.get("approval_status") == PENDING_APPROVAL),
        key=lambda c: c["end_date"],
    )
    return {
        "count": len(waiting),
        "rows": [
            {
                "contract_id": c["contract_id"],
                "vendor": c["vendor"],
                "contract_type": c["contract_type"],
                "end_date": c["end_date"].isoformat(),
            }
            for c in waiting[:UPCOMING_LIMIT]
        ],
    }


def build_summary(contracts: list[dict]) -> dict:
    """Summarize contracts that already carry a 'status' and 'days_label'."""
    status_counts = {s: 0 for s in STATUS_ORDER}
    status_values = {s: Decimal(0) for s in STATUS_ORDER}
    for c in contracts:
        status_counts[c["status"]] += 1
        status_values[c["status"]] += c["value"]
    total_value = sum(status_values.values(), Decimal(0))

    upcoming = sorted(
        (c for c in contracts if c["status"] != EXPIRED), key=lambda c: c["end_date"]
    )[:UPCOMING_LIMIT]

    return {
        "total": len(contracts),
        "total_value": money(total_value),
        "status_counts": status_counts,
        "status_values": {s: money(v) for s, v in status_values.items()},
        "pending": pending_approval(contracts),
        "upcoming": [
            {
                "contract_id": c["contract_id"],
                "vendor": c["vendor"],
                "end_date": c["end_date"].isoformat(),
                "days_label": c["days_label"],
                "status": c["status"],
            }
            for c in upcoming
        ],
    }
