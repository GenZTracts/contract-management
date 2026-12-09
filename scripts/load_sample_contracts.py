"""Load the 20 synthetic sample contracts from sample_contracts/answer_key.csv.

    python -m scripts.load_sample_contracts

DEVELOPMENT ONLY: refuses to run unless APP_ENV=development.
All rows go in one transaction. Rows whose pdf_path is already in the
contracts table are skipped, so the script is safe to run more than once.
"""

import csv
import os
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

from db.connection import get_connection
from db.queries import (
    contract_pdf_path_exists,
    get_or_create_department_id,
    get_or_create_user_id,
    insert_contract,
)

ANSWER_KEY = (
    Path(__file__).resolve().parent.parent / "sample_contracts" / "answer_key.csv"
)

SEED_ADMIN_EMAIL = "seed.admin@example.test"
SEED_ADMIN_NAME = "Seed Admin"
SEED_ADMIN_ROLE = "Superadmin"
STATUS = "Approved"

_AUTO_RENEW = {"yes": 1, "no": 0}


def parse_row(row: dict) -> dict:
    """Turn one CSV row into contract values (without department or user ids)."""
    filename = row["filename"]
    auto_renew_text = row["auto_renew"].strip().lower()
    if auto_renew_text not in _AUTO_RENEW:
        raise ValueError(
            f"{filename}: auto_renew must be 'yes' or 'no', got {row['auto_renew']!r}"
        )
    notice = row["notice_period_days"].strip()
    return {
        "title": f"{row['counterparty']}, {row['contract_type']}",
        "status": STATUS,
        "pdf_path": filename,
        "department": row["department"],
        "counterparty": row["counterparty"],
        "contract_type": row["contract_type"],
        "services": row["services"],
        "start_date": date.fromisoformat(row["start_date"]),
        "end_date": date.fromisoformat(row["end_date"]),
        "auto_renew": _AUTO_RENEW[auto_renew_text],
        "notice_period_days": int(notice) if notice else None,
        "value": Decimal(row["value"]),
    }


def read_answer_key(path: Path = ANSWER_KEY) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as f:
        return [parse_row(row) for row in csv.DictReader(f)]


def load(cursor, contracts: list[dict]) -> tuple[int, int]:
    """Insert contracts that are not loaded yet. Returns (inserted, skipped).

    Does not commit; the caller owns the transaction.
    """
    admin_id = get_or_create_user_id(
        cursor, SEED_ADMIN_EMAIL, SEED_ADMIN_NAME, SEED_ADMIN_ROLE
    )
    department_ids: dict[str, int] = {}
    seen: set[str] = set()
    inserted = skipped = 0
    for contract in contracts:
        pdf_path = contract["pdf_path"]
        if pdf_path in seen or contract_pdf_path_exists(cursor, pdf_path):
            skipped += 1
            continue
        seen.add(pdf_path)
        name = contract["department"]
        if name not in department_ids:
            department_ids[name] = get_or_create_department_id(cursor, name)
        insert_contract(
            cursor,
            {**contract, "department_id": department_ids[name], "created_by": admin_id},
        )
        inserted += 1
    return inserted, skipped


def main() -> None:
    if os.environ.get("APP_ENV") != "development":
        sys.exit("Refusing to load sample contracts: APP_ENV is not 'development'.")
    contracts = read_answer_key()
    conn = get_connection()
    try:
        inserted, skipped = load(conn.cursor(), contracts)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    print(f"Inserted {inserted}, skipped {skipped}.")


if __name__ == "__main__":
    main()
