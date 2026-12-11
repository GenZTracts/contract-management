"""SQL for forgot-password requests, reset links, account lock and notifications.

All SQL lives in the db folder. Every value is a ? parameter; the only text
joined into a statement is fixed text written in this file.
"""

import pyodbc

from db.auth_queries import _audit
from db.connection import get_connection

MAX_FAILED_LOGINS = 3  # the third wrong password locks the account
LINK_HOURS = 24  # how long a one-time reset link works


# --- Lock after wrong passwords ---------------------------------------------


def record_failed_login(user_id: int) -> bool:
    """Count one wrong password for an active account.

    True only for the attempt that locks it; that same transaction adds the
    notification for the User Admins, so there is exactly one per lock.
    """
    sql = (
        "UPDATE users SET failed_login_count = failed_login_count + 1, "
        "locked_at = CASE WHEN locked_at IS NULL "
        "AND failed_login_count + 1 >= ? THEN SYSUTCDATETIME() ELSE locked_at END "
        "OUTPUT DELETED.locked_at AS before_lock, INSERTED.locked_at AS after_lock "
        "WHERE user_id = ? AND is_active = 1"
    )
    with get_connection() as conn:
        cursor = conn.cursor()
        row = cursor.execute(sql, MAX_FAILED_LOGINS, user_id).fetchone()
        just_locked = row is not None and row.before_lock is None and row.after_lock
        if just_locked:
            cursor.execute(
                "INSERT INTO notifications (kind, user_id) VALUES ('AccountLocked', ?)",
                user_id,
            )
        return bool(just_locked)


def reset_failed_logins(user_id: int) -> None:
    """A good password ends the run of wrong ones."""
    with get_connection() as conn:
        conn.cursor().execute(
            "UPDATE users SET failed_login_count = 0 "
            "WHERE user_id = ? AND failed_login_count <> 0",
            user_id,
        )


# --- Forgot password --------------------------------------------------------


def create_reset_request(user_id: int, note: str) -> bool:
    """Save a request and notify the User Admins. False if one is already waiting."""
    sql = (
        "INSERT INTO password_reset_requests (user_id, note) "
        "OUTPUT INSERTED.request_id "
        "SELECT ?, ? WHERE NOT EXISTS ("
        "SELECT 1 FROM password_reset_requests WHERE user_id = ? AND status = 'Pending')"
    )
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            row = cursor.execute(sql, user_id, note or None, user_id).fetchone()
            if row is None:
                return False
            cursor.execute(
                "INSERT INTO notifications (kind, user_id, request_id) "
                "VALUES ('PasswordRequest', ?, ?)",
                user_id,
                row.request_id,
            )
            return True
    except pyodbc.IntegrityError:  # the same person asked twice at once
        return False


def consume_declined_notice(user_id: int) -> bool:
    """True once for a declined request, so the person is told exactly once."""
    sql = (
        "UPDATE password_reset_requests SET decline_shown = 1 "
        "OUTPUT INSERTED.request_id "
        "WHERE user_id = ? AND status = 'Declined' AND decline_shown = 0"
    )
    with get_connection() as conn:
        return conn.cursor().execute(sql, user_id).fetchone() is not None


# --- Notifications for the User Admins --------------------------------------

_SELECT_OPEN = (
    "SELECT n.notification_id, n.kind, n.created_at, u.email, u.display_name, "
    "r.note FROM notifications n "
    "JOIN users u ON u.user_id = n.user_id "
    "LEFT JOIN password_reset_requests r ON r.request_id = n.request_id "
    "WHERE n.handled_at IS NULL"
)


def list_open_notifications() -> list[dict]:
    with get_connection() as conn:
        rows = conn.cursor().execute(_SELECT_OPEN + " ORDER BY n.created_at").fetchall()
    return [
        {
            "notification_id": r.notification_id,
            "kind": r.kind,
            "created_at": r.created_at,
            "email": r.email,
            "display_name": r.display_name,
            "note": r.note,
        }
        for r in rows
    ]


def count_open_notifications() -> int:
    with get_connection() as conn:
        return (
            conn.cursor()
            .execute("SELECT COUNT(*) FROM notifications WHERE handled_at IS NULL")
            .fetchone()[0]
        )


def _handle(cursor, notification_id: int, kind: str, admin_id: int):
    """Claim an open notification of this kind. None if it was already handled."""
    return cursor.execute(
        "UPDATE notifications SET handled_by = ?, handled_at = SYSUTCDATETIME() "
        "OUTPUT INSERTED.user_id, INSERTED.request_id "
        "WHERE notification_id = ? AND kind = ? AND handled_at IS NULL",
        admin_id,
        notification_id,
        kind,
    ).fetchone()


