"""All SQL for the application lives in the db folder.

Department visibility rules will be written once, here, and nowhere else.
Every query is parameterized; never build SQL from user input.
"""

import csv
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from db.connection import get_connection


def get_first_department() -> dict | None:
    """Read one row to prove the database connection works."""
    sql = "SELECT TOP (1) department_id, name FROM departments ORDER BY department_id"
    with get_connection() as conn:
        row = conn.cursor().execute(sql).fetchone()
    if row is None:
        return None
    return {"department_id": row.department_id, "name": row.name}


# --- Contracts table page ----------------------------------------------------
# Temporary stand-in: reads the synthetic answer key CSV. Replace the body with
# a parameterized SQL Server query (ORDER BY end_date ASC, counterparty ASC) and
# apply the department visibility rules here when the page moves to the database.

ANSWER_KEY_CSV = (
    Path(__file__).resolve().parent.parent / "sample_contracts" / "answer_key.csv"
)


# --- Department visibility (the one place this rule is written) ---------------
# Legal, Finance and Admin see every department. Everyone else sees only their
# own department, and sees nothing if they have none.

ALL_DEPARTMENT_ROLES = frozenset({"Legal", "Finance", "Admin"})


def visible_departments(user: dict) -> list[str] | None:
    """Department names this user may see. None means every department."""
    if user["role"] in ALL_DEPARTMENT_ROLES:
        return None
    name = user.get("department_name")
    return [name] if name else []


def _read_contracts(
    csv_path: Path | None = None, departments: list[str] | None = None
) -> list[dict]:
    """Read the five table fields from the CSV, unsorted. Missing file -> [].

    `departments` limits the rows to those departments; None means no limit.
    """
    path = csv_path or ANSWER_KEY_CSV
    try:
        with open(path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    except FileNotFoundError:
        return []
    allowed = None if departments is None else set(departments)
    return [
        {
            "department": r["department"],
            "contract_type": r["contract_type"],
            "vendor": r["counterparty"],
            "end_date": date.fromisoformat(r["end_date"]),
            "value": Decimal(r["value"]),
        }
        for r in rows
        if allowed is None or r["department"] in allowed
    ]


EXPIRING_WINDOW_DAYS = 30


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


STATUS_RANK = {"Expired": 0, "Expiring": 1, "Active": 2}


def contract_status_counts(
    csv_path: Path | None = None,
    today: date | None = None,
    departments: list[str] | None = None,
) -> dict:
    """Count contracts by status. The three groups never overlap.

    expired:  end date before today
    expiring: end date from today through today + 30 days
    active:   end date more than 30 days after today
    """
    today = today or date.today()
    counts = {"active": 0, "expiring": 0, "expired": 0}
    for c in _read_contracts(csv_path, departments):
        counts[contract_status(c["end_date"], today).lower()] += 1
    return counts


def spend_by_department(
    csv_path: Path | None = None, departments: list[str] | None = None
) -> list[dict]:
    """Total contract value per department, largest first."""
    totals: dict[str, Decimal] = {}
    for c in _read_contracts(csv_path, departments):
        totals[c["department"]] = totals.get(c["department"], Decimal(0)) + c["value"]
    rows = [{"department": d, "total": t} for d, t in totals.items()]
    rows.sort(key=lambda r: (-r["total"], r["department"].lower()))
    return rows


SORT_COLUMNS = ("department", "contract_type", "vendor", "end_date", "status", "value")
DEFAULT_SORT = "end_date"
DEFAULT_ORDER = "asc"


def list_contracts_for_table(
    csv_path: Path | None = None,
    sort: str = DEFAULT_SORT,
    order: str = DEFAULT_ORDER,
    departments: list[str] | None = None,
    today: date | None = None,
) -> list[dict]:
    """Return department, contract type, vendor, end date, status and value.

    `sort` must be one of SORT_COLUMNS and `order` "asc" or "desc"; anything else
    falls back to the defaults (end date, soonest first). Ties are ordered by
    vendor name, then end date. Returns an empty list if the file is missing.
    """
    if sort not in SORT_COLUMNS:
        sort = DEFAULT_SORT
    if order not in ("asc", "desc"):
        order = DEFAULT_ORDER
    contracts = _read_contracts(csv_path, departments)
    today = today or date.today()
    for c in contracts:
        c["status"] = contract_status(c["end_date"], today)

    def key(c):
        if sort == "status":  # Expired, then Expiring, then Active
            return STATUS_RANK[c["status"]]
        v = c[sort]
        return v.lower() if isinstance(v, str) else v

    # Two passes keep the tie-break (vendor, end date) ascending in both directions.
    contracts.sort(key=lambda c: (c["vendor"].lower(), c["end_date"]))
    contracts.sort(key=key, reverse=(order == "desc"))
    return contracts
