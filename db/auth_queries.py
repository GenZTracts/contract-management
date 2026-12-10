"""SQL for access requests, login and sessions. All SQL lives in the db folder.

Every query is parameterized; never build SQL from user input.
"""

import logging
from datetime import datetime

import pyodbc

from db.connection import get_connection

log = logging.getLogger(__name__)

_SELECT_USER = (
    "SELECT u.user_id, u.email, u.display_name, u.role, u.is_active, "
    "u.department_id, d.name AS department_name"
)
_FROM_USER = (
    " FROM users u LEFT JOIN departments d ON d.department_id = u.department_id"
)


def _user(row, with_hash: bool = False) -> dict:
    user = {
        "user_id": row.user_id,
        "email": row.email,
        "display_name": row.display_name,
        "role": row.role,
        "is_active": bool(row.is_active),
        "department_id": row.department_id,
        "department_name": row.department_name,
    }
    if with_hash:
        user["password_hash"] = row.password_hash
    return user


def list_departments() -> list[dict]:
    sql = "SELECT department_id, name FROM departments ORDER BY name"
    with get_connection() as conn:
        rows = conn.cursor().execute(sql).fetchall()
    return [{"department_id": r.department_id, "name": r.name} for r in rows]


def _with_departments(cursor, user: dict) -> dict:
    """Adds department_names: the user's own department plus any extra ones."""
    sql = (
        "SELECT d.name FROM user_departments ud "
        "JOIN departments d ON d.department_id = ud.department_id "
        "WHERE ud.user_id = ?"
    )
    names = {r.name for r in cursor.execute(sql, user["user_id"]).fetchall()}
    if user["department_name"]:
        names.add(user["department_name"])
    user["department_names"] = sorted(names)
    ids = {r.department_id for r in cursor.execute(
        "SELECT department_id FROM user_departments WHERE user_id = ?", user["user_id"]
    ).fetchall()}
    if user.get("department_id") is not None:
        ids.add(user["department_id"])
    user["department_ids"] = sorted(ids)
    return user


def _audit(
    cursor,
    acted_by: str,
    action: str,
    target_type: str,
    target_id: int | None,
    target_label: str | None,
    detail: str | None = None,
    optional: bool = False,
) -> None:
    """Add one row to the change log, in the same transaction as the change itself.

    optional=True is for the older sign-up flows: if migration 014 has not run
    yet there is no log table, and the sign-up must still work.
    """
    sql = (
        "INSERT INTO audit_log "
        "(acted_by, action, target_type, target_id, target_label, detail) "
        "VALUES (?, ?, ?, ?, ?, ?)"
    )
    try:
        cursor.execute(
            sql,
            acted_by[:255],
            action,
            target_type,
            target_id,
            (target_label or "")[:255] or None,
            (detail or "")[:500] or None,
        )
    except pyodbc.ProgrammingError:
        if not optional:
            raise
        log.warning("audit_log is missing; run the database migrations")


def _with_grants(cursor, user: dict) -> dict:
    """Adds granted_permissions: what this person may do beyond their role.

    It comes from permissions given to them and to their active groups. Before
    migration 014 has run the tables do not exist, so nothing is granted.
    """
    sql = (
        "SELECT permission FROM user_permissions WHERE user_id = ? "
        "UNION "
        "SELECT gp.permission FROM group_members gm "
        "JOIN user_groups g ON g.group_id = gm.group_id AND g.is_active = 1 "
        "JOIN group_permissions gp ON gp.group_id = g.group_id "
        "WHERE gm.user_id = ?"
    )
    try:
        rows = cursor.execute(sql, user["user_id"], user["user_id"]).fetchall()
    except pyodbc.ProgrammingError:
        log.warning("Permission tables are missing; run the database migrations")
        rows = []
    user["granted_permissions"] = sorted(r.permission for r in rows)
    return user


def get_user_by_email(email: str) -> dict | None:
    """Includes password_hash (None if the account has no password)."""
    sql = _SELECT_USER + ", u.password_hash" + _FROM_USER + " WHERE u.email = ?"
    with get_connection() as conn:
        cursor = conn.cursor()
        row = cursor.execute(sql, email).fetchone()
        if row is None:
            return None
        return _with_departments(cursor, _user(row, with_hash=True))


