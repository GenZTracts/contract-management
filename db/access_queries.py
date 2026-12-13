"""SQL for managing users, groups and permissions (the User and Groups tab).

All SQL lives in the db folder and every query is parameterized.
Nobody is ever deleted: a user or a group is made "not active" instead.
Each change writes a row to audit_log in the same transaction, so a change and
its log entry are saved together or not at all.
"""

from math import ceil

import pyodbc

from db.auth_queries import _audit, _user, _with_departments, join_core_group
from db.connection import get_connection
from db.queries import ACTIONS

_USER_SQL = (
    "SELECT u.user_id, u.email, u.display_name, u.role, u.is_active, "
    "u.department_id, d.name AS department_name, u.deactivated_at, u.created_at "
    "FROM users u LEFT JOIN departments d ON d.department_id = u.department_id"
)

# True when somebody other than user ? is an active User admin. The lock hints make
# two admins deactivating each other at the same moment take turns, so the system
# can never be left without a User admin.
_ANOTHER_ADMIN = (
    "EXISTS (SELECT 1 FROM users o WITH (UPDLOCK, HOLDLOCK) "
    "WHERE o.role = 'User Admin' AND o.is_active = 1 AND o.user_id <> ?)"
)


PER_PAGE_CHOICES = (10, 25, 50)  # rows per page a person may pick
PER_PAGE = PER_PAGE_CHOICES[0]  # and the one used until they pick
_ESCAPE = " ESCAPE '\\'"


def like_pattern(text: str) -> str:
    """A LIKE pattern that finds `text` anywhere, with %, _ and [ taken literally."""
    for char in ("\\", "%", "_", "["):
        text = text.replace(char, "\\" + char)
    return f"%{text}%"


def page_bounds(total: int, page: int, per_page: int) -> tuple[int, int, int]:
    """(page, pages, offset): the asked-for page kept inside 1..last page."""
    pages = max(1, ceil(total / per_page))
    page = min(max(int(page), 1), pages)
    return page, pages, (page - 1) * per_page


def _check_permissions(permissions) -> list[str]:
    unknown = set(permissions) - set(ACTIONS)
    if unknown:
        raise ValueError(f"Unknown permissions: {sorted(unknown)}")
    return sorted(set(permissions))


def _full_user(cursor, row) -> dict:
    user = _with_departments(cursor, _user(row))
    user["deactivated_at"] = row.deactivated_at
    user["created_at"] = row.created_at
    return user


def _attach_access(cursor, users: list[dict]) -> None:
    """Adds each person's groups: their one core group and any extra (custom) ones."""
    for user in users:
        user["groups"] = []
        user["core_group"] = None
    by_id = {u["user_id"]: u for u in users}
    for r in cursor.execute(
        "SELECT m.user_id, g.group_id, g.name, g.is_active, g.is_core, g.all_departments "
        "FROM group_members m JOIN user_groups g ON g.group_id = m.group_id "
        "ORDER BY g.is_core DESC, g.name"
    ).fetchall():
        if r.user_id in by_id:
            group = {
                "group_id": r.group_id,
                "name": r.name,
                "is_active": bool(r.is_active),
                "is_core": bool(r.is_core),
                "all_departments": bool(r.all_departments),
            }
            by_id[r.user_id]["groups"].append(group)
            if group["is_core"]:
                by_id[r.user_id]["core_group"] = group


# --- Users -----------------------------------------------------------------


def list_users() -> list[dict]:
    with get_connection() as conn:
        cursor = conn.cursor()
        rows = cursor.execute(_USER_SQL + " ORDER BY u.email").fetchall()
        users = [_full_user(cursor, r) for r in rows]
        _attach_access(cursor, users)
        return users