def _add_link(cursor, token_hash: str, user_id: int, admin_id: int) -> None:
    cursor.execute(
        "INSERT INTO password_reset_tokens (token_hash, user_id, created_by, expires_at) "
        "VALUES (?, ?, ?, DATEADD(hour, ?, SYSUTCDATETIME()))",
        token_hash,
        user_id,
        admin_id,
        LINK_HOURS,
    )


def _email(cursor, user_id: int) -> str:
    return (
        cursor.execute("SELECT email FROM users WHERE user_id = ?", user_id)
        .fetchone()
        .email
    )


def approve_request(
    notification_id: int, admin_id: int, admin_email: str, token_hash: str
) -> bool:
    """Approve a forgot-password request and store the hash of its one-time link."""
    with get_connection() as conn:
        cursor = conn.cursor()
        claimed = _handle(cursor, notification_id, "PasswordRequest", admin_id)
        if claimed is None:
            return False
        cursor.execute(
            "UPDATE password_reset_requests SET status = 'Approved', decided_by = ?, "
            "decided_at = SYSUTCDATETIME() WHERE request_id = ?",
            admin_id,
            claimed.request_id,
        )
        _add_link(cursor, token_hash, claimed.user_id, admin_id)
        _audit(
            cursor, admin_email, "password.approve", "user", claimed.user_id,
            _email(cursor, claimed.user_id),
        )  # fmt: skip
        return True


def decline_request(notification_id: int, admin_id: int, admin_email: str) -> bool:
    with get_connection() as conn:
        cursor = conn.cursor()
        claimed = _handle(cursor, notification_id, "PasswordRequest", admin_id)
        if claimed is None:
            return False
        cursor.execute(
            "UPDATE password_reset_requests SET status = 'Declined', decided_by = ?, "
            "decided_at = SYSUTCDATETIME() WHERE request_id = ?",
            admin_id,
            claimed.request_id,
        )
        _audit(
            cursor, admin_email, "password.decline", "user", claimed.user_id,
            _email(cursor, claimed.user_id),
        )  # fmt: skip
        return True


def unlock_with_link(
    notification_id: int, admin_id: int, admin_email: str, token_hash: str
) -> bool:
    """Unlock a locked account and store the hash of a one-time reset link."""
    with get_connection() as conn:
        cursor = conn.cursor()
        claimed = _handle(cursor, notification_id, "AccountLocked", admin_id)
        if claimed is None:
            return False
        cursor.execute(
            "UPDATE users SET failed_login_count = 0, locked_at = NULL "
            "WHERE user_id = ?",
            claimed.user_id,
        )
        _add_link(cursor, token_hash, claimed.user_id, admin_id)
        _audit(
            cursor, admin_email, "user.unlock", "user", claimed.user_id,
            _email(cursor, claimed.user_id),
        )  # fmt: skip
        return True


# --- The one-time reset link ------------------------------------------------


def find_valid_link(token_hash: str) -> dict | None:
    """The person a link belongs to, if it is unused, not expired and they are active."""
    sql = (
        "SELECT t.user_id, u.email FROM password_reset_tokens t "
        "JOIN users u ON u.user_id = t.user_id "
        "WHERE t.token_hash = ? AND t.used_at IS NULL "
        "AND t.expires_at > SYSUTCDATETIME() AND u.is_active = 1"
    )
    with get_connection() as conn:
        row = conn.cursor().execute(sql, token_hash).fetchone()
    return None if row is None else {"user_id": row.user_id, "email": row.email}


def use_link(token_hash: str, password_hash: str) -> bool:
    """Spend the link and set the new password, both or neither.

    Also clears any lock and signs the person out everywhere. False if the link
    was already used, has expired, or the account is not active.
    """
    with get_connection() as conn:
        cursor = conn.cursor()
        row = cursor.execute(
            "UPDATE password_reset_tokens SET used_at = SYSUTCDATETIME() "
            "OUTPUT INSERTED.user_id "
            "WHERE token_hash = ? AND used_at IS NULL "
            "AND expires_at > SYSUTCDATETIME()",
            token_hash,
        ).fetchone()
        if row is None:
            return False
        changed = cursor.execute(
            "UPDATE users SET password_hash = ?, failed_login_count = 0, "
            "locked_at = NULL WHERE user_id = ? AND is_active = 1",
            password_hash,
            row.user_id,
        ).rowcount
        if changed == 0:
            conn.rollback()
            return False
        cursor.execute("DELETE FROM sessions WHERE user_id = ?", row.user_id)
        email = _email(cursor, row.user_id)
        _audit(cursor, email, "password.reset_by_link", "user", row.user_id, email)
        return True
