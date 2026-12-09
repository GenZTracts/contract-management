"""SQL for access requests, login and sessions. All SQL lives in the db folder.

Every query is parameterized; never build SQL from user input.
"""

from datetime import datetime

import pyodbc

from db.connection import get_connection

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


def get_user_by_email(email: str) -> dict | None:
    """Includes password_hash (None if the account has no password)."""
    sql = _SELECT_USER + ", u.password_hash" + _FROM_USER + " WHERE u.email = ?"
    with get_connection() as conn:
        row = conn.cursor().execute(sql, email).fetchone()
    return None if row is None else _user(row, with_hash=True)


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


def get_pending_password_hash(email: str) -> str | None:
    sql = (
        "SELECT password_hash FROM access_requests "
        "WHERE email = ? AND status = 'Pending'"
    )
    with get_connection() as conn:
        row = conn.cursor().execute(sql, email).fetchone()
    return None if row is None else row.password_hash


def create_admin(email: str, display_name: str, password_hash: str) -> int | None:
    """Used only by scripts/create_admin.py to create the first Admin."""
    sql = (
        "INSERT INTO users (email, display_name, role, is_active, password_hash) "
        "OUTPUT INSERTED.user_id VALUES (?, ?, 'Admin', 1, ?)"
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
        row = conn.cursor().execute(sql, token_hash).fetchone()
    return None if row is None else _user(row)


def delete_session(token_hash: str) -> None:
    with get_connection() as conn:
        conn.cursor().execute("DELETE FROM sessions WHERE token_hash = ?", token_hash)


_SELECT_REQUEST = (
    "r.request_id, r.email, r.display_name, d.name AS department_name, r.reason, "
    "r.status, r.submitted_at, r.decided_by, r.decided_at, r.decision_note "
    "FROM access_requests r "
    "JOIN departments d ON d.department_id = r.department_id"
)


def _requests(sql: str) -> list[dict]:
    with get_connection() as conn:
        cursor = conn.cursor().execute(sql)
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


def approve_request(request_id: int, role: str, decided_by: str, note: str) -> bool:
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
        "SELECT email, display_name, ?, department_id, 1, password_hash "
        "FROM access_requests WHERE request_id = ?"
    )
    clear = "UPDATE access_requests SET password_hash = NULL WHERE request_id = ?"
    with get_connection() as conn:
        cursor = conn.cursor()
        if cursor.execute(claim, decided_by, note or None, request_id).rowcount == 0:
            return False
        try:
            cursor.execute(add_user, role, request_id)
        except pyodbc.IntegrityError:
            conn.rollback()
            return False
        cursor.execute(clear, request_id)
    return True


def deny_request(request_id: int, decided_by: str, note: str) -> bool:
    """False if the request is not Pending."""
    sql = (
        "UPDATE access_requests SET status = 'Denied', decided_by = ?, "
        "decided_at = SYSUTCDATETIME(), decision_note = ?, password_hash = NULL "
        "WHERE request_id = ? AND status = 'Pending'"
    )
    with get_connection() as conn:
        return conn.cursor().execute(sql, decided_by, note, request_id).rowcount > 0
