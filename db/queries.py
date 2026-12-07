"""All SQL for the application lives in the db folder.

Department visibility rules are written once, here (visibility_condition), and nowhere else.
Every query is parameterized; never build SQL from user input.
"""

from decimal import Decimal

import pyodbc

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
# Uploads awaiting review follow the same rule (column u.department_id).

GLOBAL_ROLES = frozenset({"Admin", "Legal", "Finance"})
DEPARTMENT_ROLES = frozenset({"Department Head", "Employee"})
# The column is a fixed constant chosen by the caller, never user input.
_DEPARTMENT_COLUMNS = frozenset({"c.department_id", "d.department_id", "u.department_id"})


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


def can_see_department(user: dict | None, department_id: int | None) -> bool:
    """The same rule as visibility_condition, for one department id in Python."""
    role = user.get("role") if user else None
    if department_id is None:
        return False
    if role in GLOBAL_ROLES:
        return True
    return (
        role in DEPARTMENT_ROLES
        and user.get("department_id") is not None
        and user["department_id"] == department_id
    )


# --- Upload and approval rules --------------------------------------------------
#   Upload:  anyone who can see the department (Employee and Department Head for
#            their own department; Admin, Legal and Finance for any department).
#   Approve or reject: Admin and Legal for any department; Department Head for their
#            own department. Employee and Finance cannot approve.
#   Nobody approves or rejects their own upload.

APPROVER_ROLES_ANY_DEPARTMENT = frozenset({"Admin", "Legal"})
APPROVER_ROLES_OWN_DEPARTMENT = frozenset({"Department Head"})


def can_upload(user: dict | None, department_id: int | None) -> bool:
    return can_see_department(user, department_id)


def can_review(user: dict | None, upload: dict | None) -> bool:
    """Whether `user` may approve or reject `upload` (its department and uploader)."""
    if not user or not upload:
        return False
    if upload.get("uploaded_by") == user.get("user_id"):
        return False
    role = user.get("role")
    if role in APPROVER_ROLES_ANY_DEPARTMENT:
        return True
    return (
        role in APPROVER_ROLES_OWN_DEPARTMENT
        and user.get("department_id") is not None
        and user["department_id"] == upload.get("department_id")
    )


EDITOR_ROLES = frozenset({"Admin"})


def can_edit_contract(user: dict | None) -> bool:
    """Only an Admin may correct an approved contract (typos; amendments come through the
    renewal flow). The caller has already checked that the user can see the contract."""
    return bool(user) and user.get("role") in EDITOR_ROLES


def can_edit_upload(user: dict | None, upload: dict | None) -> bool:
    """The uploader and anyone who may review it can correct the fields."""
    if not user or not upload:
        return False
    return upload.get("uploaded_by") == user.get("user_id") or can_review(user, upload)


def can_review_any(user: dict | None) -> bool:
    """Whether `user`'s role can approve uploads at all (there may be none waiting)."""
    if not user:
        return False
    role = user.get("role")
    return role in APPROVER_ROLES_ANY_DEPARTMENT or (
        role in APPROVER_ROLES_OWN_DEPARTMENT and user.get("department_id") is not None
    )


def reviewable_condition(user: dict | None, column: str = "u.department_id") -> tuple[str, tuple]:
    """A parameterized SQL condition for the uploads `user` may approve: the same rule as
    can_review, in SQL. Used for the review queue and its count; keep the two in step
    (tests/test_upload_rules.py compares them). `u.uploaded_by` is the uploader column."""
    if column != "u.department_id":
        raise ValueError(f"Unknown department column: {column!r}")
    if not can_review_any(user):
        return "1 = 0", ()
    if user["role"] in APPROVER_ROLES_ANY_DEPARTMENT:
        return "u.uploaded_by <> ?", (user["user_id"],)
    return f"{column} = ? AND u.uploaded_by <> ?", (user["department_id"], user["user_id"])


# --- Departments ---------------------------------------------------------------

CATEGORY_CONDITIONS = {
    "expired": "c.end_date < CAST(GETDATE() AS DATE)",
    "coming_due": (
        "c.end_date >= CAST(GETDATE() AS DATE)"
        " AND c.end_date <= DATEADD(DAY, 90, CAST(GETDATE() AS DATE))"
    ),
    "active": "c.end_date > DATEADD(DAY, 90, CAST(GETDATE() AS DATE))",
}

# The state shown to users, worked out from the end date with the same rules as the
# categories above. (The stored contracts.status column only says the record was
# approved into the system; it is not shown.)
STATE_SQL = (
    f"CASE WHEN {CATEGORY_CONDITIONS['expired']} THEN 'Expired'"
    f" WHEN {CATEGORY_CONDITIONS['coming_due']} THEN 'Coming due' ELSE 'Active' END"
)

CATEGORY_NAMES = {
    "active": "Active",
    "expired": "Expired",
    "coming_due": "Coming due",
    "in_force": "In force",  # list only: Active plus Coming due
}


# --- Development reset ----------------------------------------------------------------
# Used only by scripts/reset_contracts.py, which refuses to run outside development.
# The table names are fixed constants, never user input.

RESET_TABLES = ("contracts", "contract_uploads")  # uploads reference contracts: delete them first


def export_contract_data(cursor) -> dict[str, list[dict]]:
    """Every row of contracts and contract_uploads, as dicts, for a backup file."""
    data = {}
    for table in RESET_TABLES:
        cursor.execute(f"SELECT * FROM {table}")
        columns = [c[0] for c in cursor.description]
        data[table] = [dict(zip(columns, row)) for row in cursor.fetchall()]
    return data


