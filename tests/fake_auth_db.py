"""In-memory stand-in for db.auth_queries, so tests need no SQL Server."""

from datetime import datetime, timedelta, timezone

from db import access_queries, auth_queries, password_reset

NAMES = (
    "list_departments",
    "get_user_by_email",
    "create_user",
    "list_users",
    "create_admin",
    "create_session",
    "get_user_by_session",
    "delete_session",
)


# The core groups the migrations seed: name -> (permissions, sees all departments).
CORE_GROUPS = {
    "Supervisor": (("view", "upload"), False),
    "Manager": (("view", "upload", "approve", "edit"), False),
    "VP": (("view", "upload", "approve", "edit"), False),
    "Contract Admin": (("view", "upload", "approve", "edit"), True),
    "Legal": (("view",), True),
    "Finance": (("view",), True),
    "User Admin": ((), False),
}

ACCESS_NAMES = (
    "list_users",
    "get_user",
    "update_user",
    "set_user_active",
    "set_user_password",
    "list_groups",
    "get_group",
    "create_group",
    "update_group",
    "set_group_active",
    "set_group_members",
    "set_group_permissions",
    "list_audit",
    "search_users",
    "search_groups",
    "search_audit",
)

RESET_NAMES = (
    "record_failed_login",
    "reset_failed_logins",
    "create_reset_request",
    "consume_declined_notice",
    "list_open_notifications",
    "count_open_notifications",
    "approve_request",
    "decline_request",
    "unlock_with_link",
    "find_valid_link",
    "use_link",
)

_clock_offset = [timedelta(0)]  # tests move the clock to expire a reset link


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None) + _clock_offset[0]


