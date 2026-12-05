"""Load sample_contracts/answer_key.csv into the contracts table.

    python -m scripts.load_sample_contracts

All rows go in one transaction: any failure rolls everything back.
Rows whose pdf_path already exists are skipped. Development only.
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
ADMIN_NAME = "Seed Admin"


def parse_auto_renew(text: str) -> int:
    value = text.strip().lower()
    if value == "yes":
        return 1
    if value == "no":
        return 0
    raise ValueError(f"auto_renew must be 'yes' or 'no', got {text!r}")


def parse_notice_period(text: str) -> int | None:
    text = text.strip()
    return int(text) if text else None


def build_title(counterparty: str, contract_type: str) -> str:
    return f"{counterparty}, {contract_type}"


def load_rows(cursor, rows: list[dict]) -> tuple[int, int]:
    """Insert rows using the given cursor. Does not commit. Returns (inserted, skipped)."""
    admin_id = queries.get_or_create_user(cursor, ADMIN_EMAIL, ADMIN_NAME, "Admin")
    inserted = skipped = 0
    for row in rows:
        pdf_path = row["filename"]
        if queries.contract_exists_by_pdf_path(cursor, pdf_path):
            skipped += 1
            continue
        queries.insert_contract(
            cursor,
            title=build_title(row["counterparty"], row["contract_type"]),
            department_id=queries.get_or_create_department(cursor, row["department"]),
            created_by=admin_id,
            status="Approved",
            counterparty=row["counterparty"],
            contract_type=row["contract_type"],
            services=row["services"],
            start_date=date.fromisoformat(row["start_date"]),
            end_date=date.fromisoformat(row["end_date"]),
            auto_renew=parse_auto_renew(row["auto_renew"]),
            notice_period_days=parse_notice_period(row["notice_period_days"]),
            value=Decimal(row["value"]),
            pdf_path=pdf_path,
        )
        inserted += 1
    return inserted, skipped


def main() -> None:
    if os.environ.get("APP_ENV") != "development":
        sys.exit("Refusing to load: APP_ENV is not 'development'.")
    with CSV_PATH.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    conn = get_connection()
    try:
        inserted, skipped = load_rows(conn.cursor(), rows)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    print(f"Inserted: {inserted}, skipped: {skipped}")


if __name__ == "__main__":
    main()
