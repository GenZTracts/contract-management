"""Who may see which contracts. The rules that matter most (CLAUDE.md rule 9).

These run the REAL SQL in db/queries.py against an in-memory database, so they
prove what each role actually gets back, not just what a mock returns.

    Supervisor      only the contracts they loaded
    Manager         every contract in their own department
    Vice President  every contract in the departments listed under them
    Superadmin      every contract
"""

import pytest

from db import queries
from db.queries import (
    contract_scope,
    list_user_departments,
    list_visible_contracts,
)

CARDIOLOGY = "Synthetic Cardiology"
RADIOLOGY = "Synthetic Radiology"
PHARMACY = "Synthetic Pharmacy"


@pytest.fixture
def world(contracts_db):
    """Nine people and five contracts across three departments."""
    db = contracts_db
    d = db.department_id
    people = {
        "root": {"user_id": 1, "role": "Superadmin", "department_id": None},
        "mgr_card": {"user_id": 2, "role": "Manager", "department_id": d(CARDIOLOGY)},
        "mgr_rad": {"user_id": 3, "role": "Manager", "department_id": d(RADIOLOGY)},
        "sup_a": {"user_id": 4, "role": "Supervisor", "department_id": d(CARDIOLOGY)},
        "sup_b": {"user_id": 5, "role": "Supervisor", "department_id": d(CARDIOLOGY)},
        "sup_c": {"user_id": 6, "role": "Supervisor", "department_id": d(RADIOLOGY)},
        "vp_two": {"user_id": 7, "role": "Vice President", "department_id": None},
        "vp_pharm": {"user_id": 8, "role": "Vice President", "department_id": None},
        "vp_none": {"user_id": 9, "role": "Vice President", "department_id": None},
    }
    for name, p in people.items():
        db.add_user(name, p["role"], p["department_id"], user_id=p["user_id"])
    db.add_vp_department(7, CARDIOLOGY)
    db.add_vp_department(7, RADIOLOGY)
    db.add_vp_department(8, PHARMACY)

    db.add_contract("V1", CARDIOLOGY, 4)  # loaded by sup_a
    db.add_contract("V2", CARDIOLOGY, 5)  # loaded by sup_b
    db.add_contract("V3", RADIOLOGY, 6)  # loaded by sup_c
    db.add_contract("V4", PHARMACY, 1)  # loaded by the Superadmin
    db.add_contract("V5", RADIOLOGY, 4)  # loaded by sup_a, but in Radiology
    return people


def seen_by(person) -> set[str]:
    return {c["vendor"] for c in list_visible_contracts(person)}


# --- the four rules -------------------------------------------------------------


def test_superadmin_sees_every_contract(world):
    assert seen_by(world["root"]) == {"V1", "V2", "V3", "V4", "V5"}


def test_manager_sees_their_whole_department_whoever_loaded_it(world):
    assert seen_by(world["mgr_card"]) == {"V1", "V2"}
    assert seen_by(world["mgr_rad"]) == {"V3", "V5"}


def test_manager_never_sees_another_department(world):
    assert seen_by(world["mgr_card"]).isdisjoint({"V3", "V4", "V5"})
    assert "V4" not in seen_by(world["mgr_rad"])  # Pharmacy


def test_supervisor_sees_only_what_they_loaded(world):
    assert seen_by(world["sup_a"]) == {"V1", "V5"}
    assert seen_by(world["sup_b"]) == {"V2"}
    assert seen_by(world["sup_c"]) == {"V3"}


def test_supervisor_does_not_see_a_colleague_in_the_same_department(world):
    # sup_a and sup_b are both in Cardiology.
    assert "V2" not in seen_by(world["sup_a"])
    assert "V1" not in seen_by(world["sup_b"])


def test_supervisor_sees_their_own_contract_even_in_another_department(world):
    assert "V5" in seen_by(world["sup_a"])  # Radiology, loaded by sup_a


def test_vice_president_sees_all_listed_departments(world):
    assert seen_by(world["vp_two"]) == {"V1", "V2", "V3", "V5"}
    assert seen_by(world["vp_pharm"]) == {"V4"}


