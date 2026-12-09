"""An in-memory SQLite database standing in for SQL Server in tests.

The dashboard's queries use plain SQL with `?` placeholders, so the REAL queries in
db/queries.py run against this. That is what lets the visibility tests prove the
rules, instead of checking a mock. Synthetic data only.
"""

import sqlite3
from types import SimpleNamespace

SCHEMA = """
CREATE TABLE departments (
    department_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);
CREATE TABLE users (
    user_id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT, display_name TEXT NOT NULL, role TEXT NOT NULL,
    department_id INTEGER
);
CREATE TABLE user_departments (
    user_id INTEGER NOT NULL, department_id INTEGER NOT NULL,
    PRIMARY KEY (user_id, department_id)
);
CREATE TABLE contracts (
    contract_id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT, department_id INTEGER NOT NULL, created_by INTEGER NOT NULL,
    status TEXT, counterparty TEXT NOT NULL, contract_type TEXT NOT NULL,
    services TEXT, start_date TEXT NOT NULL, end_date TEXT NOT NULL,
    auto_renew INTEGER, notice_period_days INTEGER,
    value TEXT NOT NULL, pdf_path TEXT
);
"""

DEPARTMENTS = {
    1: "Synthetic Cardiology",
    2: "Synthetic Radiology",
    3: "Synthetic Pharmacy",
}


class _Cursor:
    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, sql, *params):  # pyodbc style: parameters passed one by one
        self._cursor.execute(sql, params)
        return self

    def _named(self, row):
        names = [d[0] for d in self._cursor.description]
        return SimpleNamespace(**dict(zip(names, row)))

    def fetchall(self):
        return [self._named(r) for r in self._cursor.fetchall()]

    def fetchone(self):
        row = self._cursor.fetchone()
        return None if row is None else self._named(row)


class FakeContractsDB:
    def __init__(self):
        self._conn = sqlite3.connect(":memory:", check_same_thread=False)
        self._conn.executescript(SCHEMA)
        for department_id, name in DEPARTMENTS.items():
            self._conn.execute(
                "INSERT INTO departments (department_id, name) VALUES (?, ?)",
                (department_id, name),
            )

    # -- what db.queries.get_connection() hands back --
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return _Cursor(self._conn.cursor())

    # -- helpers used by tests --
    def department_id(self, name: str) -> int:
        row = self._conn.execute(
            "SELECT department_id FROM departments WHERE name = ?", (name,)
        ).fetchone()
        return row[0]

    def add_user(self, display_name, role, department_id=None, user_id=None) -> int:
        cur = self._conn.execute(
            "INSERT INTO users (user_id, email, display_name, role, department_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                user_id,
                f"{display_name}@example.test",
                display_name,
                role,
                department_id,
            ),
        )
        return cur.lastrowid

    def add_vp_department(self, user_id: int, department_name: str) -> None:
        self._conn.execute(
            "INSERT INTO user_departments (user_id, department_id) VALUES (?, ?)",
            (user_id, self.department_id(department_name)),
        )

    def add_contract(
        self,
        vendor,
        department,
        created_by,
        *,
        contract_type="supplies",
        value="1000.00",
        start="2025-01-01",
        end="2027-01-01",
    ) -> int:
        cur = self._conn.execute(
            "INSERT INTO contracts (department_id, created_by, counterparty, "
            "contract_type, start_date, end_date, value) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                self.department_id(department),
                created_by,
                vendor,
                contract_type,
                start,
                end,
                value,
            ),
        )
        return cur.lastrowid
