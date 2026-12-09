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
# A Contract Admin approves only contracts of this department.
CONTRACT_ADMIN_APPROVES = "Facilities"
# Roles that see every department.
ALL_CONTRACT_ROLES = frozenset({"Contract Admin", "Legal", "Finance"})
ACTIONS = ("view", "upload", "approve", "edit")

# Contract fields that upload and edit accept besides the title. Only these names
# ever reach the SQL text; the values are always parameters.
# pdf_path must be set by the server when it stores a file, never taken from a form.
DETAIL_COLUMNS = (
    "counterparty",
    "contract_type",
    "services",
    "start_date",
    "end_date",
    "auto_renew",
    "notice_period_days",
    "value",
    "pdf_path",
)


def can(user: dict | None, action: str) -> bool:
    return action in PERMISSIONS.get((user or {}).get("role"), ())


def _require(user: dict | None, action: str) -> None:
    if not can(user, action):
        raise PermissionError(f"This role may not {action} contracts.")


# --- Visibility: which contracts each role sees -----------------------------
#   Contract Admin, Legal, Finance   every contract
#   Manager, VP                      contracts in their own department(s)
#   Supervisor                       contracts they uploaded themselves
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
    if user["role"] == "Supervisor":
        if user.get("user_id") is None:
            return "1 = 0", []
        return "c.created_by = ?", [user["user_id"]]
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
        SELECT c.*, d.name AS department
        FROM contracts AS c
        JOIN departments AS d ON d.department_id = c.department_id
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
        # Only Facilities contracts. The name is a fixed constant, never user input.
        extra += (
            " AND department_id IN (SELECT department_id FROM departments "
            f"WHERE name = '{CONTRACT_ADMIN_APPROVES}')"
        )
    return _update_visible(user, contract_id, "status = 'Approved'", [], extra)
