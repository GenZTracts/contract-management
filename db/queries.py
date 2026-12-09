"""All SQL for the application lives in the db folder.

The contract visibility rules are written once, in this file, and nowhere else.
Every query is parameterized; never build SQL from user input.
"""

from datetime import date
from decimal import Decimal

from db.connection import get_connection

SUPERVISOR = "Supervisor"
MANAGER = "Manager"
VICE_PRESIDENT = "Vice President"
SUPERADMIN = "Superadmin"
ROLES = (SUPERVISOR, MANAGER, VICE_PRESIDENT, SUPERADMIN)


def get_first_department() -> dict | None:
    """Read one row to prove the database connection works."""
    sql = "SELECT TOP (1) department_id, name FROM departments ORDER BY department_id"
    with get_connection() as conn:
        row = conn.cursor().execute(sql).fetchone()
    if row is None:
        return None
    return {"department_id": row.department_id, "name": row.name}


# --- Who may see which contracts (the one place this rule is written) ---------
#
#   Supervisor      only the contracts they loaded (contracts.created_by)
#   Manager         every contract in their own department
#   Vice President  every contract in the departments listed under them
#                   (the user_departments table)
#   Superadmin      every contract
#
# Anything else (an unknown role, a Manager with no department) sees nothing.
# The role and ids come from the signed-in user's database record, never from the
# request. The SQL below is chosen from this fixed table, never built from input.

SCOPE_ALL = "all"
SCOPE_DEPARTMENT = "department"
SCOPE_DEPARTMENTS = "departments"
SCOPE_OWN = "own"
SCOPE_NONE = "none"

_SCOPE_SQL = {
    SCOPE_ALL: "1 = 1",
    SCOPE_DEPARTMENT: "c.department_id = ?",
    SCOPE_DEPARTMENTS: (
        "c.department_id IN "
        "(SELECT ud.department_id FROM user_departments ud WHERE ud.user_id = ?)"
    ),
    SCOPE_OWN: "c.created_by = ?",
    SCOPE_NONE: "1 = 0",
}


def contract_scope(user: dict) -> tuple[str, int | None]:
    """The scope kind for this user, and the one id its SQL needs (or None)."""
    role = user.get("role")
    if role == SUPERADMIN:
        return SCOPE_ALL, None
    if role == MANAGER:
        department_id = user.get("department_id")
        if department_id is None:
            return SCOPE_NONE, None
        return SCOPE_DEPARTMENT, department_id
    if role == VICE_PRESIDENT and user.get("user_id") is not None:
        return SCOPE_DEPARTMENTS, user["user_id"]
    if role == SUPERVISOR and user.get("user_id") is not None:
        return SCOPE_OWN, user["user_id"]
    return SCOPE_NONE, None


_SELECT_CONTRACTS = """
    SELECT c.contract_id, c.counterparty, c.contract_type, c.value,
           c.start_date, c.end_date, c.department_id, d.name AS department,
           c.created_by, u.display_name AS loaded_by
    FROM contracts AS c
    JOIN departments AS d ON d.department_id = c.department_id
    JOIN users AS u ON u.user_id = c.created_by
    WHERE
"""


def _as_date(value) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def list_visible_contracts(user: dict) -> list[dict]:
    """Every contract this user may see, and nothing else. Unsorted."""
    kind, scope_id = contract_scope(user)
    sql = _SELECT_CONTRACTS + _SCOPE_SQL[kind]
    params = () if scope_id is None else (scope_id,)
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, *params).fetchall()
    return [
        {
            "contract_id": r.contract_id,
            "vendor": r.counterparty,
            "contract_type": r.contract_type,
            "value": Decimal(str(r.value)),
            "start_date": _as_date(r.start_date),
            "end_date": _as_date(r.end_date),
            "department_id": r.department_id,
            "department": r.department,
            "created_by": r.created_by,
            "loaded_by": r.loaded_by,
        }
        for r in rows
    ]


def list_user_departments(user_id: int) -> list[str]:
    """Names of the departments listed under a Vice President, A to Z."""
    sql = (
        "SELECT d.name FROM user_departments ud "
        "JOIN departments d ON d.department_id = ud.department_id "
        "WHERE ud.user_id = ? ORDER BY d.name"
    )
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, user_id).fetchall()
    return [r.name for r in rows]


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
