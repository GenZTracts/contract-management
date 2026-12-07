"""Shared test helpers: synthetic users, a fake sign-in, and a fake contracts table."""

import re
from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient

from app import auth, main
from db import queries

PASSWORD = "synthetic-test-password"
PASSWORD_HASH = auth.hash_password(PASSWORD)  # hashed once; argon2 is slow on purpose

CARDIOLOGY, RADIOLOGY = 1, 2

USERS = {
    "admin": dict(user_id=1, email="admin@example.test", display_name="Synthetic Admin",
                  role="Admin", department_id=None),
    "legal": dict(user_id=2, email="legal@example.test", display_name="Synthetic Legal",
                  role="Legal", department_id=None),
    "finance": dict(user_id=3, email="finance@example.test", display_name="Synthetic Finance",
                    role="Finance", department_id=None),
    "head": dict(user_id=4, email="head@example.test", display_name="Synthetic Head",
                 role="Department Head", department_id=CARDIOLOGY),
    "employee": dict(user_id=5, email="employee@example.test", display_name="Synthetic Employee",
                     role="Employee", department_id=CARDIOLOGY),
    "employee_rad": dict(user_id=6, email="rad@example.test", display_name="Synthetic Rad Employee",
                         role="Employee", department_id=RADIOLOGY),
    "nodept": dict(user_id=7, email="nodept@example.test", display_name="Synthetic Nodept",
                   role="Employee", department_id=None),
    "inactive": dict(user_id=8, email="inactive@example.test", display_name="Synthetic Inactive",
                     role="Admin", department_id=None),
}
for _key, _u in USERS.items():
    _u["is_active"] = _key != "inactive"


def install_fake_users(monkeypatch) -> None:
    """Fake the two user queries; every user's password is PASSWORD."""
    by_email = {u["email"]: u for u in USERS.values()}
    by_id = {u["user_id"]: u for u in USERS.values()}

    def for_login(email):
        u = by_email.get(email)
        return {**u, "password_hash": PASSWORD_HASH} if u else None

    def by_id_fn(user_id):
        u = by_id.get(user_id)
        return dict(u) if u and u["is_active"] else None

    monkeypatch.setattr(queries, "get_user_for_login", for_login)
    monkeypatch.setattr(queries, "get_user_by_id", by_id_fn)