def delete_all_contracts_and_uploads(cursor) -> dict[str, int]:
    """Delete every upload, then every contract, and restart both id counters at 1.

    The caller commits, so the whole reset is one transaction. Returns rows deleted.
    """
    deleted = {}
    for table in reversed(RESET_TABLES):
        cursor.execute(f"DELETE FROM {table}")
        deleted[table] = cursor.rowcount
    for table in RESET_TABLES:
        cursor.execute(f"DBCC CHECKIDENT ('{table}', RESEED, 0)")
    return deleted


# --- Dashboard ----------------------------------------------------------------------
# Every date rule of the dashboard is here, written once. "Today" is the database date.
# An "in force" contract has not ended yet (Active plus Coming due). The cancel-by date
# of an auto-renewing contract is its end date minus its notice period.

TODAY = "CAST(GETDATE() AS DATE)"
IN_FORCE = f"c.end_date >= {TODAY}"
ENDING_WINDOWS = (30, 60, 90)  # days; fixed constants, also the only values /contracts accepts
TERM_DAYS = "(DATEDIFF(DAY, c.start_date, c.end_date) + 1)"
# Yearly cost: the value spread over the term's years, never over less than one year.
YEARLY_COST = f"CASE WHEN {TERM_DAYS} <= 365 THEN c.value ELSE c.value * 365.0 / {TERM_DAYS} END"
CANCEL_BY = "DATEADD(DAY, -c.notice_period_days, c.end_date)"
HAS_CANCEL_BY = "c.auto_renew = 1 AND c.notice_period_days IS NOT NULL"
CANCEL_BY_OR_NULL = f"CASE WHEN {HAS_CANCEL_BY} THEN {CANCEL_BY} END"
_NOTICE_APPLIES = f"c.auto_renew = 1 AND c.notice_period_days IS NOT NULL AND {IN_FORCE}"
NOTICE_CONDITIONS = {
    # The cancel-by date has passed but the contract still runs: it will renew.
    "missed": f"{_NOTICE_APPLIES} AND {CANCEL_BY} < {TODAY}",
    "upcoming": (
        f"{_NOTICE_APPLIES} AND {CANCEL_BY} >= {TODAY}"
        f" AND {CANCEL_BY} <= DATEADD(DAY, 90, {TODAY})"
    ),
}


def _ending_within(days: int) -> str:
    """days is one of ENDING_WINDOWS, never user text."""
    if days not in ENDING_WINDOWS:
        raise ValueError(f"Unknown window: {days!r}")
    return f"{IN_FORCE} AND c.end_date <= DATEADD(DAY, {days}, {TODAY})"


def _scope(user: dict, department_id: int | None) -> tuple[str, tuple]:
    """The visibility condition, narrowed to one department when one is chosen."""
    condition, params = visibility_condition(user)
    if department_id is not None:
        condition += " AND c.department_id = ?"
        params = (*params, department_id)
    return condition, params


def _money(value) -> Decimal:
    return Decimal(value or 0).quantize(Decimal("0.01"))


DASHBOARD_TOTALS_SQL = (
    "SELECT COUNT(*) AS total, "
    + ", ".join(
        f"COUNT(CASE WHEN {cond} THEN 1 END) AS {name}" for name, cond in CATEGORY_CONDITIONS.items()
    )
    + ", "
    + ", ".join(
        f"COUNT(CASE WHEN {_ending_within(n)} THEN 1 END) AS ending_{n}" for n in ENDING_WINDOWS
    )
    + f", COALESCE(SUM(CASE WHEN {IN_FORCE} THEN c.value END), 0) AS in_force_value"
    + f", COALESCE(SUM(CASE WHEN {IN_FORCE} THEN {YEARLY_COST} END), 0) AS yearly_cost"
    + f", COALESCE(SUM(CASE WHEN {CATEGORY_CONDITIONS['coming_due']} THEN c.value END), 0)"
    + " AS ending_value"
    + f", COUNT(CASE WHEN {NOTICE_CONDITIONS['missed']} THEN 1 END) AS notice_missed"
    + f", COUNT(CASE WHEN {NOTICE_CONDITIONS['upcoming']} THEN 1 END) AS notice_upcoming"
    + " FROM contracts AS c"
)
ENDING_SOON_SQL = f"""
    SELECT TOP 5 c.contract_id, c.counterparty, d.name AS department, c.end_date, c.value,
           DATEDIFF(DAY, {TODAY}, c.end_date) AS days_left
    FROM contracts AS c
    JOIN departments AS d ON d.department_id = c.department_id
"""
CANCEL_BY_SQL = f"""
    SELECT TOP 5 c.contract_id, c.counterparty, d.name AS department, c.end_date,
           {CANCEL_BY} AS cancel_by, DATEDIFF(DAY, {TODAY}, {CANCEL_BY}) AS days_left
    FROM contracts AS c
    JOIN departments AS d ON d.department_id = c.department_id
"""
BY_TYPE_SQL = "SELECT c.contract_type, COUNT(*) AS n, SUM(c.value) AS total FROM contracts AS c"
TOP_COUNTERPARTIES_SQL = (
    "SELECT TOP 5 c.counterparty, COUNT(*) AS n, SUM(c.value) AS total FROM contracts AS c"
)


