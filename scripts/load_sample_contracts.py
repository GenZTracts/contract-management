"""Load sample_contracts/answer_key.csv into the contracts table (development only).

    python -m scripts.load_sample_contracts

Run `python -m db.migrate --seed-dev` first. Safe to run twice: a row whose
pdf_path already exists is skipped. The whole load is one transaction.
All SQL lives in db/queries.py; this script only calls those functions.
"""

import csv
import hashlib
import os
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

from db import queries
from db.connection import get_connection

ANSWER_KEY = Path(__file__).resolve().parent.parent / "sample_contracts" / "answer_key.csv"
SEED_ADMIN_EMAIL = "seed.admin@example.test"


def load(rows: list[dict], cursor) -> tuple[int, int]:
    """Insert rows using cursor. Returns (inserted, skipped)."""
    created_by = queries.get_user_id_by_email(cursor, SEED_ADMIN_EMAIL)
    if created_by is None:
        raise SystemExit("Seed admin user not found. Run: python -m db.migrate --seed-dev")

    inserted = skipped = 0
    for row in rows:
        if queries.contract_exists(cursor, row["filename"]):
            skipped += 1
            continue
        department_id = queries.get_department_id_by_name(cursor, row["department"])
        if department_id is None:
            raise SystemExit(
                f"Department not found: {row['department']!r}. "
                "Run: python -m db.migrate --seed-dev"
            )
        notice = row["notice_period_days"]
        queries.insert_contract(
            cursor,
            title=f"{row['counterparty']}, {row['contract_type']}",
            department_id=department_id,
            created_by=created_by,
            status="Approved",
            counterparty=row["counterparty"],
            contract_type=row["contract_type"],
            services=row["services"],
            start_date=date.fromisoformat(row["start_date"]),
            end_date=date.fromisoformat(row["end_date"]),
            auto_renew=row["auto_renew"].strip().lower() == "yes",
            notice_period_days=int(notice) if notice.strip() else None,
            value=Decimal(row["value"]),
            pdf_path=row["filename"],
            file_sha256=hashlib.sha256((ANSWER_KEY.parent / row["filename"]).read_bytes()).hexdigest(),
        )
        inserted += 1
    return inserted, skipped


def main() -> None:
    if os.environ.get("APP_ENV") != "development":
        sys.exit("Refusing to load: APP_ENV is not 'development'.")
    with ANSWER_KEY.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            inserted, skipped = load(rows, cursor)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    print(f"Inserted {inserted} contracts, skipped {skipped} already loaded.")


if __name__ == "__main__":
    main()