def create_access_request(
    email: str,
    display_name: str,
    department_id: int,
    reason: str,
    password_hash: str,
) -> None:
    """Save a Pending request.

    Does nothing if the email already has an account (active or not) or an open
    request. The caller is not told which, so the page cannot reveal it.
    """
    sql = (
        "INSERT INTO access_requests "
        "(email, display_name, department_id, reason, password_hash) "
        "SELECT ?, ?, ?, ?, ? "
        "WHERE NOT EXISTS (SELECT 1 FROM users WHERE email = ?) "
        "AND NOT EXISTS (SELECT 1 FROM access_requests "
        "WHERE email = ? AND status = 'Pending')"
    )
    try:
        with get_connection() as conn:
            conn.cursor().execute(
                sql,
                email,
                display_name,
                department_id,
                reason,
                password_hash,
                email,
                email,
            )
    except pyodbc.IntegrityError:  # the same email submitted twice at once
        pass


def get_latest_request(email: str) -> dict | None:
    """The newest request for this email, with its password hash."""
    sql = (
        "SELECT TOP (1) request_id, status, password_hash, decision_note "
        "FROM access_requests WHERE email = ? ORDER BY request_id DESC"
    )
    with get_connection() as conn:
        row = conn.cursor().execute(sql, email).fetchone()
    if row is None:
        return None
    return {
        "request_id": row.request_id,
        "status": row.status,
        "password_hash": row.password_hash,
        "decision_note": row.decision_note,
    }


def mark_notified(email: str) -> bool:
    """True the first time an approved person logs in, so they can be told."""
    sql = (
        "UPDATE access_requests SET notified_at = SYSUTCDATETIME() "
        "WHERE email = ? AND status = 'Approved' AND notified_at IS NULL"
    )
    with get_connection() as conn:
        return conn.cursor().execute(sql, email).rowcount > 0


def create_user(
    email: str,
    role: str,
    department_ids: list[int],
    password_hash: str,
    acted_by: str | None = None,
) -> bool:
    """A user admin adds a staff account directly.

    False if the email already has an account or an open request.
    """
    sql = (
        "INSERT INTO users "
        "(email, display_name, role, department_id, is_active, password_hash) "
        "OUTPUT INSERTED.user_id "
        "SELECT ?, ?, ?, ?, 1, ? "
        "WHERE NOT EXISTS (SELECT 1 FROM users WHERE email = ?) "
        "AND NOT EXISTS (SELECT 1 FROM access_requests "
        "WHERE email = ? AND status = 'Pending')"
    )
    first = department_ids[0] if department_ids else None
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            row = cursor.execute(
                sql, email, email[:100], role, first, password_hash, email, email
            ).fetchone()
            if row is None:
                return False
            for department_id in department_ids[1:]:
                cursor.execute(
                    "INSERT INTO user_departments (user_id, department_id) "
                    "VALUES (?, ?)",
                    row.user_id,
                    department_id,
                )
            if acted_by:
                _audit(
                    cursor, acted_by, "user.create", "user", row.user_id, email,
                    f"role {role}", optional=True,
                )
    except pyodbc.IntegrityError:
        return False
    return True


def list_users() -> list[dict]:
    sql = _SELECT_USER + _FROM_USER + " ORDER BY u.email"
    with get_connection() as conn:
        cursor = conn.cursor()
        rows = cursor.execute(sql).fetchall()
        return [_with_departments(cursor, _user(r)) for r in rows]


def create_admin(email: str, display_name: str, password_hash: str) -> int | None:
    """Used only by scripts/create_admin.py to create the first User admin."""
    sql = (
        "INSERT INTO users (email, display_name, role, is_active, password_hash) "
        "OUTPUT INSERTED.user_id VALUES (?, ?, 'User Admin', 1, ?)"
    )
    try:
        with get_connection() as conn:
            row = (
                conn.cursor()
                .execute(sql, email, display_name, password_hash)
                .fetchone()
            )
    except pyodbc.IntegrityError:
        return None
    return row.user_id


