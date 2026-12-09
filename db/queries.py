"""All SQL for the application lives in the db folder.

Department visibility rules will be written once, here, and nowhere else.
Every query is parameterized; never build SQL from user input.
"""

from datetime import date, timedelta

from db.connection import get_connection


def get_first_department() -> dict | None:
    """Read one row to prove the database connection works."""
    sql = "SELECT TOP (1) department_id, name FROM departments ORDER BY department_id"
    with get_connection() as conn:
        row = conn.cursor().execute(sql).fetchone()
    if row is None:
        return None
    return {"department_id": row.department_id, "name": row.name}


# The functions below take a cursor, not a connection, so the caller owns the
# transaction (commit and rollback).


def get_or_create_department_id(cursor, name: str) -> int:
    select_sql = "SELECT department_id FROM departments WHERE name = ?"
    row = cursor.execute(select_sql, name).fetchone()
    if row is None:
        cursor.execute("INSERT INTO departments (name) VALUES (?)", name)
        row = cursor.execute(select_sql, name).fetchone()
    return row.department_id


def get_or_create_user_id(cursor, email: str, display_name: str, role: str) -> int:
    select_sql = "SELECT user_id FROM users WHERE email = ?"
    row = cursor.execute(select_sql, email).fetchone()
    if row is None:
        cursor.execute(
            "INSERT INTO users (email, display_name, role) VALUES (?, ?, ?)",
            email,
            display_name,
            role,
        )
        row = cursor.execute(select_sql, email).fetchone()
    return row.user_id


def contract_exists_by_pdf_path(cursor, pdf_path: str) -> bool:
    sql = "SELECT 1 FROM contracts WHERE pdf_path = ?"
    return cursor.execute(sql, pdf_path).fetchone() is not None


def insert_contract(
    cursor,
    *,
    title,
    department_id,
    created_by,
    status,
    counterparty,
    contract_type,
    services,
    start_date,
    end_date,
    auto_renew,
    notice_period_days,
    value,
    pdf_path,
) -> None:
    sql = """
        INSERT INTO contracts (
            title, department_id, created_by, status, counterparty,
            contract_type, services, start_date, end_date, auto_renew,
            notice_period_days, value, pdf_path
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    cursor.execute(
        sql,
        title,
        department_id,
        created_by,
        status,
        counterparty,
        contract_type,
        services,
        start_date,
        end_date,
        auto_renew,
        notice_period_days,
        value,
        pdf_path,
    )


def get_contracts_overview(today: date, window_days: int = 30) -> list[dict]:
    """Every non-draft contract with its department and a status label.

    Status is Expired (end_date before today), Due for renewal (ends today or
    within window_days days) or Ongoing (ends later). Sorting and filtering are
    done in Python, so no user input ever reaches this SQL.
    """
    cutoff = today + timedelta(days=window_days)
    sql = """
        SELECT c.contract_id, c.counterparty, c.contract_type,
               d.name AS department, c.end_date, c.value,
               CASE
                   WHEN c.end_date < ? THEN 'Expired'
                   WHEN c.end_date <= ? THEN 'Due for renewal'
                   ELSE 'Ongoing'
               END AS status
        FROM contracts AS c
        JOIN departments AS d ON d.department_id = c.department_id
        WHERE c.status <> 'Draft'
    """
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, today, cutoff).fetchall()
    return [
        {
            "contract_id": r.contract_id,
            "counterparty": r.counterparty,
            "contract_type": r.contract_type,
            "department": r.department,
            "end_date": r.end_date,
            "value": r.value,
            "status": r.status,
        }
        for r in rows
    ]


def get_contracts_for_stats() -> list[dict]:
    """Department, dates and value of every non-draft contract, for the charts.

    All totals, percentages and quarterly spreading are done in Python.
    """
    sql = """
        SELECT d.name AS department, c.start_date, c.end_date, c.value
        FROM contracts AS c
        JOIN departments AS d ON d.department_id = c.department_id
        WHERE c.status <> 'Draft'
    """
    with get_connection() as conn:
        rows = conn.cursor().execute(sql).fetchall()
    return [
        {
            "department": r.department,
            "start_date": r.start_date,
            "end_date": r.end_date,
            "value": r.value,
        }
        for r in rows
    ]


# --- Login -----------------------------------------------------------------
# Uses only columns that exist up to migration 004, so it works on the shared
# cloud database today. Lockout (5 wrong passwords -> 15 minutes) and
# last_login_at come back once migration 009 is approved and run.


def get_user_for_login(email: str) -> dict | None:
    """The fields needed to check a login, or None if no user has this email.

    email is already trimmed and lowercase (app.auth.normalize_email). LOWER()
    on the column makes the match case-insensitive even if a stored email has
    capitals, whatever collation the database uses.
    """
    sql = """
        SELECT user_id, password_hash, is_active
        FROM users
        WHERE LOWER(email) = ?
    """
    with get_connection() as conn:
        row = conn.cursor().execute(sql, email).fetchone()
    if row is None:
        return None
    return {
        "user_id": row.user_id,
        "password_hash": row.password_hash,
        "is_active": bool(row.is_active),
    }


def get_active_user(user_id: int) -> dict | None:
    """The logged-in user, read fresh on every request. None if gone or inactive."""
    sql = """
        SELECT u.user_id, u.email, u.display_name, u.role, u.department_id,
               d.name AS department_name
        FROM users AS u
        LEFT JOIN departments AS d ON d.department_id = u.department_id
        WHERE u.user_id = ? AND u.is_active = 1
    """
    with get_connection() as conn:
        row = conn.cursor().execute(sql, user_id).fetchone()
    if row is None:
        return None
    return {
        "user_id": row.user_id,
        "email": row.email,
        "display_name": row.display_name,
        "role": row.role,
        "department_id": row.department_id,
        "department_name": row.department_name,
    }


# --- Development users (scripts/create_dev_users.py) -------------------------


def get_department_id_by_name(cursor, name: str) -> int | None:
    row = cursor.execute(
        "SELECT department_id FROM departments WHERE name = ?", name
    ).fetchone()
    return None if row is None else row.department_id


def migration_applied(cursor, filename: str) -> bool:
    sql = "SELECT 1 FROM schema_migrations WHERE filename = ?"
    return cursor.execute(sql, filename).fetchone() is not None


def insert_user_if_missing(
    cursor, email, display_name, role, department_id, password_hash
) -> bool:
    """Insert the user unless the email is already taken. True if inserted.

    Never updates an existing row, so other people's accounts on a shared
    database are left exactly as they are.
    """
    exists = cursor.execute(
        "SELECT 1 FROM users WHERE LOWER(email) = ?", email
    ).fetchone()
    if exists:
        return False
    cursor.execute(
        """
        INSERT INTO users (email, display_name, role, department_id, password_hash)
        VALUES (?, ?, ?, ?, ?)
        """,
        email,
        display_name,
        role,
        department_id,
        password_hash,
    )
    return True
