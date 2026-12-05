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
