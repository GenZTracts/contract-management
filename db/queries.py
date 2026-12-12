"""All SQL for the application lives in the db folder.

Who may see which contracts, and what they may do with them, is written once, here.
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


# --- Roles: what each may do ------------------------------------------------
# Any role not listed here may do nothing and sees nothing.

PERMISSIONS = {
    "Supervisor": frozenset({"view", "upload"}),
    "Manager": frozenset({"view", "upload", "approve", "edit"}),
    "VP": frozenset({"view", "upload", "approve", "edit"}),
    "Contract Admin": frozenset({"view", "upload", "approve", "edit"}),
    "Legal": frozenset({"view"}),
    "Finance": frozenset({"view"}),
    # User Admin manages users only (app/auth.py); it has no contract permissions.
}
# A Contract Admin approves only contracts of this department (the second name is the
# synthetic one used in development data).
CONTRACT_ADMIN_APPROVES = ("Facilities", "Synthetic Facilities")
# Roles that see every department.
ALL_CONTRACT_ROLES = frozenset({"Contract Admin", "Legal", "Finance"})
ACTIONS = ("view", "upload", "approve", "edit")

# Contract fields that upload and edit accept besides the title. Only these names
# ever reach the SQL text; the values are always parameters.
# pdf_path must be set by the server when it stores a file, never taken from a form.
DETAIL_COLUMNS = (
    "vendor",
    "contract_type",
    "services",
    "start_date",
    "end_date",
    "auto_renew",
    "notice_period_days",
    "value",
    "pdf_path",
    "file_hash",
)


def can(user: dict | None, action: str) -> bool:
    """True if the person's role allows the action, or it was granted to them or to
    one of their active groups (user["granted_permissions"]).

    A grant only adds the right to act. Which contracts the person can see still
    comes from their role and department in visibility_clause, so a grant never
    widens that. "Manage users" cannot be granted: it is not in ACTIONS.
    """
    user = user or {}
    return action in PERMISSIONS.get(user.get("role"), ()) or (
        action in ACTIONS and action in (user.get("granted_permissions") or ())
    )


def decision_blocked(
    user: dict | None, status: str, uploaded_by: int | None, department: str
) -> str | None:
    """Why this person may not approve or reject this contract, or None if they may.

    The one place the approval rules live. The Contracts page uses it to decide whether
    to show the buttons, and the database function checks it again before saving.
    """
    if not can(user, "approve"):
        return "Your role may not approve contracts."
    if status != "Draft":
        return "Only a Draft contract can be approved or rejected."
    if uploaded_by is not None and uploaded_by == user.get("user_id"):
        return "You cannot approve or reject a contract you uploaded."
    if user["role"] == "Contract Admin" and department not in CONTRACT_ADMIN_APPROVES:
        return "A Contract admin approves only Facilities contracts."
    return None


def _require(user: dict | None, action: str) -> None:
    if not can(user, action):
        raise PermissionError(f"This role may not {action} contracts.")


# --- Visibility: which contracts each role sees -----------------------------
#   Contract Admin, Legal, Finance   every contract
#   Supervisor, Manager, VP          contracts in their own department(s)
#   User Admin                       none


def department_ids(user: dict | None) -> list[int]:
    """The departments a user belongs to (a VP may have several)."""
    user = user or {}
    ids = user.get("department_ids")
    if ids is None:
        ids = [user["department_id"]] if user.get("department_id") is not None else []
    return list(ids)


def visibility_clause(user: dict | None) -> tuple[str, list]:
    """SQL condition on `contracts AS c` for what this user may see, and its values."""
    if not can(user, "view"):
        return "1 = 0", []
    if user["role"] in ALL_CONTRACT_ROLES:
        return "1 = 1", []
    ids = department_ids(user)
    if not ids:
        return "1 = 0", []
    marks = ", ".join("?" * len(ids))
    return f"c.department_id IN ({marks})", ids


def _detail_values(details: dict | None) -> tuple[list[str], list]:
    details = details or {}
    unknown = set(details) - set(DETAIL_COLUMNS)
    if unknown:
        raise ValueError(f"Unknown contract fields: {sorted(unknown)}")
    columns = [c for c in DETAIL_COLUMNS if c in details]
    return columns, [details[c] for c in columns]


def get_contracts(user: dict | None) -> list[dict]:
    """The contracts this user may view."""
    visible, params = visibility_clause(user)
    sql = f"""
        SELECT c.*, d.name AS department, u.display_name AS loaded_by
        FROM contracts AS c
        JOIN departments AS d ON d.department_id = c.department_id
        LEFT JOIN users AS u ON u.user_id = c.created_by
        WHERE {visible}
        ORDER BY c.title
    """  # noqa: S608 - visible is a fixed fragment
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, *params).fetchall()
    return [
        {
            "contract_id": r.contract_id,
            "title": r.title,
            "status": r.status,
            "department": r.department,
            "loaded_by": r.loaded_by,  # who uploaded it (the Manager dashboard groups by this)
            # Used by the approve / reject buttons. Older databases lack some columns.
            "uploaded_by": getattr(r, "created_by", None),
            "version": getattr(r, "version", None),
            "rejection_reason": getattr(r, "rejection_reason", None),
            # Not every database has these columns yet.
            **{name: getattr(r, name, None) for name in DETAIL_COLUMNS},
        }
        for r in rows
    ]


def get_contract(user: dict | None, contract_id: int) -> dict | None:
    """One contract, or None if it does not exist OR this user may not view it."""
    return next(
        (c for c in get_contracts(user) if c["contract_id"] == contract_id), None
    )


def upload_contract(
    user: dict | None, title: str, department_id: int, details: dict | None = None
) -> int:
    """Add a contract as a Draft, waiting for approval. Returns its id.

    Everyone except a Contract Admin may upload only into their own department(s).
    """
    _require(user, "upload")
    if user["role"] != "Contract Admin" and department_id not in department_ids(user):
        raise PermissionError("You may upload only into your own department.")
    columns, values = _detail_values(details)
    columns = ["title", "department_id", "created_by", "status", *columns]
    values = [title, department_id, user["user_id"], "Draft", *values]
    sql = (
        f"INSERT INTO contracts ({', '.join(columns)}) "  # noqa: S608 - fixed names
        f"OUTPUT INSERTED.contract_id VALUES ({', '.join('?' * len(values))})"
    )
    with get_connection() as conn:
        return conn.cursor().execute(sql, *values).fetchone().contract_id


def _update_visible(
    user: dict, contract_id: int, assignments: str, values: list, extra: str = ""
) -> bool:
    """Update one contract only if this user can see it. True if it changed."""
    visible, params = visibility_clause(user)
    sql = (
        f"UPDATE contracts SET {assignments} WHERE contract_id = ?{extra} "  # noqa: S608
        f"AND contract_id IN (SELECT c.contract_id FROM contracts AS c WHERE {visible})"
    )
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(sql, *values, contract_id, *params)
        return cursor.rowcount > 0


def edit_contract(
    user: dict | None, contract_id: int, title: str, details: dict | None = None
) -> bool:
    """Change a contract. It goes back to Draft, so the change must be approved."""
    _require(user, "edit")
    columns, values = _detail_values(details)
    assignments = ", ".join(f"{c} = ?" for c in ["title", *columns, "status"])
    return _update_visible(user, contract_id, assignments, [title, *values, "Draft"])


def approve_contract(user: dict | None, contract_id: int) -> bool:
    """Move a Draft contract to Approved."""
    _require(user, "approve")
    extra = " AND status = 'Draft'"
    if user["role"] == "Contract Admin":
        # Only Facilities contracts. The names are fixed constants, never user input.
        names = ", ".join(f"'{name}'" for name in CONTRACT_ADMIN_APPROVES)
        extra += (
            " AND department_id IN (SELECT department_id FROM departments "
            f"WHERE name IN ({names}))"
        )
    return _update_visible(user, contract_id, "status = 'Approved'", [], extra)


# --- Loading data: used by scripts/load_sample_contracts.py and scripts/create_dev_users.py ---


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


def contract_exists_by_file_hash(cursor, file_hash: str) -> bool:
    """True if a contract already has a PDF with this SHA-256, whatever it is named."""
    sql = "SELECT 1 FROM contracts WHERE file_hash = ?"
    return cursor.execute(sql, file_hash).fetchone() is not None


def set_file_hash_if_missing(cursor, pdf_path: str, file_hash: str) -> bool:
    """Record the hash of an existing contract's PDF. True if a row was updated."""
    sql = "UPDATE contracts SET file_hash = ? WHERE pdf_path = ? AND file_hash IS NULL"
    cursor.execute(sql, file_hash, pdf_path)
    return cursor.rowcount > 0


