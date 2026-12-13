# ruff: noqa: F811  (db is a fixture imported from test_home)
"""A person may do what the groups they are in allow, and no more.

Permissions are the union of the person's active groups (db.auth_queries loads them into
user["permissions"]). A group may also give "all departments". An extra permission lets
someone act; it never lets them see more contracts, never lets a Contract admin approve
outside Facilities, and never gives "Manage users".
"""

import re
from pathlib import Path

import pytest

from db import migrate, queries
from tests.fake_auth_db import CORE_GROUPS
from tests.test_home import (  # noqa: F401 - db is a fixture
    CONTRACT_ADMIN,
    FACILITIES_CONTRACT,
    FINANCE,
    LEGAL,
    MANAGER,
    SUPERVISOR,
    USER_ADMIN,
    VP,
    db,
    row,
    seen,
)


def extra(user, *permissions):
    """The person as if an extra group gave them these permissions."""
    return {**user, "permissions": sorted({*user["permissions"], *permissions})}


def everywhere(user):
    """The person as if an extra group made them see all departments."""
    return {**user, "all_departments": True}


# --- can() ------------------------------------------------------------------------------


def test_an_extra_group_adds_the_action():
    assert not queries.can(SUPERVISOR, "approve")
    assert queries.can(extra(SUPERVISOR, "approve"), "approve")
    assert queries.can(extra(SUPERVISOR, "approve"), "upload")  # the core group still works


@pytest.mark.parametrize("role", list(CORE_GROUPS) + ["Employee", None])
@pytest.mark.parametrize("action", queries.ACTIONS)
def test_every_role_and_action_with_an_extra_permission(role, action):
    user = {"role": role, "permissions": [action]}
    assert queries.can(user, action) is True


def test_the_role_name_alone_gives_nothing():
    for role in CORE_GROUPS:
        assert not any(queries.can({"role": role}, a) for a in queries.ACTIONS)


def test_nothing_outside_the_four_actions_can_be_allowed():
    user = {**USER_ADMIN, "permissions": ["manage_users", "delete", "admin", ""]}
    for action in ("manage_users", "delete", "admin", ""):
        assert queries.can(user, action) is False


def test_no_user_or_no_permissions_means_no_rights():
    assert queries.can(None, "view") is False
    assert queries.can({"role": "Supervisor", "permissions": None}, "approve") is False
    assert queries.can({"role": "Supervisor"}, "approve") is False


# --- the seeded core groups ---------------------------------------------------------------


def test_the_core_groups_in_the_tests_match_the_migration_that_seeds_them():
    text = (Path(migrate.MIGRATIONS_DIR) / "044_seed_core_groups.sql").read_text(encoding="utf-8")
    seeded = {}
    for name, permission in re.findall(r"\(N'([^']+)', N'(view|upload|approve|edit)'\)", text):
        seeded.setdefault(name, set()).add(permission)
    assert seeded == {n: set(p) for n, (p, _) in CORE_GROUPS.items() if p}
    flags = dict(re.findall(r"\(N'([^']+)',\s+([01]),", text))
    assert {n: bool(int(f)) for n, f in flags.items()} == {n: e for n, (_, e) in CORE_GROUPS.items()}


# --- an extra permission never widens what someone sees ---------------------------------------


def test_a_view_permission_does_not_let_a_user_admin_see_contracts(db):
    assert seen(extra(USER_ADMIN, "view")) == set()


def test_extra_permissions_do_not_widen_a_supervisor_or_manager(db):
    assert seen(extra(SUPERVISOR, "view", "edit", "approve", "upload")) == {1, 2}  # their department
    assert seen(extra(MANAGER, "view", "edit", "approve", "upload")) == {1, 2}
    assert seen(extra(VP, "view")) == {3}


def test_a_manager_without_a_department_still_sees_nothing(db):
    assert seen(extra({**MANAGER, "department_id": None}, "view")) == set()


def test_a_group_that_sees_all_departments_widens_the_view(db):
    assert seen(SUPERVISOR) == {1, 2}
    assert seen(everywhere(SUPERVISOR)) == {1, 2, 3, 4}
    assert seen(everywhere(USER_ADMIN)) == set()  # still needs the view permission


def test_all_departments_is_what_lets_legal_and_finance_see_everything(db):
    for user in (LEGAL, FINANCE, CONTRACT_ADMIN):
        assert seen(user) == {1, 2, 3, 4}
        assert seen({**user, "all_departments": False}) == set()  # no department: nothing


# --- upload ------------------------------------------------------------------------------------------


def test_an_extra_upload_stays_inside_the_persons_own_department(db):
    legal_in_cardiology = extra({**LEGAL, "department_id": 1, "all_departments": False}, "upload")
    assert queries.upload_contract(legal_in_cardiology, "Echo", 1)
    with pytest.raises(PermissionError):
        queries.upload_contract(legal_in_cardiology, "Foxtrot", 2)
    assert db.execute("SELECT COUNT(*) FROM contracts").fetchone()[0] == 5


def test_without_the_permission_upload_is_still_refused(db):
    with pytest.raises(PermissionError):
        queries.upload_contract({**LEGAL, "department_id": 1}, "Echo", 1)


