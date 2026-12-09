"""SQL for sign-up, login and sessions. All SQL lives in the db folder.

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


def create_user(
    email: str, display_name: str, password_hash: str, department_id: int
) -> int | None:
    """New sign-ups are Supervisors (the role that sees the least) and inactive
    until a Superadmin approves them and chooses their real role.

    Returns the new user_id, or None if the email is already registered.
    """
    sql = (
        "INSERT INTO users (email, display_name, role, department_id, is_active, "
        "password_hash) OUTPUT INSERTED.user_id VALUES (?, ?, 'Supervisor', ?, 0, ?)"
    )
    try:
        with get_connection() as conn:
            row = (
                conn.cursor()
                .execute(sql, email, display_name, department_id, password_hash)
                .fetchone()
            )
    except pyodbc.IntegrityError:
        return None
    return row.user_id


def create_active_user(
    email: str,
    display_name: str,
    password_hash: str,
    role: str,
    department_id: int | None,
    vp_department_ids: tuple[int, ...] = (),
) -> int | None:
    """Create an already-approved user. Used only by scripts/create_user.py,
    which is how the first Superadmin (and development test users) get made.

    Returns the new user_id, or None if the email is already registered.
    """
    sql = (
        "INSERT INTO users (email, display_name, role, department_id, is_active, "
        "password_hash) OUTPUT INSERTED.user_id VALUES (?, ?, ?, ?, 1, ?)"
    )
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            row = cursor.execute(
                sql, email, display_name, role, department_id, password_hash
            ).fetchone()
            _set_vp_departments(cursor, row.user_id, vp_department_ids)
    except pyodbc.IntegrityError:
        return None
    return row.user_id


def _set_vp_departments(cursor, user_id: int, department_ids) -> None:
    """Replace the departments listed under a Vice President."""
    cursor.execute("DELETE FROM user_departments WHERE user_id = ?", user_id)
    for department_id in department_ids:
        cursor.execute(
            "INSERT INTO user_departments (user_id, department_id) VALUES (?, ?)",
            user_id,
            department_id,
        )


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


def list_pending_users() -> list[dict]:
    sql = (
        _SELECT_USER
        + ", u.created_at"
        + _FROM_USER
        + " WHERE u.is_active = 0 AND u.password_hash IS NOT NULL"
        + " ORDER BY u.created_at"
    )
    with get_connection() as conn:
        rows = conn.cursor().execute(sql).fetchall()
    users = []
    for r in rows:
        user = _user(r)
        user["created_at"] = r.created_at
        users.append(user)
    return users


def approve_user(
    user_id: int, role: str, vp_department_ids: tuple[int, ...] = ()
) -> bool:
    """Activate a pending user with the given role, in one transaction.

    For a Vice President, `vp_department_ids` are the departments listed under
    them. False if there was nothing to approve.
    """
    sql = "UPDATE users SET is_active = 1, role = ? WHERE user_id = ? AND is_active = 0"
    with get_connection() as conn:
        cursor = conn.cursor()
        if cursor.execute(sql, role, user_id).rowcount == 0:
            return False
        _set_vp_departments(
            cursor, user_id, vp_department_ids if role == "Vice President" else ()
        )
        return True
