"""Checks on migrations 043 to 045 (core groups), without needing SQL Server."""

import re
from pathlib import Path

import pytest

from db import migrate

MIGRATIONS = Path(migrate.MIGRATIONS_DIR)
NAMES = ("043_core_groups_schema.sql", "044_seed_core_groups.sql", "045_direct_grants_to_groups.sql")


def text(name):
    return (MIGRATIONS / name).read_text(encoding="utf-8")


def code(name):
    return re.sub(r"--[^\n]*", "", text(name))


@pytest.mark.parametrize("name", NAMES)
def test_the_runner_picks_each_script_up_and_it_splits_into_batches(name):
    assert MIGRATIONS / name in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"))
    batches = migrate._batches(text(name))
    assert batches and all(not re.match(r"(?i)^\s*GO\s*$", b) for b in batches)


def test_the_schema_script_checks_before_every_change_so_it_can_be_repeated():
    sql = code(NAMES[0])
    for change in ("ADD is_core", "ADD all_departments", "ADD CONSTRAINT uq_user_groups_id_core",
                   "ADD CONSTRAINT fk_group_members_core", "CREATE UNIQUE INDEX ux_group_members_one_core"):
        assert change in sql
    assert sql.count("IF ") >= 6
    assert sql.count("IF NOT EXISTS") + sql.count("IF COL_LENGTH") + sql.count("IF EXISTS") >= 6


def test_the_schema_script_drops_nothing_but_the_old_role_list():
    drops = re.findall(r"(?i)\bDROP\s+\w+\s+\w+", code(NAMES[0]))
    assert [d.upper() for d in drops] == ["DROP CONSTRAINT CK_USERS_ROLE"]


def test_one_core_group_per_person_is_enforced_by_the_database():
    sql = code(NAMES[0])
    assert re.search(r"UNIQUE INDEX ux_group_members_one_core ON group_members \(user_id\) WHERE is_core = 1", sql)
    assert "FOREIGN KEY (group_id, is_core) REFERENCES user_groups (group_id, is_core)" in sql


@pytest.mark.parametrize("name", NAMES[1:])
def test_the_data_scripts_only_add_rows_they_have_checked_for(name):
    sql = code(name)
    assert "DELETE" not in sql.upper() and "DROP" not in sql.upper() and "TRUNCATE" not in sql.upper()
    for insert in re.findall(r"(?is)INSERT INTO (?:user_groups|group_permissions|group_members).*?;", sql):
        assert "NOT EXISTS" in insert, insert[:80]


def test_the_seed_gives_everyone_the_core_group_of_their_role_and_renames_clashing_custom_groups():
    sql = code(NAMES[1])
    assert "JOIN user_groups g ON g.name = u.role AND g.is_core = 1" in sql
    assert "(custom)" in sql and "WHERE g.is_core = 0" in sql


def test_the_grants_script_copies_only_what_the_role_does_not_already_give():
    sql = code(NAMES[2])
    assert "Extra: " in sql and "cm.is_core = 1 AND cp.permission = up.permission" in sql
    assert "user_permissions" in sql
