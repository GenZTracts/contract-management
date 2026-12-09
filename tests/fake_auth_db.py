"""In-memory stand-in for db.auth_queries, so tests need no SQL Server."""

from datetime import datetime, timezone

from db import auth_queries

NAMES = (
    "list_departments",
    "get_user_by_email",
    "create_user",
    "create_active_user",
    "create_session",
    "get_user_by_session",
    "delete_session",
    "list_pending_users",
    "approve_user",
)


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class FakeAuthDB:
    def __init__(self):
        self.departments = [
            {"department_id": 1, "name": "Synthetic Cardiology"},
            {"department_id": 2, "name": "Synthetic Radiology"},
            {"department_id": 3, "name": "Synthetic Pharmacy"},
        ]
        self.users: dict[int, dict] = {}
        self.vp_departments: dict[int, set[int]] = {}  # user_id -> department ids
        self.sessions: dict[
            str, tuple[int, datetime]
        ] = {}  # token_hash -> (user, expiry)
        self._next = 1

    # -- helpers used by tests --
    def add_user(
        self,
        email,
        display_name="Synthetic User",
        password_hash=None,
        role="Supervisor",
        department="Synthetic Cardiology",
        active=True,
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
            "password_hash": password_hash,
            "created_at": _now(),
        }
        return uid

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

    def create_user(self, email, display_name, password_hash, department_id):
        if self.get_user_by_email(email):
            return None
        dept = next(d for d in self.departments if d["department_id"] == department_id)
        uid = self.add_user(
            email, display_name, password_hash, "Supervisor", dept["name"], active=False
        )
        return uid

    def create_active_user(
        self,
        email,
        display_name,
        password_hash,
        role,
        department_id,
        vp_department_ids=(),
    ):
        if self.get_user_by_email(email):
            return None
        dept = next(
            (d for d in self.departments if d["department_id"] == department_id), None
        )
        uid = self.add_user(
            email, display_name, password_hash, role, dept["name"] if dept else None
        )
        self.vp_departments[uid] = set(vp_department_ids)
        return uid

    def create_session(self, user_id, token_hash, expires_at):
        self.sessions[token_hash] = (user_id, expires_at)

    def get_user_by_session(self, token_hash):
        entry = self.sessions.get(token_hash)
        if entry is None or entry[1] <= _now():
            return None
        user = self.users[entry[0]]
        if not user["is_active"]:
            return None
        return {
            k: v for k, v in user.items() if k not in ("password_hash", "created_at")
        }

    def delete_session(self, token_hash):
        self.sessions.pop(token_hash, None)

    def list_pending_users(self):
        return [
            {k: v for k, v in u.items() if k != "password_hash"}
            for u in self.users.values()
            if not u["is_active"] and u["password_hash"]
        ]

    def approve_user(self, user_id, role, vp_department_ids=()):
        u = self.users.get(user_id)
        if not u or u["is_active"]:
            return False
        u["is_active"], u["role"] = True, role
        self.vp_departments[user_id] = (
            set(vp_department_ids) if role == "Vice President" else set()
        )
        return True


def install(monkeypatch) -> FakeAuthDB:
    fake = FakeAuthDB()
    for name in NAMES:
        monkeypatch.setattr(auth_queries, name, getattr(fake, name))
    return fake