def search_users(
    search: str = "",
    status: str = "all",
    role: str = "",
    page: int = 1,
    per_page: int = PER_PAGE,
) -> dict:
    """One page of people matching a search (email or name) and a role.

    `totals` counts everyone the search and role match, so the Everyone / Active /
    Not active counts always agree with the list; `status` then narrows the list.
    """
    where, params = ["1 = 1"], []
    if search:
        like = like_pattern(search)
        where.append(
            f"(u.email LIKE ?{_ESCAPE} OR u.display_name LIKE ?{_ESCAPE})"
        )
        params += [like, like]
    if role:
        where.append("u.role = ?")
        params.append(role)
    matching = " AND ".join(where)
    listed = matching
    if status == "active":
        listed += " AND u.is_active = 1"
    elif status == "inactive":
        listed += " AND u.is_active = 0"
    count_sql = (
        "SELECT COUNT(*) AS everyone, "
        "COALESCE(SUM(CASE WHEN u.is_active = 1 THEN 1 ELSE 0 END), 0) AS active "
        "FROM users u WHERE " + matching
    )
    with get_connection() as conn:
        cursor = conn.cursor()
        counts = cursor.execute(count_sql, *params).fetchone()
        totals = {
            "all": counts.everyone,
            "active": counts.active,
            "inactive": counts.everyone - counts.active,
        }
        total = totals.get(status, totals["all"])
        page, pages, offset = page_bounds(total, page, per_page)
        rows = cursor.execute(
            _USER_SQL + " WHERE " + listed + " ORDER BY u.email, u.user_id "
            "OFFSET ? ROWS FETCH NEXT ? ROWS ONLY",
            *params,
            offset,
            per_page,
        ).fetchall()
        people = [_full_user(cursor, r) for r in rows]
        _attach_access(cursor, people)
    return {
        "people": people,
        "totals": totals,
        "total": total,
        "page": page,
        "pages": pages,
        "per_page": per_page,
    }


def get_user(user_id: int) -> dict | None:
    with get_connection() as conn:
        cursor = conn.cursor()
        row = cursor.execute(_USER_SQL + " WHERE u.user_id = ?", user_id).fetchone()
        if row is None:
            return None
        user = _full_user(cursor, row)
        _attach_access(cursor, [user])
        return user


def _replace_departments(cursor, user_id: int, department_ids: list[int]) -> None:
    cursor.execute("DELETE FROM user_departments WHERE user_id = ?", user_id)
    for department_id in department_ids[1:]:
        cursor.execute(
            "INSERT INTO user_departments (user_id, department_id) VALUES (?, ?)",
            user_id,
            department_id,
        )


def update_user(
    user_id: int,
    display_name: str,
    role: str,
    department_ids: list[int],
    acted_by: str,
    extra_group_ids: list[int] | None = None,
) -> bool:
    """Change a person's name, role (core group), departments and extra groups.

    False if there is no such person, the role is not a core group, or the change
    would take the last active User admin away from that role. The role label and the
    core group change together, in one transaction.
    extra_group_ids None leaves their extra groups alone.
    """
    sql = (
        "UPDATE users SET display_name = ?, role = ?, department_id = ? "
        "WHERE user_id = ? AND (role = ? OR role <> 'User Admin' OR is_active = 0 "
        f"OR {_ANOTHER_ADMIN})"
    )
    first = department_ids[0] if department_ids else None
    with get_connection() as conn:
        cursor = conn.cursor()
        before = cursor.execute(
            "SELECT email, role FROM users WHERE user_id = ?", user_id
        ).fetchone()
        if before is None:
            return False
        if not cursor.execute(
            "SELECT 1 FROM user_groups WHERE name = ? AND is_core = 1", role
        ).fetchone():
            return False
        changed = cursor.execute(
            sql, display_name, role, first, user_id, role, user_id
        ).rowcount
        if changed == 0:
            return False
        _replace_departments(cursor, user_id, department_ids)
        parts = []
        if before.role != role:
            cursor.execute(
                "DELETE FROM group_members WHERE user_id = ? AND is_core = 1", user_id
            )
            join_core_group(cursor, user_id, role)
            parts.append(f"role {before.role} -> {role}")
        if extra_group_ids is not None:
            old_groups = {
                r.group_id
                for r in cursor.execute(
                    "SELECT group_id FROM group_members WHERE user_id = ? AND is_core = 0",
                    user_id,
                )
            }
            cursor.execute(
                "DELETE FROM group_members WHERE user_id = ? AND is_core = 0", user_id
            )
            for group_id in sorted(set(extra_group_ids)):
                cursor.execute(
                    "INSERT INTO group_members (group_id, user_id, is_core) "
                    "SELECT group_id, ?, 0 FROM user_groups "
                    "WHERE group_id = ? AND is_core = 0",
                    user_id,
                    group_id,
                )
            if set(extra_group_ids) != old_groups:
                parts.append("groups")
        _audit(
            cursor, acted_by, "user.update", "user", user_id, before.email,
            "; ".join(parts) or "details",
        )
        return True


