"""Create one synthetic user per role for development.

    python -m scripts.create_dev_users

Needs APP_ENV=development and DEV_USER_PASSWORD in .env. Run
`python -m db.migrate --seed-dev` first (it creates the departments).
Safe to run twice: an existing user (matched by email) is updated and its
password is reset to the current DEV_USER_PASSWORD. The whole run is one
transaction. The password is hashed with argon2; the plain password is never
printed or stored. All SQL lives in db/queries.py.
"""

import os
import sys

from app.auth import hash_password
from db import queries
from db.connection import get_connection

MIN_PASSWORD_LENGTH = 12

# (email, display name, role, department name or None). Synthetic data only.
DEV_USERS = [
    ("dev.admin@example.test", "Dev Admin", "Admin", None),
    ("dev.legal@example.test", "Dev Legal", "Legal", None),
    ("dev.finance@example.test", "Dev Finance", "Finance", None),
    ("dev.head@example.test", "Dev Department Head", "Department Head", "Synthetic Cardiology"),
    ("dev.employee@example.test", "Dev Employee", "Employee", "Synthetic Cardiology"),
    ("dev.employee.radiology@example.test", "Dev Radiology Employee", "Employee", "Synthetic Radiology"),
]


def create_users(cursor, password: str) -> tuple[int, int]:
    """Create or update the dev users using cursor. Returns (created, updated)."""
    created = updated = 0
    for email, display_name, role, department in DEV_USERS:
        department_id = None
        if department is not None:
            department_id = queries.get_department_id_by_name(cursor, department)
            if department_id is None:
                raise SystemExit(
                    f"Department not found: {department!r}. "
                    "Run: python -m db.migrate --seed-dev"
                )
        password_hash = hash_password(password)
        user_id = queries.get_user_id_by_email(cursor, email)
        if user_id is None:
            queries.insert_user(
                cursor,
                email=email,
                display_name=display_name,
                role=role,
                department_id=department_id,
                password_hash=password_hash,
            )
            created += 1
        else:
            queries.update_user(
                cursor,
                user_id,
                display_name=display_name,
                role=role,
                department_id=department_id,
                password_hash=password_hash,
            )
            updated += 1
    return created, updated


def main() -> None:
    if os.environ.get("APP_ENV") != "development":
        sys.exit("Refusing to run: APP_ENV is not 'development'.")
    password = os.environ.get("DEV_USER_PASSWORD", "")
    if len(password) < MIN_PASSWORD_LENGTH:
        sys.exit(
            f"Set DEV_USER_PASSWORD in .env (at least {MIN_PASSWORD_LENGTH} characters)."
        )
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            created, updated = create_users(cursor, password)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    print(f"Dev users: {created} created, {updated} updated.")


if __name__ == "__main__":
    main()
