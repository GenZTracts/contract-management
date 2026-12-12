"""Record the SHA-256 of every existing contract's PDF, so the same file cannot be
uploaded again as a new contract.

    python -m scripts.backfill_file_hashes

Run it once after migration 042, and again whenever contracts were loaded some other way.
It reads each stored PDF from PDF_BASE_DIR and fills in only the hashes that are empty:
nothing else is changed, so it is safe to run on a real database and safe to run twice.
A contract whose PDF is missing, or whose file is identical to another contract's, is
listed and left alone for a person to look at.
"""

import hashlib
import os
from pathlib import Path

from db import queries
from db.connection import get_connection


def backfill(conn, folder: Path) -> dict:
    """Fill in the missing hashes. Returns counts and the contracts that need a look."""
    done, missing, duplicates = 0, [], []
    cursor = conn.cursor()
    try:
        for contract_id, pdf_path in queries.contracts_missing_file_hash(cursor):
            path = (folder / pdf_path).resolve()
            if folder.resolve() not in path.parents or not path.is_file():
                missing.append(contract_id)
                continue
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if queries.set_file_hash_by_id(cursor, contract_id, digest):
                done += 1
            else:
                duplicates.append(contract_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"done": done, "missing": missing, "duplicates": duplicates}


def main() -> None:
    folder = os.environ.get("PDF_BASE_DIR")
    if not folder:
        raise SystemExit("Set PDF_BASE_DIR to the folder that holds the contract PDFs.")
    with get_connection() as conn:
        result = backfill(conn, Path(folder))
    print(f"Hashed {result['done']} contracts.")
    if result["missing"]:
        print(f"PDF file not found for contracts: {result['missing']}")
    if result["duplicates"]:
        print(f"Same file as another contract (check these): {result['duplicates']}")


if __name__ == "__main__":
    main()
