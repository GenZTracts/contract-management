"""In-memory stand-in for db.auth_queries, so tests need no SQL Server."""

from datetime import datetime, timezone

from db import auth_queries

NAMES = (
    "list_departments",
    "get_user_by_email",
    "create_access_request",
    "get_pending_password_hash",
    "create_admin",
    "create_session",
    "get_user_by_session",
    "delete_session",
    "list_pending_requests",
    "list_decided_requests",
    "approve_request",
    "deny_request",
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

    # -- helpers used by tests --
    def add_user(
        self,
        email,
        display_name="Synthetic User",
        password_hash=None,
        role="Employee",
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
            "department_name": dept["name"],
            "reason": reason,
            "password_hash": password_hash,
            "status": "Pending",
            "submitted_at": _now(),
            "decided_by": None,
            "decided_at": None,
            "decision_note": None,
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

    def get_pending_password_hash(self, email):
        found = self._pending(email)
        return found["password_hash"] if found else None

    def create_admin(self, email, display_name, password_hash):
        if self.get_user_by_email(email):
            return None
        return self.add_user(email, display_name, password_hash, "Admin", None, True)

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

    def list_pending_requests(self):
        return [dict(r) for r in self.requests.values() if r["status"] == "Pending"]

    def list_decided_requests(self):
        return [dict(r) for r in self.requests.values() if r["status"] != "Pending"]

    def _decide(self, request_id, status, decided_by, note):
        self.requests[request_id].update(
            status=status,
            decided_by=decided_by,
            decided_at=_now(),
            decision_note=note or None,
            password_hash=None,
        )

    def approve_request(self, request_id, role, decided_by, note):
        r = self.requests.get(request_id)
        if not r or r["status"] != "Pending" or self.get_user_by_email(r["email"]):
            return False
        self.add_user(
            r["email"],
            r["display_name"],
            r["password_hash"],
            role,
            r["department_name"],
        )
        self._decide(request_id, "Approved", decided_by, note)
        return True

    def deny_request(self, request_id, decided_by, note):
        r = self.requests.get(request_id)
        if not r or r["status"] != "Pending":
            return False
        self._decide(request_id, "Denied", decided_by, note)
        return True


def install(monkeypatch) -> FakeAuthDB:
    fake = FakeAuthDB()
    for name in NAMES:
        monkeypatch.setattr(auth_queries, name, getattr(fake, name))
    return fake
