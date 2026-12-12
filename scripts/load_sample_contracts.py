"""Load sample_contracts/answer_key.csv into the contracts table.

    python -m scripts.load_sample_contracts

All rows go in one transaction. Rows whose pdf_path already exists are skipped.
Synthetic data only. All SQL lives in db/queries.py.
"""

import csv
import hashlib
from datetime import date
from decimal import Decimal
from pathlib import Path

from db import queries
from db.connection import get_connection

CSV_PATH = Path(__file__).parent.parent / "sample_contracts" / "answer_key.csv"
ADMIN_EMAIL = "seed.admin@example.test"
ADMIN_NAME = "Seed Admin"
ADMIN_ROLE = "Contract Admin"
STATUS = "Approved"


def convert_row(row: dict) -> dict:
    """Turn one CSV row into the values for one contracts row."""
    yes_no = row["auto_renew"].strip().lower()
    if yes_no not in ("yes", "no"):
        raise ValueError(
            f"{row['filename']}: auto_renew must be yes or no, got {yes_no!r}"
        )
    notice = row["notice_period_days"].strip()
    return {
        "title": f"{row['counterparty']}, {row['contract_type']}",
        "department": row["department"],
        "status": STATUS,
        "vendor": row["counterparty"],  # the CSV answer key calls this column counterparty
        "contract_type": row["contract_type"],
        "services": row["services"],
        "start_date": date.fromisoformat(row["start_date"]),
        "end_date": date.fromisoformat(row["end_date"]),
        "auto_renew": 1 if yes_no == "yes" else 0,
        "notice_period_days": int(notice) if notice else None,
        "value": Decimal(row["value"]),
        "pdf_path": row["filename"],
        "file_hash": file_hash(CSV_PATH.parent / row["filename"]),
    }


def file_hash(path: Path) -> str | None:
    """The SHA-256 of a sample PDF, or None if the file is not there."""
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def read_rows(path: Path = CSV_PATH) -> list[dict]:
    with path.open(newline="", encoding="utf-8-sig") as f:
        return [convert_row(r) for r in csv.DictReader(f)]


def load(conn, rows: list[dict]) -> tuple[int, int]:
    """Insert rows in one transaction. Returns (inserted, skipped)."""
    inserted = skipped = 0
    cursor = conn.cursor()
    try:
        admin_id = queries.get_or_create_user_id(
            cursor, ADMIN_EMAIL, ADMIN_NAME, ADMIN_ROLE
        )
        for row in rows:
            department_id = queries.get_or_create_department_id(
                cursor, row["department"]
            )
            if queries.contract_exists_by_pdf_path(cursor, row["pdf_path"]):
                if row["file_hash"]:  # rows loaded before file hashes existed
                    queries.set_file_hash_if_missing(
                        cursor, row["pdf_path"], row["file_hash"]
                    )
                skipped += 1
                continue
            values = {k: v for k, v in row.items() if k != "department"}
            queries.insert_contract(
                cursor, department_id=department_id, created_by=admin_id, **values
            )
            inserted += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return inserted, skipped


def main() -> None:
    rows = read_rows()
    with get_connection() as conn:
        inserted, skipped = load(conn, rows)
    print(f"Inserted {inserted} rows, skipped {skipped} rows.")


if __name__ == "__main__":
    main()
