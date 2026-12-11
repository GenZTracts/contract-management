"""Checks on db/migrations/022_add_department_details.sql, without needing SQL Server."""

import re
from pathlib import Path

SQL = (
    Path(__file__).parent.parent
    / "db"
    / "migrations"
    / "022_add_department_details.sql"
).read_text(encoding="utf-8")
ROW = re.compile(
    r"\(N'(\d{2}\.\d{5})', (\d+), N'([A-Z]{3})', N'(\d{5})', N'((?:[^']|'')+)'\)"
)
ROWS = ROW.findall(SQL)
DIVISIONS = {
    "GMC": 10,
    "GRN": 11,
    "GSS": 19,
    "GHC": 20,
    "GAD": 30,
    "GIL": 31,
    "MNH": 32,
}


def test_all_departments_are_listed():
    assert len(ROWS) == 275


def test_each_row_is_consistent():
    for dpt, division, code, number, name in ROWS:
        assert dpt == f"{division}.{number}"
        assert DIVISIONS[code] == int(division)
        assert name.startswith(code + " ")


def test_codes_and_names_are_unique():
    assert len({r[0] for r in ROWS}) == len(ROWS)
    assert len({r[4] for r in ROWS}) == len(ROWS)


def test_every_division_is_present():
    assert {r[2] for r in ROWS} == set(DIVISIONS)


def test_apostrophes_are_escaped():
    assert "GHC 340B HANNAFORD''S" in SQL


def test_rerunning_adds_nothing_twice():
    assert (
        "WHERE NOT EXISTS (SELECT 1 FROM departments d WHERE d.dpt_code = v.dpt_code)"
        in SQL
    )


def test_synthetic_departments_are_left_alone():
    assert "DELETE" not in SQL.upper()
    assert "Synthetic" not in SQL
