"""SQL for users, login and sessions. All SQL lives in the db folder.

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
    ids = {
        r.department_id
        for r in cursor.execute(
            "SELECT department_id FROM user_departments WHERE user_id = ?",
            user["user_id"],
        ).fetchall()
    }
    if user.get("department_id") is not None:
        ids.add(user["department_id"])
    user["department_ids"] = sorted(ids)
    return user


def join_core_group(cursor, user_id: int, role: str) -> bool:
    """Put the person in the core group named like their role. False if there is none.

    Every person has exactly one core group (the database enforces it); it gives them
    their permissions, and users.role is only its name.
    """
    return (
        cursor.execute(
            "INSERT INTO group_members (group_id, user_id, is_core) "
            "SELECT group_id, ?, 1 FROM user_groups WHERE name = ? AND is_core = 1",
            user_id,
            role,
        ).rowcount
        > 0
    )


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


def _with_access(cursor, user: dict) -> dict:
    """Adds permissions and all_departments, worked out from the person's active groups.

    permissions is every action any of their active groups allows; all_departments is
    True if any of those groups says its members see every department. This is the
    only place either is decided.
    """
    user_id = user["user_id"]
    user["permissions"] = sorted(
        r.permission
        for r in cursor.execute(
            "SELECT DISTINCT gp.permission FROM group_members gm "
            "JOIN user_groups g ON g.group_id = gm.group_id AND g.is_active = 1 "
            "JOIN group_permissions gp ON gp.group_id = g.group_id "
            "WHERE gm.user_id = ?",
            user_id,
        ).fetchall()
    )
    row = cursor.execute(
        "SELECT COUNT(*) AS n FROM group_members gm "
        "JOIN user_groups g ON g.group_id = gm.group_id AND g.is_active = 1 "
        "WHERE gm.user_id = ? AND g.all_departments = 1",
        user_id,
    ).fetchone()
    user["all_departments"] = row.n > 0
    return user


def get_user_by_email(email: str) -> dict | None:
    """For signing in: includes password_hash (None if the account has no password)
    and the lock state (needs migration 021)."""
    sql = (
        _SELECT_USER
        + ", u.password_hash, u.failed_login_count, u.locked_at"
        + _FROM_USER
        + " WHERE u.email = ?"
    )
    with get_connection() as conn:
        cursor = conn.cursor()
        row = cursor.execute(sql, email).fetchone()
        if row is None:
            return None
        user = _user(row, with_hash=True)
        user["failed_login_count"] = row.failed_login_count
        user["locked_at"] = row.locked_at
        return _with_departments(cursor, user)


def create_user(
    email: str,
    role: str,
    department_ids: list[int],
    password_hash: str,
    first_name: str | None = None,
    middle_name: str | None = None,
    last_name: str | None = None,
    acted_by: str | None = None,
    extra_group_ids: list[int] | None = None,
) -> bool:
    """A user admin adds a staff account directly.

    role is the name of a core group; the person is put in it, and in any extra
    (custom) groups given. False if the role is not a core group.

    Give first_name and last_name (middle_name may be None) to store the name
    parts; display_name is then "First Last". Without them the name columns are
    not used, so this still works before migration 020 has run.

    False if the email already has an account.
    """
    columns = "email, display_name, role, department_id, is_active, password_hash"
    marks = "?, ?, ?, ?, 1, ?"
    display = email[:100]
    name_values: list = []
    if first_name is not None or last_name is not None:
        columns += ", first_name, middle_name, last_name"
        marks += ", ?, ?, ?"
        name_values = [first_name, middle_name, last_name]
        display = f"{first_name or ''} {last_name or ''}".strip()[:100] or display
    # Only fixed strings are joined into the SQL; every value is a ? parameter.
    sql = (
        f"INSERT INTO users ({columns}) "
        "OUTPUT INSERTED.user_id "
        f"SELECT {marks} "
        "WHERE NOT EXISTS (SELECT 1 FROM users WHERE email = ?)"
    )
    first = department_ids[0] if department_ids else None
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            row = cursor.execute(
                sql, email, display, role, first, password_hash, *name_values, email
            ).fetchone()
            if row is None:
                return False
            if not join_core_group(cursor, row.user_id, role):
                conn.rollback()
                return False
            for group_id in extra_group_ids or ():
                cursor.execute(
                    "INSERT INTO group_members (group_id, user_id, is_core) "
                    "SELECT group_id, ?, 0 FROM user_groups "
                    "WHERE group_id = ? AND is_core = 0",
                    row.user_id,
                    group_id,
                )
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
    """Everyone, with the columns the Users list shows.

    Needs migration 020 (the name columns). The sign-in queries do not use them.
    """
    sql = (
        _SELECT_USER
        + ", u.first_name, u.middle_name, u.last_name, u.created_at"
        + _FROM_USER
        + " ORDER BY u.email"
    )
    with get_connection() as conn:
        cursor = conn.cursor()
        rows = cursor.execute(sql).fetchall()
        users = []
        for r in rows:
            user = _user(r)
            user["first_name"] = r.first_name
            user["middle_name"] = r.middle_name
            user["last_name"] = r.last_name
            user["created_at"] = r.created_at
            users.append(_with_departments(cursor, user))
        return users


def create_admin(email: str, display_name: str, password_hash: str) -> int | None:
    """Used only by scripts/create_admin.py to create the first User admin."""
    sql = (
        "INSERT INTO users (email, display_name, role, is_active, password_hash) "
        "OUTPUT INSERTED.user_id VALUES (?, ?, 'User Admin', 1, ?)"
    )
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            row = cursor.execute(sql, email, display_name, password_hash).fetchone()
            join_core_group(cursor, row.user_id, "User Admin")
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
        return _with_access(cursor, _with_departments(cursor, _user(row)))


def delete_session(token_hash: str) -> None:
    with get_connection() as conn:
        conn.cursor().execute("DELETE FROM sessions WHERE token_hash = ?", token_hash)
