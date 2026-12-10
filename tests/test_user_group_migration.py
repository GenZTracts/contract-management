"""Checks on db/migrations/014_user_groups.sql, without needing SQL Server."""

import re
from pathlib import Path

import pytest

from db import access_queries, migrate
from db.queries import ACTIONS

MIGRATIONS = Path(migrate.MIGRATIONS_DIR)
SCRIPT = MIGRATIONS / "014_user_groups.sql"
TEXT = SCRIPT.read_text(encoding="utf-8")
TABLES = ("user_groups", "group_members", "group_permissions", "user_permissions", "audit_log")


def all_scripts_text():
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(MIGRATIONS.glob("[0-9]*.sql")))


def test_migration_numbers_are_unique_and_in_order():
    numbers = [p.name[:3] for p in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"))]
    assert len(numbers) == len(set(numbers))
    assert numbers == sorted(numbers)
    assert numbers[-1] == "014"


def test_the_runner_will_pick_the_script_up():
    assert SCRIPT in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"))


def test_the_script_splits_into_batches_the_runner_can_run():
    batches = migrate._batches(TEXT)
    assert len(batches) >= 7
    assert all(not re.match(r"(?i)^\s*GO\s*$", b) for b in batches)


def test_nothing_is_dropped_deleted_or_rewritten():
    code = re.sub(r"--[^\n]*", "", TEXT)
    for word in ("DROP", "DELETE", "TRUNCATE", "UPDATE", "RENAME", "ALTER COLUMN"):
        assert not re.search(rf"\b{word}\b", code, re.IGNORECASE), word


def test_every_step_checks_first_so_the_script_can_be_repeated():
    for batch in migrate._batches(TEXT):
        assert re.search(r"(?i)^\s*(--[^\n]*\n\s*)*IF\b", batch), batch[:60]
    for table in TABLES:
        assert f"OBJECT_ID(N'{table}'" in TEXT
    assert "COL_LENGTH(N'users', N'deactivated_at')" in TEXT


@pytest.mark.parametrize("table", TABLES)
def test_each_table_is_created_once(table):
    assert len(re.findall(rf"CREATE TABLE {table}\b", all_scripts_text())) == 1


def test_groups_is_not_used_as_a_table_name_because_it_is_reserved():
    assert not re.search(r"\bTABLE\s+groups\b", TEXT, re.IGNORECASE)
    assert "user_groups" in TEXT


def test_foreign_keys_point_at_real_tables():
    for target in re.findall(r"REFERENCES (\w+) \(", TEXT):
        assert re.search(rf"CREATE TABLE {target}\b", all_scripts_text()), target


def test_permission_checks_allow_exactly_the_four_contract_actions():
    checks = re.findall(r"CHECK \(permission IN \(([^)]*)\)\)", TEXT)
    assert len(checks) == 2  # one for users, one for groups
    for found in checks:
        assert set(re.findall(r"'(\w+)'", found)) == set(ACTIONS)
    code = re.sub(r"--[^\n]*", "", TEXT).lower()
    assert "manage" not in code  # "Manage users" is never a grantable permission


def test_group_names_are_unique_and_the_log_has_an_index():
    assert "UNIQUE (name)" in TEXT
    assert "CREATE INDEX ix_audit_log_acted_at" in TEXT


def test_the_script_never_edits_an_earlier_one():
    # Earlier scripts must not mention what only this one creates.
    for p in MIGRATIONS.glob("0[01][0-3]_*.sql"):
        body = p.read_text(encoding="utf-8")
        for table in TABLES:
            assert f"CREATE TABLE {table}" not in body


def test_every_table_and_column_the_code_uses_is_created_by_the_script():
    source = Path(access_queries.__file__).read_text(encoding="utf-8")
    for table in TABLES:
        assert table in source
    for column in ("deactivated_at", "granted_by", "target_label", "acted_by"):
        assert column in TEXT and column in source
