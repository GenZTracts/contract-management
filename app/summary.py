"""Headline numbers for the contracts page."""

from datetime import date, timedelta
from decimal import Decimal

DUE_SOON_DAYS = 30


# Row states for the contracts table. Unlike the summary counts, each contract
# gets exactly one: active here means more than 30 days left.
STATE_LABELS = {"active": "Active", "due_soon": "Due soon", "expired": "Expired"}


def contract_state(end_date: date, today: date) -> str:
    """'expired', 'due_soon' (today through today + 30 days) or 'active'."""
    if end_date < today:
        return "expired"
    if end_date <= today + timedelta(days=DUE_SOON_DAYS):
        return "due_soon"
    return "active"


def contract_summary(contracts: list[dict], today: date) -> dict:
    """Count active, due soon and expired contracts, and total their value.

    Same rules as the dashboard SQL query:
    - active:   end date after today
    - due soon: end date from today through today + 30 days (also counted as active,
                except a contract ending today, which is due soon only)
    - expired:  end date before today
    """
    due_soon_end = today + timedelta(days=DUE_SOON_DAYS)
    return {
        "active": sum(1 for c in contracts if c["end_date"] > today),
        "due_soon": sum(1 for c in contracts if today <= c["end_date"] <= due_soon_end),
        "expired": sum(1 for c in contracts if c["end_date"] < today),
        "total_spending": sum((c["value"] for c in contracts), Decimal(0)),
        "due_soon_days": DUE_SOON_DAYS,
    }
