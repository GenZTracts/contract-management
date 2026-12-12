"""SQL for the contract detail page: read one contract, edit it, change its owner.

Who may see a contract is decided by db.queries.visibility_clause, and every query here
uses it, so a contract outside a person's scope looks exactly like one that does not
exist. Every query is parameterized; column names come only from the fixed lists below.
"""

from datetime import datetime, timezone
from decimal import Decimal

from db.connection import get_connection
from db.queries import _require, decision_blocked, visibility_clause

# Fields an edit may change. Department and PDF can never be changed here.
EDITABLE = (
    "title",
    "vendor",
    "contract_type",
    "services",
    "start_date",
    "end_date",
    "auto_renew",
    "notice_period_days",
    "value",
)
FIELD_LABELS = {
    "title": "Title",
    "vendor": "Vendor",
    "contract_type": "Contract type",
    "services": "Services",
    "start_date": "Start date",
    "end_date": "End date",
    "auto_renew": "Auto-renews",
    "notice_period_days": "Notice period (days)",
    "value": "Value",
    "status": "Approval",
    "rejection_reason": "Rejection reason",
    "owner": "Owner",
    "pdf_path": "Contract file",
}


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _as_text(field: str, value) -> str | None:
    """A value as the text kept in the change history (None when empty)."""
    if value is None or value == "":
        return None
    if field == "auto_renew":
        return "Yes" if value else "No"
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _find(cursor, user: dict, contract_id: int):
    """The contract row if this user may see it, else None."""
    visible, params = visibility_clause(user)
    sql = f"""
        SELECT c.*, d.name AS department
        FROM contracts AS c
        JOIN departments AS d ON d.department_id = c.department_id
        WHERE c.contract_id = ? AND {visible}
    """  # noqa: S608 - visible is a fixed fragment
    return cursor.execute(sql, contract_id, *params).fetchone()


def _record(cursor, contract_id: int, user_id: int, changes: list[tuple]) -> None:
    for field, old, new in changes:
        cursor.execute(
            "INSERT INTO contract_changes "
            "(contract_id, changed_by, changed_at, field, old_value, new_value) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            contract_id,
            user_id,
            _now(),
            field,
            old,
            new,
        )


def get_contract_detail(user: dict | None, contract_id: int) -> dict | None:
    """Every field of one contract, or None if it does not exist OR is out of scope."""
    visible, params = visibility_clause(user)
    sql = f"""
        SELECT c.*, d.name AS department, o.display_name AS owner_name,
               u.display_name AS loaded_by
        FROM contracts AS c
        JOIN departments AS d ON d.department_id = c.department_id
        LEFT JOIN users AS o ON o.user_id = c.owner_user_id
        LEFT JOIN users AS u ON u.user_id = c.created_by
        WHERE c.contract_id = ? AND {visible}
    """  # noqa: S608 - visible is a fixed fragment
    with get_connection() as conn:
        row = conn.cursor().execute(sql, contract_id, *params).fetchone()
    if row is None:
        return None
    return {
        "contract_id": row.contract_id,
        "department_id": row.department_id,
        "department": row.department,
        "status": row.status,
        "pdf_path": row.pdf_path,
        "owner_user_id": row.owner_user_id,
        "owner_name": row.owner_name,
        "loaded_by": row.loaded_by,
        "version": row.version,
        "updated_at": row.updated_at,
        **{field: getattr(row, field) for field in EDITABLE},
    }


def list_changes(contract_id: int) -> list[dict]:
    """The history of one contract, newest first. Call it only after the contract
    was found with get_contract_detail, which checks who may see it."""
    sql = """
        SELECT ch.changed_at, ch.field, ch.old_value, ch.new_value,
               u.display_name AS changed_by
        FROM contract_changes AS ch
        LEFT JOIN users AS u ON u.user_id = ch.changed_by
        WHERE ch.contract_id = ?
        ORDER BY ch.changed_at DESC, ch.change_id DESC
    """
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, contract_id).fetchall()
    return [
        {
            "changed_at": r.changed_at,
            "changed_by": r.changed_by or "Unknown",
            "field": FIELD_LABELS.get(r.field, r.field),
            "old_value": r.old_value,
            "new_value": r.new_value,
        }
        for r in rows
    ]


def list_owner_candidates(department_id: int) -> list[dict]:
    """Active Supervisors of one department: the people who can own its contracts."""
    sql = """
        SELECT user_id, display_name FROM users
        WHERE role = 'Supervisor' AND is_active = 1 AND department_id = ?
        ORDER BY display_name
    """
    with get_connection() as conn:
        rows = conn.cursor().execute(sql, department_id).fetchall()
    return [{"user_id": r.user_id, "display_name": r.display_name} for r in rows]


