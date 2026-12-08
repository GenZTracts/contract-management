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


# ORDER BY cannot be parameterized, so user input only ever selects from these
# fixed fragments; it is never placed into the SQL text itself.
SORT_COLUMNS = {
    "counterparty": "c.counterparty",
    "contract_type": "c.contract_type",
    "end_date": "c.end_date",
    # Status and Action both derive from end_date (fewest days left = earliest end
    # date), so ascending reads Expired, then Coming due, then Active.
    "status": "c.end_date",
    "action": "c.end_date",
    "value": "c.value",
    "department": "d.name",
}
DEFAULT_SORT = "end_date"
DEFAULT_DIRECTION = "asc"


def normalize_sort(sort: str | None, direction: str | None) -> tuple[str, str]:
    """Return a safe (sort key, direction); unknown values fall back to defaults."""
    key = sort if sort in SORT_COLUMNS else DEFAULT_SORT
    return key, "desc" if direction == "desc" else DEFAULT_DIRECTION


def _like_pattern(text: str) -> str:
    """A LIKE pattern that matches text literally (%, _ and [ are not wildcards)."""
    for ch in ("\\", "%", "_", "["):
        text = text.replace(ch, "\\" + ch)
    return f"%{text}%"


def _contract_filters(
    search, department_id, contract_type, status, as_of, soon_days
) -> tuple[str, list]:
    """WHERE clause and parameters. Only fixed fragments go into the SQL text."""
    clauses: list[str] = []
    params: list = []
    if search:
        columns = ("c.counterparty", "c.contract_type", "d.name", "c.services")
        clauses.append(
            "(" + " OR ".join(f"{col} LIKE ? ESCAPE '\\'" for col in columns) + ")"
        )
        params += [_like_pattern(search)] * len(columns)
    if department_id is not None:
        clauses.append("c.department_id = ?")
        params.append(department_id)
    if contract_type:
        clauses.append("c.contract_type = ?")
        params.append(contract_type)
    if status and as_of:
        last_due_day = as_of + timedelta(days=soon_days)
        if status == "expired":
            clauses.append("c.end_date < ?")
            params.append(as_of)
        elif status == "soon":
            clauses.append("c.end_date >= ? AND c.end_date <= ?")
            params += [as_of, last_due_day]
        elif status == "ok":
            clauses.append("c.end_date > ?")
            params.append(last_due_day)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    return where, params


def get_filter_options() -> dict:
    """The choices offered by the search filters."""
    with get_connection() as conn:
        cursor = conn.cursor()
        departments = cursor.execute(
            "SELECT department_id, name FROM departments ORDER BY name"
        ).fetchall()
        types = cursor.execute(
            "SELECT DISTINCT contract_type FROM contracts ORDER BY contract_type"
        ).fetchall()
    return {
        "departments": [
            {"department_id": r.department_id, "name": r.name} for r in departments
        ],
        "contract_types": [r.contract_type for r in types],
    }


def get_contract_list(
    sort: str | None = None,
    direction: str | None = None,
    *,
    search: str | None = None,
    department_id: int | None = None,
    contract_type: str | None = None,
    status: str | None = None,
    as_of: date | None = None,
    soon_days: int = 30,
) -> list[dict]:
    """Contracts for the overview page. Default order: soonest end date first."""
    key, direction = normalize_sort(sort, direction)
    order_by = f"{SORT_COLUMNS[key]} {direction.upper()}"
    if key != "counterparty":  # SQL Server rejects a column listed twice
        order_by += ", c.counterparty ASC"
    where, params = _contract_filters(
        search, department_id, contract_type, status, as_of, soon_days
    )
    sql = f"""
        SELECT c.counterparty, c.contract_type, c.start_date, c.end_date, c.value,
               d.name AS department, d.department_id
        FROM contracts AS c
        JOIN departments AS d ON d.department_id = c.department_id
        {where}
        ORDER BY {order_by}
    """  # noqa: S608 - where and order_by are built from fixed fragments only
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, *params).fetchall()
    return [
        {
            "counterparty": r.counterparty,
            "contract_type": r.contract_type,
            "start_date": r.start_date,
            "end_date": r.end_date,
            "value": r.value,
            "department": r.department,
            "department_id": r.department_id,
        }
        for r in rows
    ]


def get_department(department_id: int) -> dict | None:
    sql = "SELECT department_id, name FROM departments WHERE department_id = ?"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, department_id).fetchone()
    if row is None:
        return None
    return {"department_id": row.department_id, "name": row.name}


def get_contracts_for_department(department_id: int) -> list[dict]:
    """One department's contracts, soonest end date first."""
    sql = """
        SELECT counterparty, contract_type, start_date, end_date, value
        FROM contracts
        WHERE department_id = ?
        ORDER BY end_date, counterparty
    """
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, department_id).fetchall()
    return [
        {
            "counterparty": r.counterparty,
            "contract_type": r.contract_type,
            "start_date": r.start_date,
            "end_date": r.end_date,
            "value": r.value,
        }
        for r in rows
    ]


# --- Sample contract loading -------------------------------------------------
# These take a cursor so the caller owns the transaction (commit/rollback).


def get_or_create_department(cursor, name: str) -> int:
    """Return the department_id for name, inserting the department if missing."""
    select_sql = "SELECT department_id FROM departments WHERE name = ?"
    row = cursor.execute(select_sql, name).fetchone()
    if row is None:
        cursor.execute("INSERT INTO departments (name) VALUES (?)", name)
        row = cursor.execute(select_sql, name).fetchone()
    return row.department_id


def get_or_create_user(cursor, email: str, display_name: str, role: str) -> int:
    """Return the user_id for email, inserting the user if missing."""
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
            title, department_id, created_by, status, counterparty, contract_type,
            services, start_date, end_date, auto_renew, notice_period_days,
            value, pdf_path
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