def contracts_missing_file_hash(cursor) -> list[tuple[int, str]]:
    """(contract_id, pdf_path) of every contract that has a PDF but no recorded hash."""
    sql = (
        "SELECT contract_id, pdf_path FROM contracts "
        "WHERE file_hash IS NULL AND pdf_path IS NOT NULL ORDER BY contract_id"
    )
    return [(r.contract_id, r.pdf_path) for r in cursor.execute(sql).fetchall()]


def set_file_hash_by_id(cursor, contract_id: int, file_hash: str) -> bool:
    """Record the hash of one contract's PDF. False if another contract already has it
    (the unique index refuses a second one)."""
    clash = "SELECT 1 FROM contracts WHERE file_hash = ? AND contract_id <> ?"
    if cursor.execute(clash, file_hash, contract_id).fetchone() is not None:
        return False
    sql = "UPDATE contracts SET file_hash = ? WHERE contract_id = ? AND file_hash IS NULL"
    cursor.execute(sql, file_hash, contract_id)
    return cursor.rowcount > 0


def insert_contract(
    cursor,
    *,
    title,
    department_id,
    created_by,
    status,
    vendor,
    contract_type,
    services,
    start_date,
    end_date,
    auto_renew,
    notice_period_days,
    value,
    pdf_path,
    file_hash=None,
) -> None:
    sql = """
        INSERT INTO contracts (
            title, department_id, created_by, status, vendor,
            contract_type, services, start_date, end_date, auto_renew,
            notice_period_days, value, pdf_path, file_hash
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    cursor.execute(
        sql,
        title,
        department_id,
        created_by,
        status,
        vendor,
        contract_type,
        services,
        start_date,
        end_date,
        auto_renew,
        notice_period_days,
        value,
        pdf_path,
        file_hash,
    )


def get_department_id_by_name(cursor, name: str) -> int | None:
    row = cursor.execute(
        "SELECT department_id FROM departments WHERE name = ?", name
    ).fetchone()
    return None if row is None else row.department_id


def migration_applied(cursor, filename: str) -> bool:
    sql = "SELECT 1 FROM schema_migrations WHERE filename = ?"
    return cursor.execute(sql, filename).fetchone() is not None


def insert_user_if_missing(
    cursor, email, display_name, role, department_id, password_hash
) -> bool:
    """Insert the user unless the email is already taken. True if inserted.

    Never updates an existing row, so other people's accounts on a shared
    database are left exactly as they are.
    """
    exists = cursor.execute(
        "SELECT 1 FROM users WHERE LOWER(email) = ?", email
    ).fetchone()
    if exists:
        return False
    cursor.execute(
        """
        INSERT INTO users (email, display_name, role, department_id, password_hash)
        VALUES (?, ?, ?, ?, ?)
        """,
        email,
        display_name,
        role,
        department_id,
        password_hash,
    )
    return True
