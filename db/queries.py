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


# --- Loading the synthetic sample contracts -------------------------------
# These functions take a cursor and never commit, so the caller can run
# several of them inside one transaction.


def get_or_create_department_id(cursor, name: str) -> int:
    """Return the department's id, inserting the department first if needed."""
    row = cursor.execute(
        "SELECT department_id FROM departments WHERE name = ?", name
    ).fetchone()
    if row is not None:
        return row.department_id
    row = cursor.execute(
        "INSERT INTO departments (name) OUTPUT INSERTED.department_id VALUES (?)",
        name,
    ).fetchone()
    return row.department_id


def get_or_create_user_id(cursor, email: str, display_name: str, role: str) -> int:
    """Return the user's id, inserting the user first if needed."""
    row = cursor.execute("SELECT user_id FROM users WHERE email = ?", email).fetchone()
    if row is not None:
        return row.user_id
    row = cursor.execute(
        "INSERT INTO users (email, display_name, role) "
        "OUTPUT INSERTED.user_id VALUES (?, ?, ?)",
        email,
        display_name,
        role,
    ).fetchone()
    return row.user_id


def contract_pdf_path_exists(cursor, pdf_path: str) -> bool:
    row = cursor.execute(
        "SELECT 1 AS found FROM contracts WHERE pdf_path = ?", pdf_path
    ).fetchone()
    return row is not None


def insert_contract(cursor, contract: dict) -> None:
    """Insert one contract. `contract` must contain every key used below."""
    cursor.execute(
        """
        INSERT INTO contracts (
            title, department_id, created_by, status,
            counterparty, contract_type, services, start_date, end_date,
            auto_renew, notice_period_days, value, pdf_path
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        contract["title"],
        contract["department_id"],
        contract["created_by"],
        contract["status"],
        contract["counterparty"],
        contract["contract_type"],
        contract["services"],
        contract["start_date"],
        contract["end_date"],
        contract["auto_renew"],
        contract["notice_period_days"],
        contract["value"],
        contract["pdf_path"],
    )


# --- Contracts list page ----------------------------------------------------
# TODO: department visibility rules. There is no login yet, so this returns
# every contract. When users exist, filter by the viewer's department here.


def list_contracts() -> list[dict]:
    """Fields the contracts page needs: the table's columns, plus start_date for
    the spending-per-year chart."""
    sql = """
        SELECT c.counterparty, c.start_date, c.end_date, c.value, c.contract_type,
               d.name AS department
        FROM contracts AS c
        JOIN departments AS d ON d.department_id = c.department_id
        ORDER BY c.value DESC, c.counterparty
    """
    with get_connection() as conn:
        rows = conn.cursor().execute(sql).fetchall()
    return [
        {
            "counterparty": r.counterparty,
            "start_date": r.start_date,
            "end_date": r.end_date,
            "value": r.value,
            "contract_type": r.contract_type,
            "department": r.department,
        }
        for r in rows
    ]