class FakeAuthDB:
    def __init__(self):
        self.departments = [
            {"department_id": 1, "name": "Synthetic Cardiology"},
            {"department_id": 2, "name": "Synthetic Radiology"},
        ]
        self.users: dict[int, dict] = {}
        self.sessions: dict[
            str, tuple[int, datetime]
        ] = {}  # token_hash -> (user, expiry)
        self._next = 1
        self.groups: dict[int, dict] = {}  # group_id -> {name, description, ...}
        self.group_members: dict[int, set[int]] = {}
        self.group_permissions: dict[int, set[str]] = {}
        self.user_permissions: dict[int, set[str]] = {}
        self.audit: list[dict] = []
        self._next_group = 1
        for name, (permissions, everywhere) in CORE_GROUPS.items():
            gid = self._next_group
            self._next_group += 1
            self.groups[gid] = {
                "name": name, "description": "", "is_active": True, "is_core": True,
                "all_departments": everywhere, "created_at": _now(), "deactivated_at": None,
            }
            self.group_permissions[gid] = set(permissions)
            self.group_members[gid] = set()
        _clock_offset[0] = timedelta(0)
        self.requests: dict[int, dict] = {}  # forgot-password requests
        self.notifications: dict[int, dict] = {}
        self.links: dict[str, dict] = {}  # token_hash -> link

    # -- helpers used by tests --
    def add_user(
        self,
        email,
        display_name="Synthetic User",
        password_hash=None,
        role="Supervisor",
        department="Synthetic Cardiology",
        active=True,
        departments=None,
    ):
        dept = next((d for d in self.departments if d["name"] == department), None)
        uid = self._next
        self._next += 1
        self.users[uid] = {
            "user_id": uid,
            "email": email,
            "display_name": display_name,
            "role": role,
            "is_active": active,
            "department_id": dept["department_id"] if dept else None,
            "department_name": dept["name"] if dept else None,
            "department_names": sorted(
                departments or ([dept["name"]] if dept else [])
            ),
            "password_hash": password_hash,
            "created_at": _now(),
            "failed_login_count": 0,
            "locked_at": None,
        }
        self.users[uid]["department_ids"] = self._ids(self.users[uid]["department_names"])
        self._join_core(uid, role)
        return uid

    def _join_core(self, uid, role):
        for gid, g in self.groups.items():
            if g["is_core"] and g["name"] == role:
                self.group_members[gid].add(uid)

    def _leave_core(self, uid):
        for gid, g in self.groups.items():
            if g["is_core"]:
                self.group_members[gid].discard(uid)

    def _ids(self, names):
        return sorted(d["department_id"] for d in self.departments if d["name"] in names)

    def start_session(self, user_id, token="test-session-token"):
        from app.security import hash_token

        self.sessions[hash_token(token)] = (
            user_id,
            _now().replace(year=_now().year + 1),
        )
        return token

    # -- the db.auth_queries API --
    def list_departments(self):
        return list(self.departments)

    def get_user_by_email(self, email):
        for u in self.users.values():
            if u["email"] == email:
                return dict(u)
        return None

    def create_user(
        self, email, role, department_ids, password_hash,
        first_name=None, middle_name=None, last_name=None, acted_by=None,
        extra_group_ids=None,
    ):
        if self.get_user_by_email(email):
            return False
        if not any(g["is_core"] and g["name"] == role for g in self.groups.values()):
            return False
        names = [
            d["name"] for d in self.departments if d["department_id"] in department_ids
        ]
        self.add_user(
            email,
            email,
            password_hash,
            role,
            names[0] if names else None,
            departments=names,
        )
        uid = self.get_user_by_email(email)["user_id"]
        for gid in extra_group_ids or ():
            if gid in self.groups and not self.groups[gid]["is_core"]:
                self.group_members[gid].add(uid)
        if acted_by:
            self._log(acted_by, "user.create", "user", email)
        return True

    def _log(self, acted_by, action, target_type, label, detail=None):
        self.audit.append(
            {
                "audit_id": len(self.audit) + 1,
                "acted_at": _now(),
                "acted_by": acted_by,
                "action": action,
                "target_type": target_type,
                "target_id": None,
                "target_label": label,
                "detail": detail,
            }
        )

    def create_admin(self, email, display_name, password_hash):
        if self.get_user_by_email(email):
            return None
        return self.add_user(email, display_name, password_hash, "User Admin", None, True)

    def create_session(self, user_id, token_hash, expires_at):
        self.sessions[token_hash] = (user_id, expires_at)

    def get_user_by_session(self, token_hash):
        entry = self.sessions.get(token_hash)
        if entry is None or entry[1] <= _now():
            return None
        user = self.users[entry[0]]
        if not user["is_active"]:
            return None
        shown = {
            k: v for k, v in user.items() if k not in ("password_hash", "created_at")
        }
        shown["permissions"] = self.granted(user["user_id"])
        shown["all_departments"] = self.sees_all(user["user_id"])
        return shown

    def granted(self, user_id):
        """Permissions of every active group the person is in."""
        found = set()
        for gid, members in self.group_members.items():
            if user_id in members and self.groups[gid]["is_active"]:
                found |= self.group_permissions.get(gid, set())
        return sorted(found)

    def sees_all(self, user_id):
        return any(
            user_id in members and self.groups[gid]["is_active"]
            and self.groups[gid]["all_departments"]
            for gid, members in self.group_members.items()
        )

    def delete_session(self, token_hash):
        self.sessions.pop(token_hash, None)

    # -- the db.access_queries API --
    def _another_admin(self, user_id):
        return any(
            u["role"] == "User Admin" and u["is_active"] and u["user_id"] != user_id
            for u in self.users.values()
        )

    def _detail(self, user):
        shown = {k: v for k, v in user.items() if k != "password_hash"}
        uid = user["user_id"]
        shown["groups"] = [
            {
                "group_id": gid, "name": g["name"], "is_active": g["is_active"],
                "is_core": g["is_core"], "all_departments": g["all_departments"],
            }
            for gid, g in sorted(
                self.groups.items(), key=lambda i: (not i[1]["is_core"], i[1]["name"])
            )
            if uid in self.group_members.get(gid, ())
        ]
        shown["core_group"] = next((g for g in shown["groups"] if g["is_core"]), None)
        shown.setdefault("deactivated_at", None)
        return shown

    def list_users(self):
        return [
            self._detail(u)
            for u in sorted(self.users.values(), key=lambda u: u["email"])
        ]

    def search_users(
        self, search="", status="all", role="", page=1, per_page=access_queries.PER_PAGE
    ):
        needle = search.lower()
        matching = [
            u
            for u in self.list_users()
            if (not needle or needle in u["email"].lower() or needle in (u["display_name"] or "").lower())
            and (not role or u["role"] == role)
        ]
        totals = {
            "all": len(matching),
            "active": sum(1 for u in matching if u["is_active"]),
        }
        totals["inactive"] = totals["all"] - totals["active"]
        shown = [
            u
            for u in matching
            if status == "all"
            or (status == "active") == bool(u["is_active"])
        ]
        page, pages, offset = access_queries.page_bounds(len(shown), page, per_page)
        return {
            "people": shown[offset : offset + per_page],
            "totals": totals,
            "total": len(shown),
            "page": page,
            "pages": pages,
            "per_page": per_page,
        }

    def get_user(self, user_id):
        u = self.users.get(user_id)
        return self._detail(u) if u else None

    def update_user(
        self, user_id, display_name, role, department_ids, acted_by, extra_group_ids=None
    ):
        u = self.users.get(user_id)
        if u is None:
            return False
        if not any(g["is_core"] and g["name"] == role for g in self.groups.values()):
            return False
        if (
            u["role"] == "User Admin"
            and role != "User Admin"
            and u["is_active"]
            and not self._another_admin(user_id)
        ):
            return False
        names = [
            d["name"] for d in self.departments if d["department_id"] in department_ids
        ]
        first = next(
            (d for d in self.departments if d["department_id"] == department_ids[0]),
            None,
        ) if department_ids else None
        before = u["role"]
        u.update(
            display_name=display_name,
            role=role,
            department_id=first["department_id"] if first else None,
            department_name=first["name"] if first else None,
            department_names=sorted(names),
            department_ids=sorted(department_ids),
        )
        parts = []
        if before != role:
            self._leave_core(user_id)
            self._join_core(user_id, role)
            parts.append(f"role {before} -> {role}")
        if extra_group_ids is not None:
            old = {
                gid for gid, g in self.groups.items()
                if not g["is_core"] and user_id in self.group_members[gid]
            }
            for gid in old:
                self.group_members[gid].discard(user_id)
            for gid in extra_group_ids:
                if gid in self.groups and not self.groups[gid]["is_core"]:
                    self.group_members[gid].add(user_id)
            if set(extra_group_ids) != old:
                parts.append("groups")
        self._log(acted_by, "user.update", "user", u["email"], "; ".join(parts) or "details")
        return True

    def set_user_active(self, user_id, active, acted_by):
        u = self.users.get(user_id)
        if u is None or u["is_active"] == active:
            return False
        if (
            not active
            and u["role"] == "User Admin"
            and not self._another_admin(user_id)
        ):
            return False
        u["is_active"] = active
        u["deactivated_at"] = None if active else _now()
        if not active:
            self.sessions = {
                t: e for t, e in self.sessions.items() if e[0] != user_id
            }
        self._log(
            acted_by, "user.activate" if active else "user.deactivate", "user", u["email"]
        )
        return True

    def set_user_password(self, user_id, password_hash, acted_by):
        u = self.users.get(user_id)
        if u is None:
            return False
        u["password_hash"] = password_hash
        self.sessions = {t: e for t, e in self.sessions.items() if e[0] != user_id}
        self._log(acted_by, "user.password_reset", "user", u["email"])
        return True

    @staticmethod
    def _check(permissions):
        unknown = set(permissions) - {"view", "upload", "approve", "edit"}
        if unknown:
            raise ValueError(f"Unknown permissions: {sorted(unknown)}")
        return sorted(set(permissions))

    def _group_view(self, gid):
        g = self.groups[gid]
        members = [
            {
                "user_id": uid,
                "email": self.users[uid]["email"],
                "display_name": self.users[uid]["display_name"],
                "role": self.users[uid]["role"],
                "is_active": self.users[uid]["is_active"],
            }
            for uid in sorted(
                self.group_members.get(gid, ()), key=lambda i: self.users[i]["email"]
            )
        ]
        return {
            "group_id": gid,
            **g,
            "permissions": sorted(self.group_permissions.get(gid, ())),
            "members": members,
            "member_count": len(members),
        }

    def list_groups(self):
        order = sorted(
            self.groups,
            key=lambda i: (not self.groups[i]["is_core"], self.groups[i]["name"].lower()),
        )
        return [self._group_view(i) for i in order]

    def search_groups(self, search=""):
        needle = search.lower()
        return [
            g
            for g in self.list_groups()
            if not needle
            or needle in g["name"].lower()
            or needle in (g["description"] or "").lower()
        ]

    def get_group(self, group_id):
        return self._group_view(group_id) if group_id in self.groups else None

    def _name_taken(self, name, except_id=None):
        return any(
            g["name"].lower() == name.lower()
            for i, g in self.groups.items()
            if i != except_id
        )

    def create_group(self, name, description, acted_by, all_departments=False):
        if self._name_taken(name):
            return None
        gid = self._next_group
        self._next_group += 1
        self.group_members.setdefault(gid, set())
        self.groups[gid] = {
            "name": name,
            "description": description or "",
            "is_core": False,
            "all_departments": bool(all_departments),
            "is_active": True,
            "created_at": _now(),
            "deactivated_at": None,
        }
        self._log(acted_by, "group.create", "group", name)
        return gid

    def update_group(self, group_id, name, description, acted_by, all_departments=None):
        if group_id not in self.groups or self._name_taken(name, group_id):
            return False
        g = self.groups[group_id]
        before = g["all_departments"]
        g.update(name=name, description=description or "")
        if all_departments is not None:
            g["all_departments"] = bool(all_departments)
        self._log(acted_by, "group.update", "group", name)
        if g["all_departments"] != before:
            self._log(acted_by, "group.all_departments", "group", name)
        return True

    def set_group_active(self, group_id, active, acted_by):
        g = self.groups.get(group_id)
        if g is None or g["is_active"] == active or (g["is_core"] and not active):
            return False
        g.update(is_active=active, deactivated_at=None if active else _now())
        self._log(
            acted_by, "group.activate" if active else "group.deactivate", "group", g["name"]
        )
        return True

    def set_group_members(self, group_id, user_ids, acted_by):
        g = self.groups.get(group_id)
        if g is None or g["is_core"]:
            return False
        self.group_members[group_id] = {i for i in user_ids if i in self.users}
        self._log(acted_by, "group.members", "group", g["name"])
        return True

    def set_group_permissions(self, group_id, permissions, acted_by):
        wanted = self._check(permissions)
        g = self.groups.get(group_id)
        if g is None:
            return False
        before = self.group_permissions.get(group_id, set())
        self.group_permissions[group_id] = set(wanted)
        if not any(
            "view" in self.group_permissions.get(i, ()) and self.groups[i]["is_active"]
            for i in self.groups
        ):
            self.group_permissions[group_id] = before
            return False
        self._log(acted_by, "group.permissions", "group", g["name"], ", ".join(wanted) or "none")
        return True

    def search_audit(self, search="", page=1, per_page=access_queries.PER_PAGE):
        needle = search.lower()
        fields = ("acted_by", "action", "target_label", "detail")
        found = [
            e
            for e in reversed(self.audit)
            if not needle or any(needle in (e[f] or "").lower() for f in fields)
        ]
        page, pages, offset = access_queries.page_bounds(len(found), page, per_page)
        return {
            "entries": found[offset : offset + per_page],
            "total": len(found),
            "page": page,
            "pages": pages,
            "per_page": per_page,
        }

    # -- the db.password_reset API --
    def advance(self, **delta):
        """Move the fake clock forward (to expire a one-time link)."""
        _clock_offset[0] += timedelta(**delta)

    def _notify(self, kind, user_id, request_id=None):
        nid = len(self.notifications) + 1
        self.notifications[nid] = {
            "notification_id": nid,
            "kind": kind,
            "user_id": user_id,
            "request_id": request_id,
            "created_at": _now(),
            "handled_by": None,
        }

    def record_failed_login(self, user_id):
        u = self.users[user_id]
        if not u["is_active"]:
            return False
        u["failed_login_count"] += 1
        if u["locked_at"] is None and u["failed_login_count"] >= 3:
            u["locked_at"] = _now()
            self._notify("AccountLocked", user_id)
            return True
        return False

    def reset_failed_logins(self, user_id):
        self.users[user_id]["failed_login_count"] = 0

    def create_reset_request(self, user_id, note):
        if any(
            r["user_id"] == user_id and r["status"] == "Pending"
            for r in self.requests.values()
        ):
            return False
        rid = len(self.requests) + 1
        self.requests[rid] = {
            "user_id": user_id,
            "note": note or None,
            "status": "Pending",
            "decline_shown": False,
        }
        self._notify("PasswordRequest", user_id, rid)
        return True

    def consume_declined_notice(self, user_id):
        for r in self.requests.values():
            if r["user_id"] == user_id and r["status"] == "Declined" and not r["decline_shown"]:
                r["decline_shown"] = True
                return True
        return False

    def list_open_notifications(self):
        return [
            {
                "notification_id": n["notification_id"],
                "kind": n["kind"],
                "created_at": n["created_at"],
                "email": self.users[n["user_id"]]["email"],
                "display_name": self.users[n["user_id"]]["display_name"],
                "note": (self.requests.get(n["request_id"]) or {}).get("note"),
            }
            for n in self.notifications.values()
            if n["handled_by"] is None
        ]

    def count_open_notifications(self):
        return len(self.list_open_notifications())

    def _claim(self, notification_id, kind, admin_id):
        n = self.notifications.get(notification_id)
        if n is None or n["kind"] != kind or n["handled_by"] is not None:
            return None
        n["handled_by"] = admin_id
        return n

    def _link(self, token_hash, user_id, admin_id):
        self.links[token_hash] = {
            "user_id": user_id,
            "created_by": admin_id,
            "expires_at": _now() + timedelta(hours=password_reset.LINK_HOURS),
            "used": False,
        }

    def approve_request(self, notification_id, admin_id, admin_email, token_hash):
        n = self._claim(notification_id, "PasswordRequest", admin_id)
        if n is None:
            return False
        self.requests[n["request_id"]]["status"] = "Approved"
        self._link(token_hash, n["user_id"], admin_id)
        self._log(admin_email, "password.approve", "user", self.users[n["user_id"]]["email"])
        return True

    def decline_request(self, notification_id, admin_id, admin_email):
        n = self._claim(notification_id, "PasswordRequest", admin_id)
        if n is None:
            return False
        self.requests[n["request_id"]]["status"] = "Declined"
        self._log(admin_email, "password.decline", "user", self.users[n["user_id"]]["email"])
        return True

    def unlock_with_link(self, notification_id, admin_id, admin_email, token_hash):
        n = self._claim(notification_id, "AccountLocked", admin_id)
        if n is None:
            return False
        u = self.users[n["user_id"]]
        u["failed_login_count"], u["locked_at"] = 0, None
        self._link(token_hash, n["user_id"], admin_id)
        self._log(admin_email, "user.unlock", "user", u["email"])
        return True

    def find_valid_link(self, token_hash):
        link = self.links.get(token_hash)
        if link is None or link["used"] or link["expires_at"] <= _now():
            return None
        u = self.users[link["user_id"]]
        return {"user_id": u["user_id"], "email": u["email"]} if u["is_active"] else None

    def use_link(self, token_hash, password_hash):
        found = self.find_valid_link(token_hash)
        if found is None:
            return False
        self.links[token_hash]["used"] = True
        u = self.users[found["user_id"]]
        u.update(password_hash=password_hash, failed_login_count=0, locked_at=None)
        self.sessions = {t: e for t, e in self.sessions.items() if e[0] != u["user_id"]}
        self._log(u["email"], "password.reset_by_link", "user", u["email"])
        return True

    def list_audit(self, limit=100):
        return list(reversed(self.audit))[:limit]


def install(monkeypatch) -> FakeAuthDB:
    fake = FakeAuthDB()
    for name in NAMES:
        monkeypatch.setattr(auth_queries, name, getattr(fake, name))
    for name in ACCESS_NAMES:
        monkeypatch.setattr(access_queries, name, getattr(fake, name))
    for name in RESET_NAMES:
        monkeypatch.setattr(password_reset, name, getattr(fake, name))
    return fake