def set_user_active(user_id: int, active: bool, acted_by: str) -> bool:
    """Deactivate or reactivate a person. Deactivating ends their open sessions.

    False if nothing changed: no such person, already in that state, or they are
    the last active User admin.
    """
    if active:
        sql = (
            "UPDATE users SET is_active = 1, deactivated_at = NULL "
            "WHERE user_id = ? AND is_active = 0"
        )
        params = (user_id,)
    else:
        sql = (
            "UPDATE users SET is_active = 0, deactivated_at = SYSUTCDATETIME() "
            "WHERE user_id = ? AND is_active = 1 "
            f"AND (role <> 'User Admin' OR {_ANOTHER_ADMIN})"
        )
        params = (user_id, user_id)
    with get_connection() as conn:
        cursor = conn.cursor()
        if cursor.execute(sql, *params).rowcount == 0:
            return False
        if not active:
            cursor.execute("DELETE FROM sessions WHERE user_id = ?", user_id)
        email = cursor.execute(
            "SELECT email FROM users WHERE user_id = ?", user_id
        ).fetchone().email
        _audit(
            cursor,
            acted_by,
            "user.activate" if active else "user.deactivate",
            "user",
            user_id,
            email,
        )
        return True


def set_user_password(user_id: int, password_hash: str, acted_by: str) -> bool:
    """Set a new password and sign the person out everywhere."""
    with get_connection() as conn:
        cursor = conn.cursor()
        row = cursor.execute(
            "SELECT email FROM users WHERE user_id = ?", user_id
        ).fetchone()
        if row is None:
            return False
        cursor.execute(
            "UPDATE users SET password_hash = ? WHERE user_id = ?",
            password_hash,
            user_id,
        )
        cursor.execute("DELETE FROM sessions WHERE user_id = ?", user_id)
        _audit(cursor, acted_by, "user.password_reset", "user", user_id, row.email)
        return True


# --- Groups ----------------------------------------------------------------


def _group(row) -> dict:
    return {
        "group_id": row.group_id,
        "name": row.name,
        "description": row.description or "",
        "is_active": bool(row.is_active),
        "is_core": bool(row.is_core),
        "all_departments": bool(row.all_departments),
        "created_at": row.created_at,
        "deactivated_at": row.deactivated_at,
        "permissions": [],
        "members": [],
        "member_count": 0,
    }


_GROUP_SQL = (
    "SELECT group_id, name, description, is_active, is_core, all_departments, "
    "created_at, deactivated_at FROM user_groups"
)


def _fill_group(cursor, groups: list[dict]) -> None:
    by_id = {g["group_id"]: g for g in groups}
    for r in cursor.execute(
        "SELECT group_id, permission FROM group_permissions ORDER BY permission"
    ).fetchall():
        if r.group_id in by_id:
            by_id[r.group_id]["permissions"].append(r.permission)
    sql = (
        "SELECT m.group_id, u.user_id, u.email, u.display_name, u.role, u.is_active "
        "FROM group_members m JOIN users u ON u.user_id = m.user_id "
        "ORDER BY u.email"
    )
    for r in cursor.execute(sql).fetchall():
        if r.group_id in by_id:
            by_id[r.group_id]["members"].append(
                {
                    "user_id": r.user_id,
                    "email": r.email,
                    "display_name": r.display_name,
                    "role": r.role,
                    "is_active": bool(r.is_active),
                }
            )
    for g in groups:
        g["member_count"] = len(g["members"])


def list_groups() -> list[dict]:
    with get_connection() as conn:
        cursor = conn.cursor()
        groups = [_group(r) for r in cursor.execute(_GROUP_SQL + " ORDER BY is_core DESC, name")]
        _fill_group(cursor, groups)
        return groups