def test_vice_president_does_not_see_unlisted_departments(world):
    assert "V4" not in seen_by(world["vp_two"])  # Pharmacy is not theirs
    assert seen_by(world["vp_pharm"]).isdisjoint({"V1", "V2", "V3", "V5"})


def test_vice_president_with_no_departments_sees_nothing(world):
    assert seen_by(world["vp_none"]) == set()


# --- fail closed ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "role",
    ["Employee", "Admin", "Legal", "Finance", "Department Head", "superadmin", ""],
)
def test_unknown_or_old_roles_see_nothing(world, role):
    person = {"user_id": 1, "role": role, "department_id": 1}
    assert seen_by(person) == set()


def test_role_with_missing_role_key_sees_nothing(world):
    assert seen_by({"user_id": 1, "department_id": 1}) == set()


def test_manager_without_a_department_sees_nothing(world):
    assert seen_by({"user_id": 2, "role": "Manager", "department_id": None}) == set()


@pytest.mark.parametrize("role", ["Supervisor", "Vice President"])
def test_user_without_an_id_sees_nothing(world, role):
    assert seen_by({"role": role, "department_id": 1}) == set()


def test_a_user_who_loaded_nothing_sees_nothing(contracts_db, world):
    contracts_db.add_user("newbie", "Supervisor", 1, user_id=50)
    assert seen_by({"user_id": 50, "role": "Supervisor", "department_id": 1}) == set()


def test_injection_text_in_a_user_record_cannot_widen_access(world):
    tricky = {
        "user_id": "1 OR 1=1",
        "role": "Supervisor",
        "department_id": "1 OR 1=1",
    }
    assert seen_by(tricky) == set()
    tricky_role = {"user_id": 4, "role": "Superadmin' OR '1'='1", "department_id": 1}
    assert seen_by(tricky_role) == set()


def test_visibility_follows_the_database_not_a_cached_copy(contracts_db, world):
    assert "V9" not in seen_by(world["mgr_card"])
    contracts_db.add_contract("V9", CARDIOLOGY, 5)
    assert "V9" in seen_by(world["mgr_card"])


# --- the scope function itself ---------------------------------------------------------


@pytest.mark.parametrize(
    "user, expected",
    [
        ({"role": "Superadmin", "user_id": 1}, ("all", None)),
        ({"role": "Manager", "user_id": 2, "department_id": 7}, ("department", 7)),
        ({"role": "Manager", "user_id": 2, "department_id": None}, ("none", None)),
        ({"role": "Vice President", "user_id": 3}, ("departments", 3)),
        ({"role": "Supervisor", "user_id": 4}, ("own", 4)),
        ({"role": "Supervisor"}, ("none", None)),
        ({"role": "Employee", "user_id": 5}, ("none", None)),
        ({}, ("none", None)),
    ],
)
def test_contract_scope(user, expected):
    assert contract_scope(user) == expected


def test_every_scope_has_fixed_sql_with_placeholders_only():
    assert set(queries._SCOPE_SQL) == {
        "all",
        "department",
        "departments",
        "own",
        "none",
    }
    for sql in queries._SCOPE_SQL.values():
        assert "'" not in sql and '"' not in sql  # no literal values to splice in


def test_each_contract_comes_back_with_who_loaded_it(world):
    rows = {c["vendor"]: c for c in list_visible_contracts(world["root"])}
    assert rows["V1"]["loaded_by"] == "sup_a"
    assert rows["V4"]["loaded_by"] == "root"
    assert rows["V3"]["department"] == RADIOLOGY


def test_contract_fields_are_real_dates_and_decimals(contracts_db, world):
    contracts_db.add_contract(
        "Vx", CARDIOLOGY, 4, value="1234.50", start="2024-03-01", end="2026-02-28"
    )
    row = next(c for c in list_visible_contracts(world["sup_a"]) if c["vendor"] == "Vx")
    from datetime import date
    from decimal import Decimal

    assert row["start_date"] == date(2024, 3, 1) and row["end_date"] == date(
        2026, 2, 28
    )
    assert row["value"] == Decimal("1234.50")


def test_list_user_departments(world):
    assert list_user_departments(7) == [CARDIOLOGY, RADIOLOGY]
    assert list_user_departments(8) == [PHARMACY]
    assert list_user_departments(9) == []
    assert list_user_departments(4) == []  # a Supervisor has no list
