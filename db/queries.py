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


# --- Helpers for scripts/load_sample_contracts.py ---------------------------
# Each takes an open cursor so the caller controls the transaction.


def get_or_create_department(cursor, name: str) -> int:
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


def get_or_create_user(cursor, email: str, display_name: str, role: str) -> int:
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


def contract_exists_by_pdf_path(cursor, pdf_path: str) -> bool:
    row = cursor.execute(
        "SELECT 1 FROM contracts WHERE pdf_path = ?", pdf_path
    ).fetchone()
    return row is not None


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
) -> int:
    row = cursor.execute(
        "INSERT INTO contracts (title, department_id, created_by, status, "
        "counterparty, contract_type, services, start_date, end_date, "
        "auto_renew, notice_period_days, value, pdf_path) "
        "OUTPUT INSERTED.contract_id "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
    ).fetchone()
    return row.contract_id


# --- Contracts list page ----------------------------------------------------
# Sort choices are looked up in these fixed maps. User input only selects a key;
# it is never placed into the SQL text. Unknown keys fall back to the default.

CONTRACT_SORT_COLUMNS = {
    "vendor": "c.counterparty",
    "contract_type": "c.contract_type",
    "end_date": "c.end_date",
    "value": "c.value",
    "department": "d.name",
}
CONTRACT_SORT_DIRECTIONS = {"asc": "ASC", "desc": "DESC"}
DEFAULT_CONTRACT_SORT = "end_date"
DEFAULT_CONTRACT_DIRECTION = "asc"


def get_contract_list(
    sort: str = DEFAULT_CONTRACT_SORT, direction: str = "asc"
) -> list[dict]:
    """Return contracts for the list page, sorted by one of the allowed columns."""
    column = CONTRACT_SORT_COLUMNS.get(
        sort, CONTRACT_SORT_COLUMNS[DEFAULT_CONTRACT_SORT]
    )
    order = CONTRACT_SORT_DIRECTIONS.get(direction, "ASC")
    sql = (
        "SELECT c.contract_id, c.counterparty, c.contract_type, c.start_date, "
        "c.end_date, c.auto_renew, c.notice_period_days, c.value, "
        "d.name AS department "
        "FROM contracts AS c "
        "JOIN departments AS d ON d.department_id = c.department_id "
        f"ORDER BY {column} {order}, c.contract_id"
    )
    with get_connection() as conn:
        rows = conn.cursor().execute(sql).fetchall()
    return [
        {
            "contract_id": r.contract_id,
            "vendor": r.counterparty,
            "contract_type": r.contract_type,
            "start_date": r.start_date,
            "end_date": r.end_date,
            "auto_renew": bool(r.auto_renew),
            "notice_period_days": r.notice_period_days,
            "value": r.value,
            "department": r.department,
        }
        for r in rows
    ]
