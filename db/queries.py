"""All SQL for the application lives in the db folder.

Department visibility rules will be written once, here, and nowhere else.
Every query is parameterized; never build SQL from user input.
"""

from db.connection import get_connection


def get_admin_display_name() -> str | None:
    """Display name of the seeded Admin user, or None if there is none."""
    sql = "SELECT TOP (1) display_name FROM users WHERE role = ? ORDER BY user_id"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, "Admin").fetchone()
    return row.display_name if row else None


LIST_DEPARTMENTS_WITH_COUNTS_SQL = """
    SELECT d.name, COUNT(c.contract_id) AS contract_count
    FROM departments AS d
    LEFT JOIN contracts AS c ON c.department_id = d.department_id
    GROUP BY d.department_id, d.name
    ORDER BY d.name
"""


def list_departments_with_counts() -> list[dict]:
    """Every department with its number of contracts, sorted by name.

    Departments with no contracts are included (LEFT JOIN). Department
    visibility rules are not written yet, so this counts every contract.
    Add them here, once, when they exist.
    """
    with get_connection() as conn:
        rows = conn.cursor().execute(LIST_DEPARTMENTS_WITH_COUNTS_SQL).fetchall()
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


def get_contract_counts() -> dict:
    """Counts of active, expired and coming-due contracts, in one query.

    Department visibility rules are not written yet, so this counts every
    contract. Add them here, once, when they exist.
    """
    with get_connection() as conn:
        row = conn.cursor().execute(CONTRACT_COUNTS_SQL).fetchone()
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


def build_list_sql(category: str | None = None) -> str:
    """The list SQL, filtered by one of the fixed category conditions."""
    if category is None:
        return LIST_CONTRACTS_SQL + LIST_CONTRACTS_ORDER
    if category not in CATEGORY_CONDITIONS:
        raise ValueError(f"Unknown category: {category!r}")
    return (
        LIST_CONTRACTS_SQL
        + f" WHERE {CATEGORY_CONDITIONS[category]}"
        + LIST_CONTRACTS_ORDER
    )


def list_contracts(category: str | None = None) -> list[dict]:
    """Contracts, soonest end date first, optionally in one category.

    Department visibility rules are not written yet, so this returns every
    contract. Add them here, once, when they exist.
    """
    sql = build_list_sql(category)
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


def get_contract(contract_id: int) -> dict | None:
    """Every contract field plus the department name, or None if not found.

    Department visibility rules are not written yet. Add them here, once.
    """
    sql = """
        SELECT c.contract_id, c.title, c.department_id, d.name AS department,
               c.created_by, c.status, c.created_at,
               c.counterparty, c.contract_type, c.services,
               c.start_date, c.end_date, c.auto_renew, c.notice_period_days,
               c.value, c.pdf_path
        FROM contracts AS c
        JOIN departments AS d ON d.department_id = c.department_id
        WHERE c.contract_id = ?
    """
    with get_connection() as conn:
        r = conn.cursor().execute(sql, contract_id).fetchone()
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


def get_contract_pdf_path(contract_id: int) -> str | None:
    """The stored PDF path (relative to PDF_BASE_DIR) for a contract, or None if no such contract.

    Department visibility rules are not written yet. Add them here, once.
    """
    sql = "SELECT pdf_path FROM contracts WHERE contract_id = ?"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, contract_id).fetchone()
    return row.pdf_path if row else None