def get_dashboard(user: dict, department_id: int | None = None) -> dict:
    """The dashboard numbers for what `user` may see, optionally for one department.

    The caller checks that the user may see `department_id` (can_see_department); the
    queries also keep the visibility condition, so a department outside the user's
    scope gives zeros, never data.
    """
    condition, params = _scope(user, department_id)
    with get_connection() as conn:
        cur = conn.cursor()
        t = cur.execute(f"{DASHBOARD_TOTALS_SQL} WHERE {condition}", *params).fetchone()
        soon = cur.execute(
            f"{ENDING_SOON_SQL} WHERE {condition} AND {_ending_within(90)}"
            " ORDER BY c.end_date, c.contract_id",
            *params,
        ).fetchall()
        notice = cur.execute(
            f"{CANCEL_BY_SQL} WHERE {condition} AND "
            f"({NOTICE_CONDITIONS['missed']} OR {NOTICE_CONDITIONS['upcoming']})"
            f" ORDER BY {CANCEL_BY}, c.contract_id",
            *params,
        ).fetchall()
        by_type = cur.execute(
            f"{BY_TYPE_SQL} WHERE {condition} AND {IN_FORCE}"
            " GROUP BY c.contract_type ORDER BY SUM(c.value) DESC, c.contract_type",
            *params,
        ).fetchall()
        top = cur.execute(
            f"{TOP_COUNTERPARTIES_SQL} WHERE {condition} AND {IN_FORCE}"
            " GROUP BY c.counterparty ORDER BY SUM(c.value) DESC, c.counterparty",
            *params,
        ).fetchall()
    return {
        "counts": {
            "total": t.total, "active": t.active, "coming_due": t.coming_due, "expired": t.expired,
        },
        "money": {
            "in_force_value": _money(t.in_force_value),
            "yearly_cost": _money(t.yearly_cost),
            "ending_value": _money(t.ending_value),
        },
        "ending": {f"d{n}": getattr(t, f"ending_{n}") for n in ENDING_WINDOWS},
        "ending_soon": [
            {"contract_id": r.contract_id, "counterparty": r.counterparty,
             "department": r.department, "end_date": r.end_date, "value": r.value,
             "days_left": r.days_left}
            for r in soon
        ],
        "notice": {
            "missed": t.notice_missed,
            "upcoming": t.notice_upcoming,
            "rows": [
                {"contract_id": r.contract_id, "counterparty": r.counterparty,
                 "department": r.department, "end_date": r.end_date,
                 "cancel_by": r.cancel_by, "days_left": r.days_left}
                for r in notice
            ],
        },
        "by_type": [
            {"contract_type": r.contract_type, "count": r.n, "value": _money(r.total)}
            for r in by_type
        ],
        "top_counterparties": [
            {"counterparty": r.counterparty, "count": r.n, "value": _money(r.total)}
            for r in top
        ],
    }


DEPARTMENT_SUMMARY_SQL = (
    "SELECT d.department_id, d.name, COUNT(c.contract_id) AS total, "
    + ", ".join(
        f"COUNT(CASE WHEN {cond} THEN 1 END) AS {name}" for name, cond in CATEGORY_CONDITIONS.items()
    )
    + f", COALESCE(SUM(CASE WHEN {IN_FORCE} THEN c.value END), 0) AS in_force_value"
    + " FROM departments AS d LEFT JOIN contracts AS c ON c.department_id = d.department_id"
)


def list_department_summaries(user: dict) -> list[dict]:
    """The departments `user` may see with their contract counts and in-force value, by name.

    Departments with no contracts are included (LEFT JOIN).
    """
    condition, params = visibility_condition(user, "d.department_id")
    sql = f"{DEPARTMENT_SUMMARY_SQL} WHERE {condition} GROUP BY d.department_id, d.name ORDER BY d.name"
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, *params).fetchall()
    return [
        {"department_id": r.department_id, "name": r.name, "total": r.total,
         "active": r.active, "coming_due": r.coming_due, "expired": r.expired,
         "in_force_value": _money(r.in_force_value)}
        for r in rows
    ]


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
    file_sha256,
) -> int:
    """Insert one contract and return its new contract_id.

    file_sha256 is the hash of the PDF; the database allows each hash once, so the same
    file can never become two contracts.
    """
    sql = """
        INSERT INTO contracts (
            title, department_id, created_by, status,
            counterparty, contract_type, services, start_date, end_date,
            auto_renew, notice_period_days, value, pdf_path, file_sha256
        )
        OUTPUT INSERTED.contract_id
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    row = cursor.execute(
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
        file_sha256,
    ).fetchone()
    return row.contract_id


# --- Contract categories -------------------------------------------------------

# The date comes from the database (GETDATE), never from Python. The three
# conditions do not overlap and cover every row (end_date is NOT NULL), so the
# counts add up to the total. They are fixed constants, never built from user
# input. The dashboard counts and the filtered list both use them, so the two
# cannot disagree.

# --- Contract list and detail -------------------------------------------------

LIST_CONTRACTS_SQL = f"""
    SELECT c.contract_id, c.counterparty, c.contract_type,
           d.name AS department, c.end_date, c.value, {STATE_SQL} AS state,
           {CANCEL_BY_OR_NULL} AS cancel_by
    FROM contracts AS c
    JOIN departments AS d ON d.department_id = c.department_id
"""
COUNT_CONTRACTS_SQL = """
    SELECT COUNT(*) AS n
    FROM contracts AS c
    JOIN departments AS d ON d.department_id = c.department_id
