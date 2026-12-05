"""All SQL for the application lives in the db folder.

Department visibility rules are written once, here (visibility_condition), and nowhere else.
Every query is parameterized; never build SQL from user input.
"""

from db.connection import get_connection


# --- Users --------------------------------------------------------------------

_USER_COLUMNS = "user_id, email, display_name, role, department_id, is_active"


def _user_dict(row) -> dict:
    return {
        "user_id": row.user_id,
        "email": row.email,
        "display_name": row.display_name,
        "role": row.role,
        "department_id": row.department_id,
        "is_active": bool(row.is_active),
    }


def get_user_for_login(email: str) -> dict | None:
    """The user with this email, including password_hash, or None.

    Only the sign-in check uses this. The hash never goes into the session or a template.
    """
    sql = f"SELECT {_USER_COLUMNS}, password_hash FROM users WHERE email = ?"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, email).fetchone()
    if row is None:
        return None
    user = _user_dict(row)
    user["password_hash"] = row.password_hash
    return user


def get_user_by_id(user_id: int) -> dict | None:
    """The active user with this id (no password hash), or None."""
    sql = f"SELECT {_USER_COLUMNS} FROM users WHERE user_id = ? AND is_active = 1"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, user_id).fetchone()
    return _user_dict(row) if row else None


# --- Department visibility ----------------------------------------------------
# The one place the rule is written. Every query that reads contracts calls it.
#   Admin, Legal, Finance    see every contract.
#   Department Head, Employee see only their own department's contracts (for now
#                             they see the same; the approval workflow will separate them).
#   Anyone else (no department, unknown role, no user) sees nothing.

GLOBAL_ROLES = frozenset({"Admin", "Legal", "Finance"})
DEPARTMENT_ROLES = frozenset({"Department Head", "Employee"})
# The column is a fixed constant chosen by the caller, never user input.
_DEPARTMENT_COLUMNS = frozenset({"c.department_id", "d.department_id"})


def visibility_condition(
    user: dict | None, column: str = "c.department_id"
) -> tuple[str, tuple]:
    """A parameterized SQL condition limiting rows to what `user` may see.

    Returns (sql_fragment, params). Put the fragment in a WHERE clause and the
    params after the query's other parameters.
    """
    if column not in _DEPARTMENT_COLUMNS:
        raise ValueError(f"Unknown department column: {column!r}")
    role = user.get("role") if user else None
    if role in GLOBAL_ROLES:
        return "1 = 1", ()
    if role in DEPARTMENT_ROLES and user.get("department_id") is not None:
        return f"{column} = ?", (user["department_id"],)
    return "1 = 0", ()


# --- Departments ---------------------------------------------------------------

LIST_DEPARTMENTS_SELECT = """
    SELECT d.name, COUNT(c.contract_id) AS contract_count
    FROM departments AS d
    LEFT JOIN contracts AS c ON c.department_id = d.department_id
"""
LIST_DEPARTMENTS_TAIL = """
    GROUP BY d.department_id, d.name
    ORDER BY d.name
"""


def build_departments_sql(condition: str) -> str:
    """The departments SQL with a visibility condition from visibility_condition()."""
    return f"{LIST_DEPARTMENTS_SELECT} WHERE {condition} {LIST_DEPARTMENTS_TAIL}"


def list_departments_with_counts(user: dict) -> list[dict]:
    """The departments `user` may see, each with its number of contracts, by name.

    Departments with no contracts are included (LEFT JOIN). A scoped user sees
    only their own department; a user with no access sees none.
    """
    condition, params = visibility_condition(user, "d.department_id")
    with get_connection() as conn:
        rows = (
            conn.cursor()
            .execute(build_departments_sql(condition), *params)
            .fetchall()
        )
    return [{"name": r.name, "contract_count": r.contract_count} for r in rows]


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


def insert_user(
    cursor, *, email, display_name, role, department_id, password_hash
) -> None:
    sql = """
        INSERT INTO users (email, display_name, role, department_id, password_hash)
        VALUES (?, ?, ?, ?, ?)
    """
    cursor.execute(sql, email, display_name, role, department_id, password_hash)


def update_user(
    cursor, user_id, *, display_name, role, department_id, password_hash
) -> None:
    sql = """
        UPDATE users
        SET display_name = ?, role = ?, department_id = ?,
            password_hash = ?, is_active = 1
        WHERE user_id = ?
    """
    cursor.execute(sql, display_name, role, department_id, password_hash, user_id)


def contract_exists(cursor, pdf_path: str) -> bool:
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
            title, department_id, created_by, status,
            counterparty, contract_type, services, start_date, end_date,
            auto_renew, notice_period_days, value, pdf_path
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