def csrf_from(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "no csrf_token field in the page"
    return match.group(1)


def login(client: TestClient, key: str = "admin", password: str = PASSWORD):
    page = client.get("/login")
    return client.post(
        "/login",
        data={
            "email": USERS[key]["email"],
            "password": password,
            "csrf_token": csrf_from(page.text),
        },
        follow_redirects=False,
    )


def logged_in_client(monkeypatch, key: str = "admin") -> TestClient:
    install_fake_users(monkeypatch)
    client = TestClient(main.app)
    response = login(client, key)
    assert response.status_code == 303
    return client


# --- A fake contracts table ---------------------------------------------------
# The real query functions run against this fake connection. It does not run SQL:
# it recognizes the three shapes visibility_condition() produces and filters on
# them. A query with no visibility condition makes it fail, so a forgotten
# condition cannot pass silently.

CONTRACTS = [
    dict(contract_id=10, department_id=CARDIOLOGY, department="Synthetic Cardiology",
         counterparty="Cardio Test Co.", pdf_path="cardio.pdf"),
    dict(contract_id=11, department_id=CARDIOLOGY, department="Synthetic Cardiology",
         counterparty="Cardio Two Co.", pdf_path="cardio2.pdf"),
    dict(contract_id=20, department_id=RADIOLOGY, department="Synthetic Radiology",
         counterparty="Radio Test Co.", pdf_path="radio.pdf"),
]
DEPARTMENTS = [
    dict(department_id=CARDIOLOGY, name="Synthetic Cardiology"),
    dict(department_id=RADIOLOGY, name="Synthetic Radiology"),
    dict(department_id=3, name="Synthetic Pharmacy"),
]


class Row:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def _allowed(sql: str, params: tuple):
    """The department ids the executed SQL allows, or None for all.

    Mirrors the SQL: the visibility condition and an optional chosen department are
    ANDed, so a scoped user who asks for another department gets nothing. Each
    "department_id = ?" is matched to the parameter at its own position, because other
    parameters (ids, search words, paging) may come before or after it.
    """
    if "1 = 0" in sql:
        return set()
    allowed = None
    position = -1
    for match in re.finditer(r"\?", sql):
        position += 1
        if sql[: match.start()].rstrip().endswith("department_id ="):
            allowed = {params[position]} if allowed is None else allowed & {params[position]}
    if allowed is not None:
        return allowed
    if "1 = 1" in sql:
        return None
    raise AssertionError(f"query has no visibility condition: {sql}")


class FakeCursor:
    def execute(self, sql, *params):
        allowed = _allowed(sql, params)
        visible = [c for c in CONTRACTS if allowed is None or c["department_id"] in allowed]
        if "FROM departments AS d" in sql:
            depts = [d for d in DEPARTMENTS if allowed is None or d["department_id"] in allowed]
            self._rows = [
                Row(department_id=d["department_id"], name=d["name"], expired=0, coming_due=0,
                    in_force_value=Decimal(0),
                    total=sum(c["department_id"] == d["department_id"] for c in CONTRACTS),
                    active=sum(c["department_id"] == d["department_id"] for c in CONTRACTS))
                for d in depts
            ]
        elif "c.start_date, c.end_date" in sql and "TOP (" in sql:  # the CSV export
            self._rows = [_detail_row(c) for c in visible]
        elif "FROM contract_changes" in sql:
            self._rows = []
        elif "c.title" in sql:
            self._rows = [_detail_row(c) for c in visible if c["contract_id"] == params[0]]
        elif "SELECT DISTINCT c.contract_type" in sql:
            self._rows = [Row(contract_type="supplies")] if visible else []
        elif "SELECT COUNT(*) AS n" in sql:
            self._rows = [Row(n=len(visible))]
        elif "AS ending_30" in sql:  # the dashboard totals
            self._rows = [Row(
                total=len(visible), active=len(visible), expired=0, coming_due=0,
                ending_30=0, ending_60=0, ending_90=0, in_force_value=Decimal(0),
                yearly_cost=Decimal(0), ending_value=Decimal(0), notice_missed=0, notice_upcoming=0,
            )]
        elif "AS days_left" in sql or "GROUP BY c.contract_type" in sql or "GROUP BY c.counterparty" in sql:
            self._rows = []  # the dashboard lists and breakdowns
        elif "SELECT c.pdf_path" in sql:
            self._rows = [Row(pdf_path=c["pdf_path"]) for c in visible if c["contract_id"] == params[0]]
        elif "ORDER BY c.end_date" in sql:
            self._rows = [
                Row(contract_id=c["contract_id"], counterparty=c["counterparty"],
                    contract_type="supplies", department=c["department"],
                    end_date=date(2027, 1, 1), value=Decimal("1"), state="Active", cancel_by=None)
                for c in visible
            ]
        else:
            raise AssertionError(f"unexpected query: {sql}")
        return self

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


def _detail_row(c):
    return Row(contract_id=c["contract_id"], title=f"Title {c['contract_id']}",
               department_id=c["department_id"], department=c["department"], state="Active",
               counterparty=c["counterparty"], contract_type="supplies", services="Synthetic services",
               start_date=date(2026, 1, 1), end_date=date(2027, 1, 1), auto_renew=0,
               notice_period_days=30, value=Decimal("1"), pdf_path=c["pdf_path"],
               version=1, days_left=30, cancel_by=None, cancel_days_left=None, yearly_cost=Decimal("1"),
               upload_id=None, uploaded_by_name=None, uploaded_at=None, reviewed_by_name=None,
               reviewed_at=None)


class FakeConnection:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return FakeCursor()


def install_fake_contracts(monkeypatch) -> None:
    monkeypatch.setattr(queries, "get_connection", lambda: FakeConnection())
    # conftest fakes the dashboard queries; these tests run the real ones on the fake table.
    for name in ("get_dashboard", "list_departments", "list_department_summaries",
                 "list_contract_types", "count_contracts", "export_contracts", "list_contract_changes"):
        monkeypatch.setattr(main, name, getattr(queries, name))


# --- Dashboard fixtures ---------------------------------------------------------------


def make_dashboard(**overrides) -> dict:
    """A dashboard dict like queries.get_dashboard returns. Overrides replace top-level keys."""
    base = {
        "counts": {"total": 12, "active": 7, "coming_due": 2, "expired": 3},
        "money": {"in_force_value": Decimal("900000.00"), "yearly_cost": Decimal("400000.00"),
                  "ending_value": Decimal("55000.00")},
        "ending": {"d30": 1, "d60": 2, "d90": 2},
        "ending_soon": [
            {"contract_id": 31, "counterparty": "Soon Co.", "department": "Synthetic Cardiology",
             "end_date": date(2027, 1, 5), "value": Decimal("20000.00"), "days_left": 12},
            {"contract_id": 32, "counterparty": "Later Co.", "department": "Synthetic Radiology",
             "end_date": date(2027, 2, 20), "value": Decimal("35000.00"), "days_left": 58},
        ],
        "notice": {"missed": 1, "upcoming": 1, "rows": [
            {"contract_id": 33, "counterparty": "Missed Co.", "department": "Synthetic Cardiology",
             "end_date": date(2027, 1, 20), "cancel_by": date(2026, 11, 20), "days_left": -16},
            {"contract_id": 34, "counterparty": "Upcoming Co.", "department": "Synthetic Radiology",
             "end_date": date(2027, 3, 1), "cancel_by": date(2026, 12, 20), "days_left": 14},
        ]},
        "by_type": [{"contract_type": "supplies", "count": 3, "value": Decimal("600000.00")},
                    {"contract_type": "maintenance", "count": 2, "value": Decimal("300000.00")}],
        "top_counterparties": [{"counterparty": "Big Supplier Inc.", "count": 2, "value": Decimal("500000.00")}],
    }
    return {**base, **overrides}


def empty_dashboard() -> dict:
    return make_dashboard(
        counts={"total": 0, "active": 0, "coming_due": 0, "expired": 0},
        money={"in_force_value": Decimal("0.00"), "yearly_cost": Decimal("0.00"), "ending_value": Decimal("0.00")},
        ending={"d30": 0, "d60": 0, "d90": 0}, ending_soon=[],
        notice={"missed": 0, "upcoming": 0, "rows": []}, by_type=[], top_counterparties=[],
    )
