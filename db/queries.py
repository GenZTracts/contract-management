"""All SQL for the application lives in the db folder.

Department visibility rules will be written once, here, and nowhere else.
Every query is parameterized; never build SQL from user input.
"""

from db.connection import get_connection


def get_first_department() -> dict | None:
    """Read one row to prove the database connection works."""
    sql = "SELECT TOP (1) department_id, name FROM departments ORDER BY department_id"
    with get_connection() as conn:
        row = conn.cursor().execute(sql).fetchone()
    if row is None:
        return None
    return {"department_id": row.department_id, "name": row.name}


# --- Helpers used by scripts/load_sample_contracts.py -----------------------
# Each takes an open connection so the caller controls the transaction.


def get_department_id_by_name(conn, name: str) -> int | None:
    sql = "SELECT department_id FROM departments WHERE name = ?"
    row = conn.cursor().execute(sql, name).fetchone()
    return None if row is None else row.department_id


def insert_department(conn, name: str) -> int:
    sql = "INSERT INTO departments (name) OUTPUT INSERTED.department_id VALUES (?)"
    return conn.cursor().execute(sql, name).fetchone().department_id


def get_user_id_by_email(conn, email: str) -> int | None:
    sql = "SELECT user_id FROM users WHERE email = ?"
    row = conn.cursor().execute(sql, email).fetchone()
    return None if row is None else row.user_id


def insert_user(conn, email: str, display_name: str, role: str) -> int:
    sql = (
        "INSERT INTO users (email, display_name, role) "
        "OUTPUT INSERTED.user_id VALUES (?, ?, ?)"
    )
    return conn.cursor().execute(sql, email, display_name, role).fetchone().user_id


def contract_exists_by_pdf_path(conn, pdf_path: str) -> bool:
    sql = "SELECT 1 FROM contracts WHERE pdf_path = ?"
    return conn.cursor().execute(sql, pdf_path).fetchone() is not None


def insert_contract(
    conn,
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
    sql = (
        "INSERT INTO contracts (title, department_id, created_by, status, "
        "counterparty, contract_type, services, start_date, end_date, "
        "auto_renew, notice_period_days, value, pdf_path) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
    )
    conn.cursor().execute(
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