# --- Contract categories -------------------------------------------------------

# The date comes from the database (GETDATE), never from Python. The three
# conditions do not overlap and cover every row (end_date is NOT NULL), so the
# counts add up to the total. They are fixed constants, never built from user
# input. The dashboard counts and the filtered list both use them, so the two
# cannot disagree.
CATEGORY_CONDITIONS = {
    "expired": "c.end_date < CAST(GETDATE() AS DATE)",
    "coming_due": (
        "c.end_date >= CAST(GETDATE() AS DATE)"
        " AND c.end_date <= DATEADD(DAY, 90, CAST(GETDATE() AS DATE))"
    ),
    "active": "c.end_date > DATEADD(DAY, 90, CAST(GETDATE() AS DATE))",
}

CATEGORY_NAMES = {
    "active": "Active",
    "expired": "Expired",
    "coming_due": "Coming due",
}

CONTRACT_COUNTS_SQL = (
    "SELECT "
    + ", ".join(
        f"COUNT(CASE WHEN {cond} THEN 1 END) AS {name}"
        for name, cond in CATEGORY_CONDITIONS.items()
    )
    + " FROM contracts AS c"
)


def get_contract_counts(user: dict) -> dict:
    """Counts of active, expired and coming-due contracts `user` may see, in one query."""
    condition, params = visibility_condition(user)
    sql = f"{CONTRACT_COUNTS_SQL} WHERE {condition}"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, *params).fetchone()
    return {
        "active": row.active,
        "expired": row.expired,
        "coming_due": row.coming_due,
    }


# --- Contract list and detail -------------------------------------------------

LIST_CONTRACTS_SQL = """
    SELECT c.contract_id, c.counterparty, c.contract_type,
           d.name AS department, c.end_date, c.value, c.status
    FROM contracts AS c
    JOIN departments AS d ON d.department_id = c.department_id
"""
LIST_CONTRACTS_ORDER = " ORDER BY c.end_date, c.contract_id"


def build_list_sql(condition: str, category: str | None = None) -> str:
    """The list SQL: the visibility condition, plus one fixed category condition."""
    if category is not None and category not in CATEGORY_CONDITIONS:
        raise ValueError(f"Unknown category: {category!r}")
    where = f" WHERE {condition}"
    if category is not None:
        where += f" AND {CATEGORY_CONDITIONS[category]}"
    return LIST_CONTRACTS_SQL + where + LIST_CONTRACTS_ORDER


def list_contracts(user: dict, category: str | None = None) -> list[dict]:
    """Contracts `user` may see, soonest end date first, optionally in one category."""
    condition, params = visibility_condition(user)
    sql = build_list_sql(condition, category)
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, *params).fetchall()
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


def get_contract(user: dict, contract_id: int) -> dict | None:
    """Every contract field plus the department name, or None.

    None means "no such contract" and "not one this user may see" alike, so the
    caller cannot tell them apart.
    """
    condition, params = visibility_condition(user)
    sql = f"""
        SELECT c.contract_id, c.title, c.department_id, d.name AS department,
               c.created_by, c.status, c.created_at,
               c.counterparty, c.contract_type, c.services,
               c.start_date, c.end_date, c.auto_renew, c.notice_period_days,
               c.value, c.pdf_path
        FROM contracts AS c
        JOIN departments AS d ON d.department_id = c.department_id
        WHERE c.contract_id = ? AND {condition}
    """
    with get_connection() as conn:
        r = conn.cursor().execute(sql, contract_id, *params).fetchone()
    if r is None:
        return None
    return {
        "contract_id": r.contract_id,
        "title": r.title,
        "department_id": r.department_id,
        "department": r.department,
        "created_by": r.created_by,
        "status": r.status,
        "created_at": r.created_at,
        "counterparty": r.counterparty,
        "contract_type": r.contract_type,
        "services": r.services,
        "start_date": r.start_date,
        "end_date": r.end_date,
        "auto_renew": bool(r.auto_renew),
        "notice_period_days": r.notice_period_days,
        "value": r.value,
        "pdf_path": r.pdf_path,
    }


def get_contract_pdf_path(user: dict, contract_id: int) -> str | None:
    """The stored PDF path (relative to PDF_BASE_DIR), or None.

    None means no such contract or one this user may not see.
    """
    condition, params = visibility_condition(user)
    sql = f"SELECT c.pdf_path FROM contracts AS c WHERE c.contract_id = ? AND {condition}"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, contract_id, *params).fetchone()
    return row.pdf_path if row else None