def update_contract(
    user: dict | None, contract_id: int, version: int, values: dict
) -> str:
    """Save an edit. Returns "updated", "unchanged", "stale" or "missing".

    "stale": the contract was changed after the form was opened, so nothing is saved.
    "missing": it does not exist or is out of scope. A changed contract goes back to
    Draft so it must be approved again, and every changed field is written to the
    history in the same transaction.
    """
    _require(user, "edit")
    if set(values) != set(EDITABLE):
        raise ValueError("An edit must give every editable field.")
    visible, params = visibility_clause(user)
    with get_connection() as conn:
        cursor = conn.cursor()
        row = _find(cursor, user, contract_id)
        if row is None:
            return "missing"
        if row.version != version:
            return "stale"
        changes = []
        for field in EDITABLE:
            old, new = (
                _as_text(field, getattr(row, field)),
                _as_text(field, values[field]),
            )
            if old != new:
                changes.append((field, old, new))
        if not changes:
            return "unchanged"
        if row.status != "Draft":
            changes.append(("status", row.status, "Draft"))
        assignments = ", ".join(f"{field} = ?" for field in EDITABLE)
        sql = (
            f"UPDATE contracts SET {assignments}, status = 'Draft', "  # noqa: S608
            "rejection_reason = NULL, version = version + 1, updated_at = ? "
            "WHERE contract_id = ? AND version = ? "
            "AND contract_id IN (SELECT c.contract_id FROM contracts AS c "
            f"WHERE {visible})"
        )
        cursor.execute(
            sql,
            *[values[field] for field in EDITABLE],
            _now(),
            contract_id,
            version,
            *params,
        )
        if cursor.rowcount == 0:
            return "stale"
        _record(cursor, contract_id, user["user_id"], changes)
    return "updated"


def set_owner(user: dict | None, contract_id: int, owner_user_id: int | None) -> str:
    """Give a contract an owner, or clear it with None.

    Returns "updated", "unchanged", "invalid" (not an active Supervisor of the contract's
    department) or "missing" (does not exist or is out of scope). Changing the owner
    does not send the contract back to Draft.
    """
    _require(user, "edit")
    with get_connection() as conn:
        cursor = conn.cursor()
        row = _find(cursor, user, contract_id)
        if row is None:
            return "missing"
        if row.owner_user_id == owner_user_id:
            return "unchanged"
        candidates = cursor.execute(
            "SELECT user_id, display_name FROM users "
            "WHERE role = 'Supervisor' AND is_active = 1 AND department_id = ?",
            row.department_id,
        ).fetchall()
        names = {r.user_id: r.display_name for r in candidates}
        if owner_user_id is not None and owner_user_id not in names:
            return "invalid"
        old_name = None
        if row.owner_user_id is not None:
            found = cursor.execute(
                "SELECT display_name FROM users WHERE user_id = ?", row.owner_user_id
            ).fetchone()
            old_name = found.display_name if found else None
        cursor.execute(
            "UPDATE contracts SET owner_user_id = ?, updated_at = ? "
            "WHERE contract_id = ?",
            owner_user_id,
            _now(),
            contract_id,
        )
        _record(
            cursor,
            contract_id,
            user["user_id"],
            [("owner", old_name, names.get(owner_user_id))],
        )
    return "updated"


def decide_contract(
    user: dict | None, contract_id: int, version: int, approve: bool, reason: str = ""
) -> str:
    """Approve or reject a Draft contract.

    Returns "approved", "rejected", "stale" (it changed after the page was shown, or is
    no longer a Draft), "forbidden" (the rules in decision_blocked say no) or "missing"
    (does not exist or is out of scope). A rejection needs a reason. The decision and its
    history rows are saved in one transaction.
    """
    _require(user, "approve")
    reason = reason.strip()
    if not approve and not 1 <= len(reason) <= 500:
        raise ValueError("A rejection needs a reason of 1 to 500 characters.")
    status = "Approved" if approve else "Rejected"
    with get_connection() as conn:
        cursor = conn.cursor()
        row = _find(cursor, user, contract_id)
        if row is None:
            return "missing"
        if row.version != version:
            return "stale"
        if row.status != "Draft":
            return "stale"
        if decision_blocked(user, row.status, row.created_by, row.department):
            return "forbidden"
        cursor.execute(
            "UPDATE contracts SET status = ?, rejection_reason = ?, decided_by = ?, "
            "decided_at = ?, version = version + 1, updated_at = ? "
            "WHERE contract_id = ? AND version = ? AND status = 'Draft'",
            status,
            None if approve else reason,
            user["user_id"],
            _now(),
            _now(),
            contract_id,
            version,
        )
        if cursor.rowcount == 0:
            return "stale"
        changes = [("status", "Draft", status)]
        if not approve:
            changes.append(("rejection_reason", None, reason))
        _record(cursor, contract_id, user["user_id"], changes)
    return status.lower()