def test_a_user_admin_given_upload_has_no_department_to_upload_to(db):
    with pytest.raises(PermissionError):
        queries.upload_contract(extra(USER_ADMIN, "upload"), "Echo", 1)


def test_a_group_that_sees_all_departments_may_upload_into_any(db):
    assert queries.upload_contract(everywhere(SUPERVISOR), "Echo", 2)
    assert queries.upload_contract(CONTRACT_ADMIN, "Foxtrot", 3)


# --- approve ----------------------------------------------------------------------------------------------


def test_an_extra_approve_only_reaches_contracts_the_person_can_see(db):
    supervisor = extra(SUPERVISOR, "approve")
    assert queries.approve_contract(supervisor, 3) is False  # another department
    assert row(db, 3)[1] == "Draft"
    assert queries.approve_contract(supervisor, 2) is True  # a supervisor sees the whole department
    assert queries.approve_contract(supervisor, 1) is True
    assert row(db, 1)[1] == "Approved" and row(db, 2)[1] == "Approved"


def test_without_the_permission_approve_is_refused(db):
    with pytest.raises(PermissionError):
        queries.approve_contract(SUPERVISOR, 1)


def test_a_contract_admin_still_approves_only_facilities_with_any_extras(db):
    admin = extra(CONTRACT_ADMIN, "view", "upload", "edit", "approve")
    assert queries.approve_contract(admin, 1) is False
    assert queries.approve_contract(admin, 3) is False
    assert queries.approve_contract(admin, FACILITIES_CONTRACT) is True
    assert row(db, 1)[1] == "Draft"


def test_a_user_admin_given_approve_cannot_approve_anything(db):
    admin = extra(USER_ADMIN, "approve")
    for contract_id in (1, 2, 3, FACILITIES_CONTRACT):
        assert queries.approve_contract(admin, contract_id) is False
    assert {row(db, i)[1] for i in (1, 2, 3, 4)} == {"Draft"}


def test_a_manager_cannot_approve_outside_their_department_by_any_extra(db):
    assert queries.approve_contract(extra(MANAGER, "approve"), 3) is False


# --- edit ---------------------------------------------------------------------------------------------------


def test_an_extra_edit_only_changes_visible_contracts_and_needs_approval_again(db):
    supervisor = extra(SUPERVISOR, "edit")
    assert queries.edit_contract(supervisor, 3, "Changed") is False  # another department
    assert row(db, 3)[0] != "Changed"
    assert queries.edit_contract(supervisor, 2, "Changed") is True  # same department, not their upload
    assert queries.edit_contract(supervisor, 1, "Changed") is True
    assert row(db, 1)[:2] == ("Changed", "Draft")


def test_without_the_permission_edit_is_refused(db):
    with pytest.raises(PermissionError):
        queries.edit_contract(SUPERVISOR, 1, "Changed")


# --- the pages follow the groups ----------------------------------------------------------------------------


def test_an_extra_group_shows_up_on_the_pages(fake_db):
    from tests.access_helpers import login_as

    client, uid = login_as(fake_db, "Legal")
    assert 'action="/contracts/upload"' not in client.get("/contracts").text
    gid = fake_db.create_group("Loaders", "", "x")
    fake_db.set_group_permissions(gid, ["upload"], "x")
    fake_db.set_group_members(gid, [uid], "x")
    assert 'action="/contracts/upload"' in client.get("/contracts").text


def test_a_user_admin_given_view_gets_the_contract_tabs_but_no_contracts(fake_db):
    from tests.access_helpers import login_as

    client, uid = login_as(fake_db, "User Admin")
    gid = fake_db.create_group("Viewers", "", "x")
    fake_db.set_group_permissions(gid, ["view"], "x")
    fake_db.set_group_members(gid, [uid], "x")
    page = client.get("/")
    assert page.status_code == 200
    assert 'href="/contracts"' in page.text and "$0 in total value" in page.text


# --- the database layer builds a person's permissions from their groups -------------------------------------


def test_the_session_carries_the_union_of_the_persons_active_groups(fake_db):
    from app.security import hash_token

    uid = fake_db.add_user("a@example.test", role="Supervisor")
    fake_db.start_session(uid, "t1")
    gid = fake_db.create_group("G", "", "x")
    fake_db.set_group_members(gid, [uid], "x")
    fake_db.set_group_permissions(gid, ["edit"], "x")
    user = fake_db.get_user_by_session(hash_token("t1"))
    assert user["permissions"] == ["edit", "upload", "view"]
    assert user["all_departments"] is False
    fake_db.set_group_active(gid, False, "x")
    user = fake_db.get_user_by_session(hash_token("t1"))
    assert user["permissions"] == ["upload", "view"]


def test_exactly_one_core_group_per_person_is_what_the_fake_and_the_migration_agree_on(fake_db):
    text = (Path(migrate.MIGRATIONS_DIR) / "043_core_groups_schema.sql").read_text(encoding="utf-8")
    assert "UNIQUE INDEX ux_group_members_one_core ON group_members (user_id) WHERE is_core = 1" in text
    assert "FOREIGN KEY (group_id, is_core) REFERENCES user_groups (group_id, is_core)" in text
    uid = fake_db.add_user("a@example.test", role="Manager")
    assert len([g for g in fake_db.get_user(uid)["groups"] if g["is_core"]]) == 1