def search_groups(search: str = "") -> list[dict]:
    """Groups whose name or description contains the search text (all if empty)."""
    sql, params = _GROUP_SQL, []
    if search:
        like = like_pattern(search)
        sql += f" WHERE name LIKE ?{_ESCAPE} OR description LIKE ?{_ESCAPE}"
        params = [like, like]
    with get_connection() as conn:
        cursor = conn.cursor()
        groups = [
            _group(r)
            for r in cursor.execute(sql + " ORDER BY is_core DESC, name", *params)
        ]
        _fill_group(cursor, groups)
        return groups


def get_group(group_id: int) -> dict | None:
    with get_connection() as conn:
        cursor = conn.cursor()
        row = cursor.execute(_GROUP_SQL + " WHERE group_id = ?", group_id).fetchone()
        if row is None:
            return None
        groups = [_group(row)]
        _fill_group(cursor, groups)
        return groups[0]


def create_group(
    name: str, description: str, acted_by: str, all_departments: bool = False
) -> int | None:
    """The new (custom) group's id, or None if a group already has that name."""
    sql = (
        "INSERT INTO user_groups (name, description, all_departments) "
        "OUTPUT INSERTED.group_id VALUES (?, ?, ?)"
    )
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            group_id = (
                cursor.execute(sql, name, description or None, int(all_departments))
                .fetchone()
                .group_id
            )
            _audit(
                cursor, acted_by, "group.create", "group", group_id, name,
                "all departments" if all_departments else None,
            )
            return group_id
    except pyodbc.IntegrityError:
        return None


def update_group(
    group_id: int,
    name: str,
    description: str,
    acted_by: str,
    all_departments: bool | None = None,
) -> bool:
    """False if there is no such group or another group already has that name.

    all_departments None leaves the flag alone. Changing it changes what every member
    sees, so it is logged on its own.
    """
    try:
        with get_connection() as conn:
            cursor = conn.cursor()
            before = cursor.execute(
                "SELECT all_departments FROM user_groups WHERE group_id = ?", group_id
            ).fetchone()
            if before is None:
                return False
            flag = before.all_departments if all_departments is None else int(all_departments)
            if (
                cursor.execute(
                    "UPDATE user_groups SET name = ?, description = ?, "
                    "all_departments = ? WHERE group_id = ?",
                    name, description or None, flag, group_id,
                ).rowcount
                == 0
            ):
                return False
            _audit(cursor, acted_by, "group.update", "group", group_id, name)
            if bool(flag) != bool(before.all_departments):
                _audit(
                    cursor, acted_by, "group.all_departments", "group", group_id, name,
                    "now sees all departments" if flag else "no longer sees all departments",
                )
            return True
    except pyodbc.IntegrityError:
        return False


def set_group_active(group_id: int, active: bool, acted_by: str) -> bool:
    """A not-active group grants nothing but keeps its members and permissions."""
    if active:
        sql = (
            "UPDATE user_groups SET is_active = 1, deactivated_at = NULL "
            "WHERE group_id = ? AND is_active = 0"
        )
    else:
        sql = (
            "UPDATE user_groups SET is_active = 0, deactivated_at = SYSUTCDATETIME() "
            "WHERE group_id = ? AND is_active = 1 AND is_core = 0"
        )
    with get_connection() as conn:
        cursor = conn.cursor()
        if cursor.execute(sql, group_id).rowcount == 0:
            return False
        name = cursor.execute(
            "SELECT name FROM user_groups WHERE group_id = ?", group_id
        ).fetchone().name
        _audit(
            cursor,
            acted_by,
            "group.activate" if active else "group.deactivate",
            "group",
            group_id,
            name,
        )
        return True