"""
NOTICE_FILTERS = tuple(NOTICE_CONDITIONS)
# In force = not ended yet; a list-only category (the dashboard money is about these).
LIST_CATEGORY_CONDITIONS = {**CATEGORY_CONDITIONS, "in_force": IN_FORCE}

# Sorting: the keys the list accepts, each mapped to fixed SQL (never user text). The flag
# marks columns that can be empty; those always sort last, whichever way you sort.
_STATE_RANK = (
    f"CASE WHEN {CATEGORY_CONDITIONS['expired']} THEN 2"
    f" WHEN {CATEGORY_CONDITIONS['coming_due']} THEN 1 ELSE 0 END"
)
SORT_COLUMNS = {
    "counterparty": ("c.counterparty", False),
    "contract_type": ("c.contract_type", False),
    "department": ("d.name", False),
    "end_date": ("c.end_date", False),
    "cancel_by": (CANCEL_BY_OR_NULL, True),
    "value": ("c.value", False),
    "state": (_STATE_RANK, False),
}
SORT_DIRECTIONS = {"asc": "ASC", "desc": "DESC"}
DEFAULT_SORT, DEFAULT_DIRECTION = "end_date", "asc"
PAGE_SIZE = 10
SEARCH_COLUMNS = ("c.counterparty", "c.services", "c.contract_type", "c.title")
MAX_SEARCH_WORDS = 5


def _like_pattern(word: str) -> str:
    """`word` as a contains-pattern for LIKE ... ESCAPE '\\', so % _ [ typed by a person
    match themselves instead of acting as wildcards."""
    for char in ("\\", "%", "_", "["):
        word = word.replace(char, "\\" + char)
    return f"%{word}%"


def search_words(text: str | None) -> list[str]:
    """The words of a search text (at most MAX_SEARCH_WORDS); every word must match."""
    return (text or "").split()[:MAX_SEARCH_WORDS]


def _contract_filters(
    user, category, department_id, contract_type, counterparty, ending_within, notice, search
) -> tuple[str, list]:
    """The WHERE clause and its parameters, in the order the ? marks appear, shared by the
    list and the count so they always agree. Every value is validated or bound."""
    if category is not None and category not in LIST_CATEGORY_CONDITIONS:
        raise ValueError(f"Unknown category: {category!r}")
    condition, params = _scope(user, department_id)
    params = list(params)
    where = f" WHERE {condition}"
    if category is not None:
        where += f" AND {LIST_CATEGORY_CONDITIONS[category]}"
    if contract_type is not None:
        where += " AND c.contract_type = ?"
        params.append(contract_type)
    if counterparty is not None:
        where += " AND c.counterparty = ?"
        params.append(counterparty)
    if ending_within is not None:
        if ending_within not in ENDING_WINDOWS:
            raise ValueError(f"Unknown window: {ending_within!r}")
        where += f" AND {IN_FORCE} AND c.end_date <= DATEADD(DAY, ?, {TODAY})"
        params.append(ending_within)
    if notice is not None:
        if notice not in NOTICE_CONDITIONS:
            raise ValueError(f"Unknown cancel-by filter: {notice!r}")
        where += f" AND {NOTICE_CONDITIONS[notice]}"
    for word in search_words(search):
        matches = " OR ".join(f"{col} LIKE ? ESCAPE '\\'" for col in SEARCH_COLUMNS)
        where += f" AND ({matches})"
        params.extend([_like_pattern(word)] * len(SEARCH_COLUMNS))
    return where, params


def _order_by(sort: str, direction: str) -> str:
    if sort not in SORT_COLUMNS:
        raise ValueError(f"Unknown sort column: {sort!r}")
    if direction not in SORT_DIRECTIONS:
        raise ValueError(f"Unknown sort direction: {direction!r}")
    expression, nullable = SORT_COLUMNS[sort]
    nulls_last = f"CASE WHEN {expression} IS NULL THEN 1 ELSE 0 END, " if nullable else ""
    return f" ORDER BY {nulls_last}{expression} {SORT_DIRECTIONS[direction]}, c.contract_id"


def list_contracts(
    user: dict,
    category: str | None = None,
    *,
    department_id: int | None = None,
    contract_type: str | None = None,
    counterparty: str | None = None,
    ending_within: int | None = None,
    notice: str | None = None,
    search: str | None = None,
    sort: str = DEFAULT_SORT,
    direction: str = DEFAULT_DIRECTION,
    page: int = 1,
    page_size: int = PAGE_SIZE,
) -> list[dict]:
    """One page of the contracts `user` may see.

    Filters (all combined with AND): one category, one department, an exact contract type
    or counterparty, "ends within N days" (N in ENDING_WINDOWS), a cancel-by state
    ("missed" or "upcoming") and search text (every word must appear in the counterparty,
    services, type or title). Sorted by one of SORT_COLUMNS; page numbers start at 1.
    Values are bound as parameters; sort keys and directions come from fixed lists.
    """
    if page < 1 or page_size < 1:
        raise ValueError("page and page_size must be at least 1")
    where, params = _contract_filters(
        user, category, department_id, contract_type, counterparty, ending_within, notice, search
    )
    sql = (
        LIST_CONTRACTS_SQL + where + _order_by(sort, direction)
        + " OFFSET ? ROWS FETCH NEXT ? ROWS ONLY"
    )
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, *params, (page - 1) * page_size, page_size).fetchall()
    return [
        {
            "contract_id": r.contract_id,
            "counterparty": r.counterparty,
            "contract_type": r.contract_type,
            "department": r.department,
            "end_date": r.end_date,
            "value": r.value,
            "state": r.state,
            "cancel_by": r.cancel_by,
        }
        for r in rows
    ]


def count_contracts(
    user: dict,
    category: str | None = None,
    *,
    department_id: int | None = None,
    contract_type: str | None = None,
    counterparty: str | None = None,
    ending_within: int | None = None,
    notice: str | None = None,
    search: str | None = None,
) -> int:
    """How many contracts match the same filters as list_contracts (for the page count)."""
    where, params = _contract_filters(
        user, category, department_id, contract_type, counterparty, ending_within, notice, search
    )
    with get_connection() as conn:
        return conn.cursor().execute(COUNT_CONTRACTS_SQL + where, *params).fetchone().n


EXPORT_LIMIT = 10_000
EXPORT_CONTRACTS_SQL = f"""
    SELECT c.contract_id, c.counterparty, c.contract_type, d.name AS department, c.title,
           c.services, c.start_date, c.end_date, {STATE_SQL} AS state,
           DATEDIFF(DAY, {TODAY}, c.end_date) AS days_left, c.auto_renew,
           c.notice_period_days, {CANCEL_BY_OR_NULL} AS cancel_by, c.value,
           {YEARLY_COST} AS yearly_cost
    FROM contracts AS c
    JOIN departments AS d ON d.department_id = c.department_id
"""


def export_contracts(
    user: dict,
    category: str | None = None,
    *,
    department_id: int | None = None,
    contract_type: str | None = None,
    counterparty: str | None = None,
    ending_within: int | None = None,
    notice: str | None = None,
    search: str | None = None,
    sort: str = DEFAULT_SORT,
    direction: str = DEFAULT_DIRECTION,
) -> list[dict]:
    """Every contract matching the list's filters (no paging, at most EXPORT_LIMIT), with
    the extra columns a spreadsheet wants. Same visibility rule as the list."""
    where, params = _contract_filters(
        user, category, department_id, contract_type, counterparty, ending_within, notice, search
    )
    sql = EXPORT_CONTRACTS_SQL.replace("SELECT c.contract_id", f"SELECT TOP ({EXPORT_LIMIT}) c.contract_id", 1)
    sql += where + _order_by(sort, direction)
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, *params).fetchall()
    return [
        {
            "contract_id": r.contract_id, "counterparty": r.counterparty,
            "contract_type": r.contract_type, "department": r.department, "title": r.title,
            "services": r.services, "start_date": r.start_date, "end_date": r.end_date,
            "state": r.state, "days_left": r.days_left, "auto_renew": bool(r.auto_renew),
            "notice_period_days": r.notice_period_days, "cancel_by": r.cancel_by,
            "value": r.value, "yearly_cost": _money(r.yearly_cost),
        }
        for r in rows
    ]


def log_export(user: dict, row_count: int, filters: str) -> None:
    """Record a CSV export (who, how many rows, which filters) in export_log.

    Called before the file is sent: if this fails the export fails, so no data leaves
    without a record. The filters text is cut to the column size.
    """
    with get_connection() as conn:
        conn.cursor().execute(
            "INSERT INTO export_log (user_id, row_count, filters) VALUES (?, ?, ?)",
            user["user_id"], row_count, filters[:500],
        )
        conn.commit()


def list_contract_types(user: dict) -> list[str]:
    """The contract types used by contracts `user` may see, for the filter drop-down."""
    condition, params = visibility_condition(user)
    sql = f"SELECT DISTINCT c.contract_type FROM contracts AS c WHERE {condition} ORDER BY c.contract_type"
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, *params).fetchall()
    return [r.contract_type for r in rows]


def get_contract(user: dict, contract_id: int) -> dict | None:
    """The fields shown on the detail page, or None.

    Besides the contract's own fields: the state, days left, cancel-by date and yearly cost
    (all worked out in SQL with the dashboard's rules) and where it came from, the
    approved upload with who uploaded and approved it (empty for a contract loaded
    directly). None means "no such contract" and "not one this user may see" alike, so
    the caller cannot tell them apart.
    """
    condition, params = visibility_condition(user)
    sql = f"""
        SELECT c.contract_id, c.title, c.department_id, d.name AS department,
               {STATE_SQL} AS state,
               c.counterparty, c.contract_type, c.services,
               c.start_date, c.end_date, c.auto_renew, c.notice_period_days,
               c.value, c.pdf_path, c.version,
               DATEDIFF(DAY, {TODAY}, c.end_date) AS days_left,
               CASE WHEN {HAS_CANCEL_BY} THEN {CANCEL_BY} END AS cancel_by,
               CASE WHEN {HAS_CANCEL_BY} THEN DATEDIFF(DAY, {TODAY}, {CANCEL_BY}) END
                    AS cancel_days_left,
               {YEARLY_COST} AS yearly_cost,
               u.upload_id, up.display_name AS uploaded_by_name, u.uploaded_at,
               rv.display_name AS reviewed_by_name, u.reviewed_at
        FROM contracts AS c
        JOIN departments AS d ON d.department_id = c.department_id
        LEFT JOIN contract_uploads AS u ON u.contract_id = c.contract_id
        LEFT JOIN users AS up ON up.user_id = u.uploaded_by
        LEFT JOIN users AS rv ON rv.user_id = u.reviewed_by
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
        "state": r.state,
        "counterparty": r.counterparty,
        "contract_type": r.contract_type,
        "services": r.services,
        "start_date": r.start_date,
        "end_date": r.end_date,
        "auto_renew": bool(r.auto_renew),
        "notice_period_days": r.notice_period_days,
        "value": r.value,
        "pdf_path": r.pdf_path,
        "version": r.version,
        "days_left": r.days_left,
        "cancel_by": r.cancel_by,
        "cancel_days_left": r.cancel_days_left,
        "yearly_cost": _money(r.yearly_cost),
        "upload_id": r.upload_id,
        "uploaded_by_name": r.uploaded_by_name,
        "uploaded_at": r.uploaded_at,
        "reviewed_by_name": r.reviewed_by_name,
        "reviewed_at": r.reviewed_at,
    }


EDIT_FIELDS = (
    "title", "counterparty", "contract_type", "services", "start_date", "end_date",
    "auto_renew", "notice_period_days", "value",
)
FIELD_LABELS_FOR_HISTORY = {
    "title": "Title", "counterparty": "Counterparty", "contract_type": "Contract type",
    "services": "Services", "start_date": "Start date", "end_date": "End date",
    "auto_renew": "Auto renews", "notice_period_days": "Notice period (days)", "value": "Value",
}


def _history_text(value) -> str | None:
    """A field value as the text kept in contract_changes (None stays None)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    return str(value)[:500]


def update_contract(user: dict, contract_id: int, version: int, fields: dict) -> list[dict] | None:
    """Correct a contract; returns the changes made, or None if the contract is gone or
    its version no longer matches (someone else edited it first).

    Only the EDIT_FIELDS in `fields` are used. The update and one contract_changes row per
    changed field are saved together, or not at all. If nothing changed, nothing is
    written and the version stays. The caller checks can_edit_contract and visibility.
    """
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            row = cursor.execute(
                f"SELECT {', '.join(EDIT_FIELDS)}, version FROM contracts WITH (UPDLOCK, ROWLOCK) "
                "WHERE contract_id = ?",
                contract_id,
            ).fetchone()
            if row is None or row.version != version:
                conn.rollback()
                return None
            changes = []
            for name in EDIT_FIELDS:
                old, new = getattr(row, name), fields[name]
                if isinstance(old, bool) or isinstance(new, bool):
                    old, new = (None if old is None else bool(old)), (None if new is None else bool(new))
                if old != new:
                    changes.append(
                        {"field": name, "old": _history_text(old), "new": _history_text(new)}
                    )
            if not changes:
                conn.rollback()
                return []
            sets = ", ".join(f"{c['field']} = ?" for c in changes)
            cursor.execute(
                f"UPDATE contracts SET {sets}, version = version + 1, updated_at = SYSUTCDATETIME() "
                "WHERE contract_id = ?",
                *[fields[c["field"]] for c in changes], contract_id,
            )
            for c in changes:
                cursor.execute(
                    "INSERT INTO contract_changes (contract_id, changed_by, field, old_value, new_value) "
                    "VALUES (?, ?, ?, ?, ?)",
                    contract_id, user["user_id"], c["field"], c["old"], c["new"],
                )
            conn.commit()
            return changes
        except BaseException:
            conn.rollback()
            raise


def list_contract_changes(user: dict, contract_id: int) -> list[dict]:
    """The correction history of a contract the user may see, newest first."""
    condition, params = visibility_condition(user)
    sql = f"""
        SELECT ch.field, ch.old_value, ch.new_value, ch.changed_at, u.display_name AS changed_by_name
        FROM contract_changes AS ch
        JOIN contracts AS c ON c.contract_id = ch.contract_id
        JOIN users AS u ON u.user_id = ch.changed_by
        WHERE ch.contract_id = ? AND {condition}
        ORDER BY ch.changed_at DESC, ch.change_id DESC
    """
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, contract_id, *params).fetchall()
    return [
        {"field": r.field, "label": FIELD_LABELS_FOR_HISTORY.get(r.field, r.field),
         "old": r.old_value, "new": r.new_value, "changed_at": r.changed_at,
         "changed_by_name": r.changed_by_name}
        for r in rows
    ]


def get_contract_pdf_path(user: dict, contract_id: int) -> str | None:
    """The stored PDF path (relative to PDF_BASE_DIR), or None.

    None means no such contract or one this user may not see.
    """
    condition, params = visibility_condition(user)
    sql = f"SELECT c.pdf_path FROM contracts AS c WHERE c.contract_id = ? AND {condition}"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, contract_id, *params).fetchone()
    return row.pdf_path if row else None


# --- Departments for forms ------------------------------------------------------


def list_departments(user: dict) -> list[dict]:
    """The departments `user` may see (id and name), by name. For form drop-downs."""
    condition, params = visibility_condition(user, "d.department_id")
    sql = f"SELECT d.department_id, d.name FROM departments AS d WHERE {condition} ORDER BY d.name"
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, *params).fetchall()
    return [{"department_id": r.department_id, "name": r.name} for r in rows]


def list_all_department_names() -> list[str]:
    """Every department name. For the extraction worker only, never shown to a user."""
    with get_connection() as conn:
        rows = conn.cursor().execute("SELECT name FROM departments ORDER BY name").fetchall()
    return [r.name for r in rows]


# --- Contract uploads -----------------------------------------------------------
# Every read for a user goes through visibility_condition on u.department_id, so an
# upload in another department looks exactly like a missing one.

UPLOAD_STATUSES = ("Processing", "Needs review", "Approved", "Rejected", "Failed")
# The contract fields a reviewer edits. Fixed names, never from user input.
UPLOAD_FIELDS = (
    "title",
    "counterparty",
    "contract_type",
    "services",
    "start_date",
    "end_date",
    "auto_renew",
    "notice_period_days",
    "value",
)

_UPLOAD_SELECT = f"""
    SELECT u.upload_id, u.original_filename, u.stored_path, u.file_sha256, u.file_size,
           u.page_count, u.department_id, d.name AS department, u.uploaded_by,
           up.display_name AS uploaded_by_name, u.uploaded_at, u.status,
           u.extraction_method, u.extraction_error, u.extraction_details,
           {", ".join("u." + f for f in UPLOAD_FIELDS)},
           u.reviewed_by, rv.display_name AS reviewed_by_name, u.reviewed_at,
           u.rejection_reason, u.contract_id
    FROM contract_uploads AS u
    JOIN departments AS d ON d.department_id = u.department_id
    JOIN users AS up ON up.user_id = u.uploaded_by
    LEFT JOIN users AS rv ON rv.user_id = u.reviewed_by
"""


def _upload_dict(r) -> dict:
    out = {
        "upload_id": r.upload_id,
        "original_filename": r.original_filename,
        "stored_path": r.stored_path,
        "file_sha256": r.file_sha256,
        "file_size": r.file_size,
        "page_count": r.page_count,
        "department_id": r.department_id,
        "department": r.department,
        "uploaded_by": r.uploaded_by,
        "uploaded_by_name": r.uploaded_by_name,
        "uploaded_at": r.uploaded_at,
        "status": r.status,
        "extraction_method": r.extraction_method,
        "extraction_error": r.extraction_error,
        "extraction_details": r.extraction_details,
        "reviewed_by": r.reviewed_by,
        "reviewed_by_name": r.reviewed_by_name,
        "reviewed_at": r.reviewed_at,
        "rejection_reason": r.rejection_reason,
        "contract_id": r.contract_id,
    }
    for f in UPLOAD_FIELDS:
        out[f] = getattr(r, f)
    if out["auto_renew"] is not None:
        out["auto_renew"] = bool(out["auto_renew"])
    return out


def find_duplicate_upload(file_sha256: str) -> int | None:
    """The id of an earlier upload of the same file that is not Rejected or Failed."""
    sql = """
        SELECT TOP 1 upload_id FROM contract_uploads
        WHERE file_sha256 = ? AND status NOT IN ('Rejected', 'Failed')
        ORDER BY upload_id
    """
    with get_connection() as conn:
        row = conn.cursor().execute(sql, file_sha256).fetchone()
    return row.upload_id if row else None


class DuplicateContract(Exception):
    """The file is already a contract. `contract_id` is that contract."""

    def __init__(self, contract_id: int | None):
        super().__init__(f"File already is contract {contract_id}")
        self.contract_id = contract_id


UNIQUE_FILE_HASH_CONSTRAINT = "uq_contracts_file_sha256"


def find_duplicate_contract(file_sha256: str) -> int | None:
    """The id of the contract made from the same file, or None."""
    with get_connection() as conn:
        row = conn.cursor().execute(
            "SELECT contract_id FROM contracts WHERE file_sha256 = ?", file_sha256
        ).fetchone()
    return row.contract_id if row else None


def create_upload(
    *, original_filename, stored_path, file_sha256, file_size, department_id, uploaded_by
) -> int:
    """Record a new upload in status Processing and return its id."""
    sql = """
        INSERT INTO contract_uploads (
            original_filename, stored_path, file_sha256, file_size, department_id, uploaded_by
        )
        OUTPUT INSERTED.upload_id
        VALUES (?, ?, ?, ?, ?, ?)
    """
    with get_connection() as conn:
        row = (
            conn.cursor()
            .execute(sql, original_filename, stored_path, file_sha256, file_size,
                     department_id, uploaded_by)
            .fetchone()
        )
        conn.commit()
    return row.upload_id


def get_upload_path_for_processing(upload_id: int) -> str | None:
    """The stored path of an upload in Processing, for the extraction worker only."""
    sql = "SELECT stored_path FROM contract_uploads WHERE upload_id = ? AND status = 'Processing'"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, upload_id).fetchone()
    return row.stored_path if row else None


def save_extraction(
    upload_id: int, *, method, page_count, text, details_json, fields: dict
) -> None:
    """Store what extraction found and move the upload to Needs review."""
    sets = ", ".join(f"{f} = ?" for f in UPLOAD_FIELDS)
    sql = f"""
        UPDATE contract_uploads
        SET status = 'Needs review', extraction_method = ?, page_count = ?,
            extracted_text = ?, extraction_details = ?, extraction_error = NULL, {sets}
        WHERE upload_id = ? AND status = 'Processing'
    """
    values = [fields.get(f) for f in UPLOAD_FIELDS]
    with get_connection() as conn:
        conn.cursor().execute(sql, method, page_count, text, details_json, *values, upload_id)
        conn.commit()


def mark_upload_failed(upload_id: int, error: str) -> None:
    sql = """
        UPDATE contract_uploads SET status = 'Failed', extraction_error = ?
        WHERE upload_id = ? AND status = 'Processing'
    """
    with get_connection() as conn:
        conn.cursor().execute(sql, error[:500], upload_id)
        conn.commit()


# An upload still Processing after this long was interrupted (for example by a restart).
STUCK_PROCESSING_MINUTES = 15


def retry_upload(user: dict, upload_id: int) -> bool:
    """Put a Failed (or stuck Processing) upload the user may see back into Processing."""
    condition, params = visibility_condition(user, "u.department_id")
    sql = f"""
        UPDATE u SET status = 'Processing', extraction_error = NULL
        FROM contract_uploads AS u
        WHERE u.upload_id = ? AND {condition}
          AND (u.status = 'Failed'
               OR (u.status = 'Processing'
                   AND u.uploaded_at < DATEADD(MINUTE, -{STUCK_PROCESSING_MINUTES}, SYSUTCDATETIME())))
    """
    with get_connection() as conn:
        count = conn.cursor().execute(sql, upload_id, *params).rowcount
        conn.commit()
    return count == 1


UPLOAD_VIEWS = ("mine", "review")


def list_uploads(
    user: dict, status: str | tuple | None = None, view: str | None = None
) -> list[dict]:
    """Uploads `user` may see, newest first.

    status limits to one status, or to any of a tuple of statuses. view "mine" limits to the user's own uploads; view
    "review" limits to uploads waiting for review that the user may approve.
    """
    statuses = (status,) if isinstance(status, str) else tuple(status or ())
    for each in statuses:
        if each not in UPLOAD_STATUSES:
            raise ValueError(f"Unknown upload status: {each!r}")
    if view is not None and view not in UPLOAD_VIEWS:
        raise ValueError(f"Unknown upload view: {view!r}")
    condition, params = visibility_condition(user, "u.department_id")
    sql = _UPLOAD_SELECT + f" WHERE {condition}"
    args = list(params)
    if view == "review":
        statuses = ("Needs review",)
        review_sql, review_params = reviewable_condition(user)
        sql += f" AND {review_sql}"
        args.extend(review_params)
    elif view == "mine":
        sql += " AND u.uploaded_by = ?"
        args.append(user["user_id"])
    if len(statuses) == 1:
        sql += " AND u.status = ?"
        args.extend(statuses)
    elif statuses:
        sql += " AND u.status IN (" + ", ".join("?" for _ in statuses) + ")"
        args.extend(statuses)
    sql += " ORDER BY u.uploaded_at DESC, u.upload_id DESC"
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, *args).fetchall()
    return [_upload_dict(r) for r in rows]


def count_uploads_awaiting_review(user: dict) -> int:
    """Uploads waiting for review that `user` may approve (never their own)."""
    condition, params = visibility_condition(user, "u.department_id")
    review_sql, review_params = reviewable_condition(user)
    sql = f"""
        SELECT COUNT(*) AS n FROM contract_uploads AS u
        WHERE u.status = 'Needs review' AND {condition} AND {review_sql}
    """
    with get_connection() as conn:
        return conn.cursor().execute(sql, *params, *review_params).fetchone().n


def count_my_uploads_awaiting_review(user: dict) -> int:
    """The user's own uploads that are waiting for someone else to approve."""
    condition, params = visibility_condition(user, "u.department_id")
    sql = f"""
        SELECT COUNT(*) AS n FROM contract_uploads AS u
        WHERE u.status = 'Needs review' AND u.uploaded_by = ? AND {condition}
    """
    with get_connection() as conn:
        return conn.cursor().execute(sql, user["user_id"], *params).fetchone().n


def get_upload(user: dict, upload_id: int) -> dict | None:
    """One upload, or None if it does not exist or `user` may not see it."""
    condition, params = visibility_condition(user, "u.department_id")
    sql = _UPLOAD_SELECT + f" WHERE u.upload_id = ? AND {condition}"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, upload_id, *params).fetchone()
    return _upload_dict(row) if row else None


