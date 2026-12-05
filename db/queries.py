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


def _read_contracts(csv_path: Path | None = None) -> list[dict]:
    """Read the five table fields from the CSV, unsorted. Missing file -> []."""
    path = csv_path or ANSWER_KEY_CSV
    try:
        with open(path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    except FileNotFoundError:
        return []
    return [
        {
            "department": r["department"],
            "contract_type": r["contract_type"],
            "vendor": r["counterparty"],
            "end_date": date.fromisoformat(r["end_date"]),
            "value": Decimal(r["value"]),
        }
        for r in rows
    ]


EXPIRING_WINDOW_DAYS = 30


def contract_status_counts(
    csv_path: Path | None = None, today: date | None = None
) -> dict:
    """Count contracts by status. The three groups never overlap.

    expired:  end date before today
    expiring: end date from today through today + 30 days
    active:   end date more than 30 days after today
    """
    today = today or date.today()
    cutoff = today + timedelta(days=EXPIRING_WINDOW_DAYS)
    counts = {"active": 0, "expiring": 0, "expired": 0}
    for c in _read_contracts(csv_path):
        if c["end_date"] < today:
            counts["expired"] += 1
        elif c["end_date"] <= cutoff:
            counts["expiring"] += 1
        else:
            counts["active"] += 1
    return counts


def spend_by_department(csv_path: Path | None = None) -> list[dict]:
    """Total contract value per department, largest first."""
    totals: dict[str, Decimal] = {}
    for c in _read_contracts(csv_path):
        totals[c["department"]] = totals.get(c["department"], Decimal(0)) + c["value"]
    rows = [{"department": d, "total": t} for d, t in totals.items()]
    rows.sort(key=lambda r: (-r["total"], r["department"].lower()))
    return rows


SORT_COLUMNS = ("department", "contract_type", "vendor", "end_date", "value")
DEFAULT_SORT = "end_date"
DEFAULT_ORDER = "asc"


def list_contracts_for_table(
    csv_path: Path | None = None,
    sort: str = DEFAULT_SORT,
    order: str = DEFAULT_ORDER,
) -> list[dict]:
    """Return department, contract type, vendor, end date and value per contract.

    `sort` must be one of SORT_COLUMNS and `order` "asc" or "desc"; anything else
    falls back to the defaults (end date, soonest first). Ties are ordered by
    vendor name, then end date. Returns an empty list if the file is missing.
    """
    if sort not in SORT_COLUMNS:
        sort = DEFAULT_SORT
    if order not in ("asc", "desc"):
        order = DEFAULT_ORDER
    contracts = _read_contracts(csv_path)

    def key(c):
        v = c[sort]
        return v.lower() if isinstance(v, str) else v

    # Two passes keep the tie-break (vendor, end date) ascending in both directions.
    contracts.sort(key=lambda c: (c["vendor"].lower(), c["end_date"]))
    contracts.sort(key=key, reverse=(order == "desc"))
    return contracts