def set_group_members(group_id: int, user_ids, acted_by: str) -> bool:
    """Replace the members of a group. Ids that are not users are ignored."""
    with get_connection() as conn:
        cursor = conn.cursor()
        group = cursor.execute(
            "SELECT name FROM user_groups WHERE group_id = ? AND is_core = 0", group_id
        ).fetchone()
        if group is None:  # no such group, or a core group (a person's role sets it)
            return False
        before = {
            r.email
            for r in cursor.execute(
                "SELECT u.email FROM group_members m "
                "JOIN users u ON u.user_id = m.user_id WHERE m.group_id = ?",
                group_id,
            )
        }
        cursor.execute("DELETE FROM group_members WHERE group_id = ?", group_id)
        for user_id in sorted(set(user_ids)):
            cursor.execute(
                "INSERT INTO group_members (group_id, user_id, is_core) "
                "SELECT ?, user_id, 0 FROM users WHERE user_id = ?",
                group_id,
                user_id,
            )
        after = {
            r.email
            for r in cursor.execute(
                "SELECT u.email FROM group_members m "
                "JOIN users u ON u.user_id = m.user_id WHERE m.group_id = ?",
                group_id,
            )
        }
        parts = []
        if after - before:
            parts.append("added " + ", ".join(sorted(after - before)))
        if before - after:
            parts.append("removed " + ", ".join(sorted(before - after)))
        _audit(
            cursor, acted_by, "group.members", "group", group_id, group.name,
            "; ".join(parts) or "no change",
        )
        return True


def set_group_permissions(group_id: int, permissions, acted_by: str) -> bool:
    """Replace what a group lets its members do."""
    wanted = _check_permissions(permissions)
    with get_connection() as conn:
        cursor = conn.cursor()
        group = cursor.execute(
            "SELECT name FROM user_groups WHERE group_id = ?", group_id
        ).fetchone()
        if group is None:
            return False
        cursor.execute("DELETE FROM group_permissions WHERE group_id = ?", group_id)
        for permission in wanted:
            cursor.execute(
                "INSERT INTO group_permissions (group_id, permission) VALUES (?, ?)",
                group_id,
                permission,
            )
        if not cursor.execute(
            "SELECT 1 FROM group_permissions gp JOIN user_groups g "
            "ON g.group_id = gp.group_id AND g.is_active = 1 "
            "WHERE gp.permission = 'view'"
        ).fetchone():
            conn.rollback()  # nobody could view a contract any more
            return False
        _audit(
            cursor, acted_by, "group.permissions", "group", group_id, group.name,
            ", ".join(wanted) or "none",
        )
        return True


# --- Change log ------------------------------------------------------------


_AUDIT_COLUMNS = (
    "audit_id, acted_at, acted_by, action, target_type, target_id, target_label, detail"
)


def search_audit(search: str = "", page: int = 1, per_page: int = PER_PAGE) -> dict:
    """One page of the change log, newest first, optionally filtered by text.

    The text may match who did it, what was done, who or what it was about, or the detail.
    """
    where, params = "", []
    if search:
        like = like_pattern(search)
        fields = ("acted_by", "action", "target_label", "detail")
        where = " WHERE " + " OR ".join(f"{f} LIKE ?{_ESCAPE}" for f in fields)
        params = [like] * len(fields)
    with get_connection() as conn:
        cursor = conn.cursor()
        total = cursor.execute("SELECT COUNT(*) FROM audit_log" + where, *params).fetchone()[0]
        page, pages, offset = page_bounds(total, page, per_page)
        cursor = cursor.execute(
            f"SELECT {_AUDIT_COLUMNS} FROM audit_log" + where
            + " ORDER BY acted_at DESC, audit_id DESC OFFSET ? ROWS FETCH NEXT ? ROWS ONLY",
            *params,
            offset,
            per_page,
        )
        names = [column[0] for column in cursor.description]
        entries = [dict(zip(names, row)) for row in cursor.fetchall()]
    return {
        "entries": entries,
        "total": total,
        "page": page,
        "pages": pages,
        "per_page": per_page,
    }


def list_audit(limit: int = 100) -> list[dict]:
    """The newest changes first."""
    sql = (
        "SELECT TOP (?) audit_id, acted_at, acted_by, action, target_type, "
        "target_id, target_label, detail FROM audit_log "
        "ORDER BY acted_at DESC, audit_id DESC"
    )
    with get_connection() as conn:
        cursor = conn.cursor().execute(sql, int(limit))
        names = [column[0] for column in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]
