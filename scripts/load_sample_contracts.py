"""Load sample_contracts/answer_key.csv into the contracts table (synthetic data only).

    python -m scripts.load_sample_contracts

All rows go in one transaction: a failure leaves nothing half loaded.
Rows whose pdf_path already exists are skipped, so the script is safe to re-run.
All SQL lives in db/queries.py.
"""

import csv
import os
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

from db import queries
from db.connection import get_connection

CSV_PATH = (
    Path(__file__).resolve().parent.parent / "sample_contracts" / "answer_key.csv"
)
ADMIN_EMAIL = "seed.admin@example.test"
ADMIN_DISPLAY_NAME = "Seed Admin"
ADMIN_ROLE = "Admin"


def _yes_no_to_bit(text: str) -> int:
    value = text.strip().lower()
    if value == "yes":
        return 1
    if value == "no":
        return 0
    raise ValueError(f"auto_renew must be 'yes' or 'no', got {text!r}")


def row_to_contract(row: dict) -> dict:
    """Convert one CSV row to the values for a contracts row (no database access)."""
    notice = row["notice_period_days"].strip()
    return {
        "title": f"{row['counterparty']}, {row['contract_type']}",
        "status": "Approved",
        "counterparty": row["counterparty"],
        "contract_type": row["contract_type"],
        "services": row["services"],
        "start_date": date.fromisoformat(row["start_date"]),
        "end_date": date.fromisoformat(row["end_date"]),
        "auto_renew": _yes_no_to_bit(row["auto_renew"]),
        "notice_period_days": int(notice) if notice else None,
        "value": Decimal(row["value"]),
        "pdf_path": row["filename"],
        "department": row["department"],
    }


def read_contracts(path: Path = CSV_PATH) -> list[dict]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        return [row_to_contract(row) for row in csv.DictReader(f)]


def load(contracts: list[dict], conn) -> tuple[int, int]:
    """Insert contracts in one transaction. Returns (inserted, skipped)."""
    cursor = conn.cursor()
    inserted = skipped = 0
    department_ids: dict[str, int] = {}
    admin_id = None
    try:
        for contract in contracts:
            if queries.contract_exists_by_pdf_path(cursor, contract["pdf_path"]):
                skipped += 1
                continue
            if admin_id is None:
                admin_id = queries.get_or_create_user(
                    cursor, ADMIN_EMAIL, ADMIN_DISPLAY_NAME, ADMIN_ROLE
                )
            department = contract["department"]
            if department not in department_ids:
                department_ids[department] = queries.get_or_create_department(
                    cursor, department
                )
            values = {k: v for k, v in contract.items() if k != "department"}
            queries.insert_contract(
                cursor,
                department_id=department_ids[department],
                created_by=admin_id,
                **values,
            )
            inserted += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return inserted, skipped


def main() -> int:
    if os.environ.get("APP_ENV") != "development":
        print("Refusing to load sample data: APP_ENV is not 'development'.")
        return 1
    contracts = read_contracts()
    conn = get_connection()
    try:
        inserted, skipped = load(contracts, conn)
    finally:
        conn.close()
    print(f"inserted {inserted}, skipped {skipped}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