def create_session(user_id: int, token_hash: str, expires_at: datetime) -> None:
    """expires_at is a naive UTC datetime. Also clears out expired sessions."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM sessions WHERE expires_at < SYSUTCDATETIME()")
        cursor.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            token_hash,
            user_id,
            expires_at,
        )


def get_user_by_session(token_hash: str) -> dict | None:
    """The signed-in user, or None if the session is unknown, expired or inactive."""
    sql = (
        _SELECT_USER
        + " FROM sessions s JOIN users u ON u.user_id = s.user_id"
        + " LEFT JOIN departments d ON d.department_id = u.department_id"
        + " WHERE s.token_hash = ? AND s.expires_at > SYSUTCDATETIME()"
        + " AND u.is_active = 1"
    )
    with get_connection() as conn:
        cursor = conn.cursor()
        row = cursor.execute(sql, token_hash).fetchone()
        if row is None:
            return None
        return _with_grants(cursor, _with_departments(cursor, _user(row)))


def delete_session(token_hash: str) -> None:
    with get_connection() as conn:
        conn.cursor().execute("DELETE FROM sessions WHERE token_hash = ?", token_hash)


_SELECT_REQUEST = (
    "r.request_id, r.email, r.display_name, r.department_id, "
    "d.name AS department_name, r.reason, "
    "r.status, r.submitted_at, r.decided_by, r.decided_at, r.decision_note "
    "FROM access_requests r "
    "JOIN departments d ON d.department_id = r.department_id"
)


def _requests(sql: str, *params) -> list[dict]:
    with get_connection() as conn:
        cursor = conn.cursor().execute(sql, *params)
        names = [column[0] for column in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]


def list_pending_requests() -> list[dict]:
    return _requests(
        "SELECT "
        + _SELECT_REQUEST
        + " WHERE r.status = 'Pending' ORDER BY r.submitted_at"
    )


def list_decided_requests() -> list[dict]:
    """The 50 most recent decisions."""
    return _requests(
        "SELECT TOP 50 "
        + _SELECT_REQUEST
        + " WHERE r.status <> 'Pending' ORDER BY r.decided_at DESC"
    )


def get_request(request_id: int) -> dict | None:
    found = _requests(
        "SELECT " + _SELECT_REQUEST + " WHERE r.request_id = ?", request_id
    )
    return found[0] if found else None


def approve_request(
    request_id: int,
    role: str,
    keep_department: bool,
    extra_department_ids: list[int],
    decided_by: str,
    note: str,
) -> bool:
    """Create the account and record the decision, both or neither.

    False if the request is not Pending, or the email already has an account.
    """
    claim = (
        "UPDATE access_requests SET status = 'Approved', decided_by = ?, "
        "decided_at = SYSUTCDATETIME(), decision_note = ? "
        "WHERE request_id = ? AND status = 'Pending'"
    )
    add_user = (
        "INSERT INTO users "
        "(email, display_name, role, department_id, is_active, password_hash) "
        "OUTPUT INSERTED.user_id "
        "SELECT email, display_name, ?, CASE WHEN ? = 1 THEN department_id END, "
        "1, password_hash FROM access_requests WHERE request_id = ?"
    )
    clear = "UPDATE access_requests SET password_hash = NULL WHERE request_id = ?"
    with get_connection() as conn:
        cursor = conn.cursor()
        if cursor.execute(claim, decided_by, note or None, request_id).rowcount == 0:
            return False
        try:
            row = cursor.execute(
                add_user, role, int(keep_department), request_id
            ).fetchone()
        except pyodbc.IntegrityError:
            conn.rollback()
            return False
        for department_id in extra_department_ids:
            cursor.execute(
                "INSERT INTO user_departments (user_id, department_id) VALUES (?, ?)",
                row.user_id,
                department_id,
            )
        cursor.execute(clear, request_id)
        _audit(
            cursor, decided_by, "request.approve", "request", request_id, None,
            f"role {role}", optional=True,
        )
    return True


def deny_request(request_id: int, decided_by: str, note: str) -> bool:
    """False if the request is not Pending.

    The password hash stays so the person can log in to read the reason.
    """
    sql = (
        "UPDATE access_requests SET status = 'Denied', decided_by = ?, "
        "decided_at = SYSUTCDATETIME(), decision_note = ? "
        "WHERE request_id = ? AND status = 'Pending'"
    )
    with get_connection() as conn:
        cursor = conn.cursor()
        if cursor.execute(sql, decided_by, note, request_id).rowcount == 0:
            return False
        _audit(
            cursor, decided_by, "request.decline", "request", request_id, None,
            optional=True,
        )
        return True
