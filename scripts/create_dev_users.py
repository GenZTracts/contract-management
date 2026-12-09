"""Create synthetic login accounts for development, one per level.

    python -m scripts.create_dev_users

Needs APP_ENV=development and DEV_USER_PASSWORD (at least 12 characters) in .env.
The departments must already exist (`python -m db.migrate --seed-dev`).

Insert-only: an email that is already in the users table is skipped and never
changed, so it is safe on the shared database and safe to run again.
The VP account needs migration 009 (it adds the VP role); until 009 has run it
is skipped with a message, and a later run adds it.
Everything happens in one transaction. The password is hashed with argon2 and is
never printed or stored as plain text. All SQL lives in db/queries.py.
Synthetic data only.
"""

import os
import sys

from app.auth import hash_password
from db import queries
from db.connection import get_connection

MIN_PASSWORD_LENGTH = 12
VP_MIGRATION = "009_login_security_and_vp.sql"

# (email, display name, role in the database, department).
# Supervisor level is the Employee role; manager is Department Head; super admin is Admin.
DEV_USERS = [
    (
        "login.supervisor@example.test",
        "Supervisor",
        "Employee",
        "Synthetic Cardiology",
    ),
    (
        "login.manager@example.test",
        "Manager",
        "Department Head",
        "Synthetic Cardiology",
    ),
    ("login.vp@example.test", "VP", "VP", None),
    ("login.superadmin@example.test", "Super Admin", "Admin", None),
]


def department_id(cursor, name: str) -> int:
    found = queries.get_department_id_by_name(cursor, name)
    if found is None:
        raise SystemExit(
            f"Department {name!r} is missing. Run `python -m db.migrate --seed-dev` first."
        )
    return found


def create_users(cursor, password: str) -> dict[str, list[str]]:
    """Insert every missing dev user. Returns emails by outcome."""
    result = {"created": [], "already there": [], "skipped (needs 009)": []}
    vp_allowed = queries.migration_applied(cursor, VP_MIGRATION)
    password_hash = hash_password(password)
    for email, display_name, role, department in DEV_USERS:
        if role == "VP" and not vp_allowed:
            result["skipped (needs 009)"].append(email)
            continue
        dept_id = department_id(cursor, department) if department else None
        inserted = queries.insert_user_if_missing(
            cursor, email, display_name, role, dept_id, password_hash
        )
        result["created" if inserted else "already there"].append(email)
    return result


def check_environment() -> str:
    """Return the dev password, or stop if this is not a development machine."""
    if os.environ.get("APP_ENV") != "development":
        raise SystemExit("Refusing to create dev users: APP_ENV is not 'development'.")
    password = os.environ.get("DEV_USER_PASSWORD", "")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise SystemExit(
            f"DEV_USER_PASSWORD must be at least {MIN_PASSWORD_LENGTH} characters."
        )
    return password


def main() -> None:
    password = check_environment()
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            result = create_users(cursor, password)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    for outcome, emails in result.items():
        for email in emails:
            print(f"{outcome}: {email}")


if __name__ == "__main__":
    sys.exit(main())
