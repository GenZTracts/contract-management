"""SQL for access requests, login and sessions. All SQL lives in the db folder.

Every query is parameterized; never build SQL from user input.
"""

from datetime import datetime

import pyodbc

from db.approval_rules import open_steps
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
    """The newest request for this email, with its password hash and decisions."""
    sql = (
        "SELECT TOP (1) request_id, status, password_hash FROM access_requests "
        "WHERE email = ? ORDER BY request_id DESC"
    )
    with get_connection() as conn:
        cursor = conn.cursor()
        row = cursor.execute(sql, email).fetchone()
        if row is None:
            return None
        found = {
            "request_id": row.request_id,
            "status": row.status,
            "password_hash": row.password_hash,
        }
        found["approvals"] = _approvals(cursor, row.request_id)
    return found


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
) -> bool:
    """A Super Admin adds a staff account directly.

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
        cursor = conn.cursor()
        row = cursor.execute(sql, token_hash).fetchone()
        return None if row is None else _with_departments(cursor, _user(row))


def delete_session(token_hash: str) -> None:
    with get_connection() as conn:
        conn.cursor().execute("DELETE FROM sessions WHERE token_hash = ?", token_hash)


_SELECT_REQUEST = (
    "r.request_id, r.email, r.display_name, d.name AS department_name, r.reason, "
    "r.status, r.submitted_at, r.decided_by, r.decided_at, r.decision_note "
    "FROM access_requests r "
    "JOIN departments d ON d.department_id = r.department_id"
)


def _approvals(cursor, request_id: int) -> list[dict]:
    sql = (
        "SELECT step, decision, decided_by, decided_at, note FROM request_approvals "
        "WHERE request_id = ? ORDER BY decided_at"
    )
    cursor.execute(sql, request_id)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _requests(sql: str, *params) -> list[dict]:
    with get_connection() as conn:
        cursor = conn.cursor().execute(sql, *params)
        names = [column[0] for column in cursor.description]
        found = [dict(zip(names, row)) for row in cursor.fetchall()]
        for request in found:
            request["approvals"] = _approvals(cursor, request["request_id"])
    return found


def list_pending_requests() -> list[dict]:
    return _requests(
        "SELECT "
        + _SELECT_REQUEST
        + " WHERE r.status = 'Pending' ORDER BY r.submitted_at"
    )


def list_decided_requests() -> list[dict]:
    """The 50 most recently finished requests."""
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


def record_decision(
    request_id: int, step: str, approve: bool, decided_by: str, note: str
) -> bool:
    """Save one step's decision and finish the request if it is the last one.

    The account is created only when every step has approved. False if the
    request is finished, the step is not open, or the email already has an account.
    """
    # Locks the request row, so two final approvals cannot miss each other.
    lock = (
        "UPDATE access_requests SET status = status "
        "WHERE request_id = ? AND status = 'Pending'"
    )
    add_decision = (
        "INSERT INTO request_approvals (request_id, step, decision, decided_by, note) "
        "VALUES (?, ?, ?, ?, ?)"
    )
    finish = (
        "UPDATE access_requests SET status = ?, decided_by = ?, "
        "decided_at = SYSUTCDATETIME(), decision_note = ? WHERE request_id = ?"
    )
    add_user = (
        "INSERT INTO users "
        "(email, display_name, role, department_id, is_active, password_hash) "
        "SELECT email, display_name, 'Employee', department_id, 1, password_hash "
        "FROM access_requests WHERE request_id = ?"
    )
    clear = "UPDATE access_requests SET password_hash = NULL WHERE request_id = ?"
    with get_connection() as conn:
        cursor = conn.cursor()
        if cursor.execute(lock, request_id).rowcount == 0:
            return False
        approved = {
            a["step"]
            for a in _approvals(cursor, request_id)
            if a["decision"] == "Approved"
        }
        if step not in open_steps(approved):
            return False
        decision = "Approved" if approve else "Denied"
        cursor.execute(
            add_decision, request_id, step, decision, decided_by, note or None
        )
        if not approve:
            # The password hash stays so the person can log in to see the reason.
            cursor.execute(finish, "Denied", decided_by, note, request_id)
        elif not open_steps(approved | {step}):
            cursor.execute(finish, "Approved", decided_by, note or None, request_id)
            try:
                cursor.execute(add_user, request_id)
            except pyodbc.IntegrityError:
                conn.rollback()
                return False
            cursor.execute(clear, request_id)
    return True
