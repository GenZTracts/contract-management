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


# --- Loader queries -----------------------------------------------------------
# These take an open cursor so the caller can run a whole load in one transaction.


def get_department_id_by_name(cursor, name: str) -> int | None:
    sql = "SELECT department_id FROM departments WHERE name = ?"
    row = cursor.execute(sql, name).fetchone()
    return row.department_id if row else None


def get_user_id_by_email(cursor, email: str) -> int | None:
    sql = "SELECT user_id FROM users WHERE email = ?"
    row = cursor.execute(sql, email).fetchone()
    return row.user_id if row else None


def contract_exists(cursor, pdf_filename: str) -> bool:
    sql = "SELECT 1 FROM contracts WHERE pdf_filename = ?"
    return cursor.execute(sql, pdf_filename).fetchone() is not None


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
    pdf_filename,
) -> None:
    sql = """
        INSERT INTO contracts (
            title, department_id, created_by, status,
            counterparty, contract_type, services, start_date, end_date,
            auto_renew, notice_period_days, value, pdf_filename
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
        pdf_filename,
    )


# --- Contract list ------------------------------------------------------------


def list_contracts() -> list[dict]:
    """All contracts, soonest end date first.

    Department visibility rules are not written yet, so this returns every
    contract. Add them here, once, when they exist.
    """
    sql = """
        SELECT c.contract_id, c.counterparty, c.contract_type,
               d.name AS department, c.end_date, c.value, c.status
        FROM contracts AS c
        JOIN departments AS d ON d.department_id = c.department_id
        ORDER BY c.end_date, c.contract_id
    """
    with get_connection() as conn:
        rows = conn.cursor().execute(sql).fetchall()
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
