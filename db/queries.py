"""All SQL for the application lives in the db folder.

Department visibility rules will be written once, here, and nowhere else.
Every query is parameterized; never build SQL from user input.
"""

import csv
from datetime import date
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


def list_contracts_for_table(csv_path: Path | None = None) -> list[dict]:
    """Return department, contract type, vendor, end date and value per contract.

    Sorted by end date, soonest first; ties are ordered by vendor name.
    Returns an empty list if the file is missing.
    """
    path = csv_path or ANSWER_KEY_CSV
    try:
        with open(path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    except FileNotFoundError:
        return []
    contracts = [
        {
            "department": r["department"],
            "contract_type": r["contract_type"],
            "vendor": r["counterparty"],
            "end_date": date.fromisoformat(r["end_date"]),
            "value": Decimal(r["value"]),
        }
        for r in rows
    ]
    contracts.sort(key=lambda c: (c["end_date"], c["vendor"]))
    return contracts