def get_upload_text(user: dict, upload_id: int) -> str | None:
    """The text read from the PDF (for reviewers), or None."""
    condition, params = visibility_condition(user, "u.department_id")
    sql = f"""
        SELECT u.extracted_text FROM contract_uploads AS u
        WHERE u.upload_id = ? AND {condition}
    """
    with get_connection() as conn:
        row = conn.cursor().execute(sql, upload_id, *params).fetchone()
    return row.extracted_text if row else None


def update_upload_fields(user: dict, upload_id: int, department_id: int, fields: dict) -> bool:
    """Save a reviewer's corrections. Only for an upload in Needs review the user may see."""
    condition, params = visibility_condition(user, "u.department_id")
    sets = ", ".join(f"{f} = ?" for f in UPLOAD_FIELDS)
    sql = f"""
        UPDATE u SET department_id = ?, {sets}
        FROM contract_uploads AS u
        WHERE u.upload_id = ? AND u.status = 'Needs review' AND {condition}
    """
    values = [fields.get(f) for f in UPLOAD_FIELDS]
    with get_connection() as conn:
        count = conn.cursor().execute(sql, department_id, *values, upload_id, *params).rowcount
        conn.commit()
    return count == 1


def approve_upload(user: dict, upload_id: int, department_id: int, fields: dict) -> int | None:
    """In one transaction: insert the contract, mark the upload Approved and link them.

    Locks the upload row and checks again that it is in Needs review, that `user`
    may see it and may review it. Returns the new contract_id, or None if any check
    fails (nothing is written then).
    """
    condition, params = visibility_condition(user, "u.department_id")
    lock_sql = f"""
        SELECT u.upload_id, u.stored_path, u.file_sha256, u.department_id, u.uploaded_by
        FROM contract_uploads AS u WITH (UPDLOCK, ROWLOCK)
        WHERE u.upload_id = ? AND u.status = 'Needs review' AND {condition}
    """
    with get_connection() as conn:
        cursor = conn.cursor()
        try:
            row = cursor.execute(lock_sql, upload_id, *params).fetchone()
            upload = (
                {"department_id": row.department_id, "uploaded_by": row.uploaded_by}
                if row else None
            )
            if (
                row is None
                or not can_review(user, upload)
                or not can_review(user, {**upload, "department_id": department_id})
            ):
                conn.rollback()
                return None
            contract_id = insert_contract(
                cursor,
                department_id=department_id,
                created_by=row.uploaded_by,
                status="Approved",
                pdf_path=row.stored_path,
                file_sha256=row.file_sha256,
                **{f: fields[f] for f in UPLOAD_FIELDS},
            )
            sets = ", ".join(f"{f} = ?" for f in UPLOAD_FIELDS)
            cursor.execute(
                f"""
                UPDATE contract_uploads
                SET status = 'Approved', contract_id = ?, department_id = ?,
                    reviewed_by = ?, reviewed_at = SYSUTCDATETIME(), {sets}
                WHERE upload_id = ?
                """,
                contract_id, department_id, user["user_id"],
                *[fields[f] for f in UPLOAD_FIELDS], upload_id,
            )
            conn.commit()
        except pyodbc.IntegrityError as exc:
            conn.rollback()
            if UNIQUE_FILE_HASH_CONSTRAINT in str(exc):
                raise DuplicateContract(find_duplicate_contract(row.file_sha256)) from exc
            raise
        except BaseException:
            conn.rollback()
            raise
    return contract_id


def reject_upload(user: dict, upload_id: int, reason: str) -> bool:
    """Mark an upload Rejected. Checks visibility, status and the review rule."""
    upload = get_upload(user, upload_id)
    if upload is None or upload["status"] != "Needs review" or not can_review(user, upload):
        return False
    condition, params = visibility_condition(user, "u.department_id")
    sql = f"""
        UPDATE u SET status = 'Rejected', rejection_reason = ?,
               reviewed_by = ?, reviewed_at = SYSUTCDATETIME()
        FROM contract_uploads AS u
        WHERE u.upload_id = ? AND u.status = 'Needs review' AND u.uploaded_by <> ?
              AND {condition}
    """
    with get_connection() as conn:
        count = (
            conn.cursor()
            .execute(sql, reason[:500], user["user_id"], upload_id, user["user_id"], *params)
            .rowcount
        )
        conn.commit()
    return count == 1
