"""Load sample_contracts/answer_key.csv into the contracts table.

    python -m scripts.load_sample_contracts

All rows go in one transaction. Rows whose pdf_path already exists are skipped.
All SQL lives in db/queries.py.
"""

import csv
from datetime import date
from decimal import Decimal
from pathlib import Path

from db import queries
from db.connection import get_connection

CSV_PATH = Path(__file__).resolve().parent.parent / "sample_contracts" / "answer_key.csv"
ADMIN_EMAIL = "seed.admin@example.test"
ADMIN_NAME = "Seed Admin"


def _row_to_contract(row: dict) -> dict:
    notice = row["notice_period_days"].strip()
    return {
        "title": f"{row['counterparty']}, {row['contract_type']}",
        "status": "Approved",
        "counterparty": row["counterparty"],
        "contract_type": row["contract_type"],
        "services": row["services"],
        "start_date": date.fromisoformat(row["start_date"]),
        "end_date": date.fromisoformat(row["end_date"]),
        "auto_renew": 1 if row["auto_renew"].strip().lower() == "yes" else 0,
        "notice_period_days": int(notice) if notice else None,
        "value": Decimal(row["value"]),
        "pdf_path": row["filename"],
    }


def load(conn, rows: list[dict]) -> tuple[int, int]:
    """Insert rows using conn without committing. Returns (inserted, skipped)."""
    admin_id = queries.get_user_id_by_email(conn, ADMIN_EMAIL)
    if admin_id is None:
        admin_id = queries.insert_user(conn, ADMIN_EMAIL, ADMIN_NAME, "Admin")

    department_ids: dict[str, int] = {}
    inserted = skipped = 0
    for row in rows:
        contract = _row_to_contract(row)
        if queries.contract_exists_by_pdf_path(conn, contract["pdf_path"]):
            skipped += 1
            continue
        name = row["department"]
        if name not in department_ids:
            dept_id = queries.get_department_id_by_name(conn, name)
            if dept_id is None:
                dept_id = queries.insert_department(conn, name)
            department_ids[name] = dept_id
        queries.insert_contract(
            conn,
            department_id=department_ids[name],
            created_by=admin_id,
            **contract,
        )
        inserted += 1
    return inserted, skipped


def main() -> None:
    with CSV_PATH.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    conn = get_connection()
    try:
        conn.autocommit = False
        inserted, skipped = load(conn, rows)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    print(f"Inserted: {inserted}, skipped: {skipped}")


if __name__ == "__main__":
    main()
