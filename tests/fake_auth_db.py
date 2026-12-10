"""In-memory stand-in for db.auth_queries, so tests need no SQL Server."""

from datetime import datetime, timezone

from db import access_queries, auth_queries

NAMES = (
    "list_departments",
    "get_user_by_email",
    "create_access_request",
    "get_latest_request",
    "mark_notified",
    "create_user",
    "list_users",
    "get_request",
    "approve_request",
    "deny_request",
    "create_admin",
    "create_session",
    "get_user_by_session",
    "delete_session",
    "list_pending_requests",
    "list_decided_requests",
)


ACCESS_NAMES = (
    "list_users",
    "get_user",
    "update_user",
    "set_user_active",
    "set_user_password",
    "set_user_permissions",
    "list_groups",
    "get_group",
    "create_group",
    "update_group",
    "set_group_active",
    "set_group_members",
    "set_group_permissions",
    "list_audit",
)


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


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
        self.requests: dict[int, dict] = {}
        self._next = 1
        self.groups: dict[int, dict] = {}  # group_id -> {name, description, ...}
        self.group_members: dict[int, set[int]] = {}
        self.group_permissions: dict[int, set[str]] = {}
        self.user_permissions: dict[int, set[str]] = {}
        self.audit: list[dict] = []
        self._next_group = 1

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
        }
        self.users[uid]["department_ids"] = self._ids(self.users[uid]["department_names"])
        return uid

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

    def create_access_request(
        self, email, display_name, department_id, reason, password_hash
    ):
        if self.get_user_by_email(email) or self._pending(email):
            return
        dept = next(d for d in self.departments if d["department_id"] == department_id)
        rid = len(self.requests) + 1
        self.requests[rid] = {
            "request_id": rid,
            "email": email,
            "display_name": display_name,
            "department_id": department_id,
            "department_name": dept["name"],
            "reason": reason,
            "password_hash": password_hash,
            "status": "Pending",
            "submitted_at": _now(),
            "decided_by": None,
            "decided_at": None,
            "decision_note": None,
            "notified": False,
        }

    def _pending(self, email):
        return next(
            (
                r
                for r in self.requests.values()
                if r["email"] == email and r["status"] == "Pending"
            ),
            None,
        )

    def get_latest_request(self, email):
        mine = [r for r in self.requests.values() if r["email"] == email]
        return dict(mine[-1]) if mine else None

    def mark_notified(self, email):
        for r in self.requests.values():
            if r["email"] == email and r["status"] == "Approved" and not r["notified"]:
                r["notified"] = True
                return True
        return False

    def create_user(self, email, role, department_ids, password_hash, acted_by=None):
        if self.get_user_by_email(email) or self._pending(email):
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
        shown["granted_permissions"] = self.granted(user["user_id"])
        return shown

    def granted(self, user_id):
        """Permissions given directly plus those of active groups."""
        found = set(self.user_permissions.get(user_id, ()))
        for gid, members in self.group_members.items():
            if user_id in members and self.groups[gid]["is_active"]:
                found |= self.group_permissions.get(gid, set())
        return sorted(found)

    def delete_session(self, token_hash):
        self.sessions.pop(token_hash, None)

    def list_pending_requests(self):
        return [dict(r) for r in self.requests.values() if r["status"] == "Pending"]

    def list_decided_requests(self):
        return [dict(r) for r in self.requests.values() if r["status"] != "Pending"]

    def get_request(self, request_id):
        r = self.requests.get(request_id)
        return dict(r) if r else None

    def _decide(self, request_id, status, decided_by, note):
        self.requests[request_id].update(
            status=status,
            decided_by=decided_by,
            decided_at=_now(),
            decision_note=note or None,
        )

    def approve_request(
        self, request_id, role, keep_department, extra_ids, decided_by, note
    ):
        r = self.requests.get(request_id)
        if not r or r["status"] != "Pending" or self.get_user_by_email(r["email"]):
            return False
        own = r["department_name"] if keep_department else None
        extra = [
            d["name"] for d in self.departments if d["department_id"] in extra_ids
        ]
        self.add_user(
            r["email"],
            r["display_name"],
            r["password_hash"],
            role,
            own,
            departments=([own] if own else []) + extra,
        )
        self._decide(request_id, "Approved", decided_by, note)
        r["password_hash"] = None
        self._log(decided_by, "request.approve", "request", r["email"], f"role {role}")
        return True

    def deny_request(self, request_id, decided_by, note):
        r = self.requests.get(request_id)
        if not r or r["status"] != "Pending":
            return False
        self._decide(request_id, "Denied", decided_by, note)
        self._log(decided_by, "request.decline", "request", r["email"])
        return True

    # -- the db.access_queries API --
    def _another_admin(self, user_id):
        return any(
            u["role"] == "User Admin" and u["is_active"] and u["user_id"] != user_id
            for u in self.users.values()
        )

    def _detail(self, user):
        shown = {k: v for k, v in user.items() if k != "password_hash"}
        uid = user["user_id"]
        shown["direct_permissions"] = sorted(self.user_permissions.get(uid, ()))
        shown["groups"] = [
            {"group_id": gid, "name": g["name"], "is_active": g["is_active"]}
            for gid, g in sorted(self.groups.items(), key=lambda i: i[1]["name"])
            if uid in self.group_members.get(gid, ())
        ]
        shown.setdefault("deactivated_at", None)
        return shown

    def list_users(self):
        return [
            self._detail(u)
            for u in sorted(self.users.values(), key=lambda u: u["email"])
        ]

    def get_user(self, user_id):
        u = self.users.get(user_id)
        return self._detail(u) if u else None

    def update_user(self, user_id, display_name, role, department_ids, acted_by):
        u = self.users.get(user_id)
        if u is None:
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
        detail = f"role {before} -> {role}" if before != role else "details"
        self._log(acted_by, "user.update", "user", u["email"], detail)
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

    def set_user_permissions(self, user_id, permissions, acted_by):
        wanted = self._check(permissions)
        u = self.users.get(user_id)
        if u is None:
            return False
        self.user_permissions[user_id] = set(wanted)
        self._log(acted_by, "user.permissions", "user", u["email"], ", ".join(wanted) or "none")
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
        order = sorted(self.groups, key=lambda i: self.groups[i]["name"].lower())
        return [self._group_view(i) for i in order]

    def get_group(self, group_id):
        return self._group_view(group_id) if group_id in self.groups else None

    def _name_taken(self, name, except_id=None):
        return any(
            g["name"].lower() == name.lower()
            for i, g in self.groups.items()
            if i != except_id
        )

    def create_group(self, name, description, acted_by):
        if self._name_taken(name):
            return None
        gid = self._next_group
        self._next_group += 1
        self.groups[gid] = {
            "name": name,
            "description": description or "",
            "is_active": True,
            "created_at": _now(),
            "deactivated_at": None,
        }
        self._log(acted_by, "group.create", "group", name)
        return gid

    def update_group(self, group_id, name, description, acted_by):
        if group_id not in self.groups or self._name_taken(name, group_id):
            return False
        self.groups[group_id].update(name=name, description=description or "")
        self._log(acted_by, "group.update", "group", name)
        return True

    def set_group_active(self, group_id, active, acted_by):
        g = self.groups.get(group_id)
        if g is None or g["is_active"] == active:
            return False
        g.update(is_active=active, deactivated_at=None if active else _now())
        self._log(
            acted_by, "group.activate" if active else "group.deactivate", "group", g["name"]
        )
        return True

    def set_group_members(self, group_id, user_ids, acted_by):
        g = self.groups.get(group_id)
        if g is None:
            return False
        self.group_members[group_id] = {i for i in user_ids if i in self.users}
        self._log(acted_by, "group.members", "group", g["name"])
        return True

    def set_group_permissions(self, group_id, permissions, acted_by):
        wanted = self._check(permissions)
        g = self.groups.get(group_id)
        if g is None:
            return False
        self.group_permissions[group_id] = set(wanted)
        self._log(acted_by, "group.permissions", "group", g["name"], ", ".join(wanted) or "none")
        return True

    def list_audit(self, limit=100):
        return list(reversed(self.audit))[:limit]


def install(monkeypatch) -> FakeAuthDB:
    fake = FakeAuthDB()
    for name in NAMES:
        monkeypatch.setattr(auth_queries, name, getattr(fake, name))
    for name in ACCESS_NAMES:
        monkeypatch.setattr(access_queries, name, getattr(fake, name))
    return fake
