"""Delete every contract and upload from the dev database (development only).

    python -m scripts.reset_contracts              asks you to type RESET first
    python -m scripts.reset_contracts --yes        no question
    python -m scripts.reset_contracts --backup F   write the backup to F

Use it when a migration needs an empty contracts table (for example 006), or to reload
the sample contracts through the upload page. It first writes every row of both tables
to a JSON backup file, then deletes uploads and contracts in one transaction and resets
the id counters, then removes the uploaded PDF files. The original sample PDFs and the
users and departments are never touched. All SQL lives in db/queries.py.

It refuses to run unless APP_ENV=development, so it cannot wipe a real database.
"""

import argparse
import json
import os
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from app.web import pdf_base_dir
from db import queries
from db.connection import get_connection

UPLOAD_SUBDIR = "uploads"


def _encode(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    raise TypeError(f"Cannot back up {type(value).__name__}")


def write_backup(data: dict, path: Path) -> None:
    """Write the backup and read it back, so a bad file stops the reset before any delete."""
    path.write_text(json.dumps(data, default=_encode, indent=1), encoding="utf-8")
    saved = json.loads(path.read_text(encoding="utf-8"))
    if {t: len(rows) for t, rows in saved.items()} != {t: len(rows) for t, rows in data.items()}:
        raise SystemExit(f"The backup at {path} does not match the data. Nothing was deleted.")


def remove_uploaded_files(stored_paths: list[str], base: Path) -> int:
    """Delete the uploaded PDFs named by the uploads table. Only files under base/uploads
    are touched, so the original sample PDFs and anything outside are never removed."""
    uploads_dir = (base / UPLOAD_SUBDIR).resolve()
    removed = 0
    for stored in stored_paths:
        if "\\" in stored or ".." in stored or not stored.startswith(f"{UPLOAD_SUBDIR}/"):
            continue
        target = (base / Path(*stored.split("/"))).resolve()
        if uploads_dir in target.parents and target.is_file():
            target.unlink()
            removed += 1
    for folder in sorted(uploads_dir.rglob("*"), key=lambda p: -len(p.parts)) if uploads_dir.is_dir() else []:
        if folder.is_dir():
            try:
                folder.rmdir()  # only if empty
            except OSError:
                pass
    return removed


def default_backup_path() -> Path:
    return Path.home() / f"contract-backup-{datetime.now():%Y%m%d-%H%M%S}.json"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Delete all contracts and uploads (development only).")
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    parser.add_argument("--backup", type=Path, help="where to write the backup (default: your home folder)")
    args = parser.parse_args(argv)

    if os.environ.get("APP_ENV") != "development":
        sys.exit("Refusing to reset: APP_ENV is not 'development'.")

    backup_path = args.backup or default_backup_path()
    with get_connection() as conn:
        cursor = conn.cursor()
        data = queries.export_contract_data(cursor)
        counts = {table: len(rows) for table, rows in data.items()}
        print(f"This will delete {counts['contracts']} contracts and {counts['contract_uploads']} uploads, "
              f"and the uploaded PDF files. The backup goes to {backup_path}.")
        if not args.yes and input("Type RESET to continue: ").strip() != "RESET":
            sys.exit("Cancelled. Nothing was changed.")
        write_backup(data, backup_path)
        try:
            queries.delete_all_contracts_and_uploads(cursor)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    removed = remove_uploaded_files([r["stored_path"] for r in data["contract_uploads"]], pdf_base_dir())
    print(f"Deleted {counts['contracts']} contracts and {counts['contract_uploads']} uploads, "
          f"removed {removed} uploaded files. Backup: {backup_path}")
    print("Next: python -m db.migrate")


if __name__ == "__main__":
    main()
