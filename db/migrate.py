"""Apply numbered migrations from db/migrations in order, once each.

    python -m db.migrate               apply pending migrations
    python -m db.migrate --seed-dev    also apply db/seed_dev.sql (APP_ENV=development only)

Applied scripts are recorded in schema_migrations and are never run again.
Scripts may contain `GO` on its own line to separate batches.
"""

import os
import re
import sys
from pathlib import Path

from db.connection import get_connection

DB_DIR = Path(__file__).parent
MIGRATIONS_DIR = DB_DIR / "migrations"
SEED_DEV = DB_DIR / "seed_dev.sql"

ENSURE_TRACKING_TABLE = """
IF OBJECT_ID(N'schema_migrations', N'U') IS NULL
    CREATE TABLE schema_migrations (
        filename   NVARCHAR(255) NOT NULL PRIMARY KEY,
        applied_at DATETIME2     NOT NULL DEFAULT SYSUTCDATETIME()
    )
"""


def _batches(script: str) -> list[str]:
    parts = re.split(r"^\s*GO\s*$", script, flags=re.IGNORECASE | re.MULTILINE)
    return [p for p in (part.strip() for part in parts) if p]


def _run_script(cursor, path: Path) -> None:
    for batch in _batches(path.read_text(encoding="utf-8")):
        cursor.execute(batch)


def migrate() -> list[str]:
    applied_now = []
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(ENSURE_TRACKING_TABLE)
        conn.commit()
        done = {
            r.filename for r in cursor.execute("SELECT filename FROM schema_migrations")
        }
        for path in sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql")):
            if path.name in done:
                continue
            try:
                _run_script(cursor, path)
                cursor.execute(
                    "INSERT INTO schema_migrations (filename) VALUES (?)", path.name
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            applied_now.append(path.name)
    return applied_now


def seed_dev() -> None:
    if os.environ.get("APP_ENV") != "development":
        sys.exit("Refusing to seed: APP_ENV is not 'development'.")
    with get_connection() as conn:
        _run_script(conn.cursor(), SEED_DEV)
        conn.commit()


if __name__ == "__main__":
    for name in migrate():
        print(f"applied {name}")
    if "--seed-dev" in sys.argv[1:]:
        seed_dev()
        print("applied seed_dev.sql")
