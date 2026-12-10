# ruff: noqa: F811  (db is a fixture imported from test_home)
"""Permissions given to a person or a group add to their role, and no more.

A grant lets someone do an action. It never lets them see more contracts, never
lets a Contract admin approve outside Facilities, and never gives "Manage users".
"""

import pytest

from db import queries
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


def granted(user, *permissions):
    return {**user, "granted_permissions": list(permissions)}


# --- can() ------------------------------------------------------------------------------


def test_a_grant_adds_the_action_to_the_role():
    assert not queries.can(SUPERVISOR, "approve")
    assert queries.can(granted(SUPERVISOR, "approve"), "approve")
    assert queries.can(granted(SUPERVISOR, "approve"), "upload")  # the role still works


def test_a_grant_takes_nothing_away():
    for role_user in (SUPERVISOR, MANAGER, VP, CONTRACT_ADMIN, LEGAL, FINANCE):
        plain = {a for a in queries.ACTIONS if queries.can(role_user, a)}
        with_grant = {
            a for a in queries.ACTIONS if queries.can(granted(role_user, "view"), a)
        }
        assert plain <= with_grant


@pytest.mark.parametrize("role", list(queries.PERMISSIONS) + ["User Admin", "Employee", None])
@pytest.mark.parametrize("action", queries.ACTIONS)
def test_every_role_and_action_with_a_grant(role, action):
    user = {"role": role, "granted_permissions": [action]}
    assert queries.can(user, action) is True


def test_nothing_outside_the_four_actions_can_be_granted():
    user = granted(USER_ADMIN, "manage_users", "delete", "admin", "")
    for action in ("manage_users", "delete", "admin", ""):
        assert queries.can(user, action) is False


def test_no_user_or_no_grants_means_no_extra_rights():
    assert queries.can(None, "view") is False
    assert queries.can({"role": "Supervisor", "granted_permissions": None}, "approve") is False
    assert queries.can({"role": "Supervisor"}, "approve") is False


# --- a grant never widens what someone sees ---------------------------------------------------


def test_a_view_grant_does_not_let_a_user_admin_see_contracts(db):
    assert seen(granted(USER_ADMIN, "view")) == set()


def test_a_view_grant_does_not_widen_a_supervisor_or_manager(db):
    assert seen(granted(SUPERVISOR, "view", "edit", "approve", "upload")) == {1, 2}  # the whole department
    assert seen(granted(MANAGER, "view", "edit", "approve", "upload")) == {1, 2}
    assert seen(granted(VP, "view")) == {3}


def test_a_manager_without_a_department_still_sees_nothing(db):
    assert seen(granted({**MANAGER, "department_id": None}, "view")) == set()


def test_a_grant_for_a_role_that_sees_everything_changes_no_view(db):
    for user in (LEGAL, FINANCE, CONTRACT_ADMIN):
        assert seen(granted(user, "view")) == seen(user)


# --- upload ------------------------------------------------------------------------------------------


def test_a_granted_upload_stays_inside_the_persons_own_department(db):
    legal_in_cardiology = granted({**LEGAL, "department_id": 1}, "upload")
    assert queries.upload_contract(legal_in_cardiology, "Echo", 1)
    with pytest.raises(PermissionError):
        queries.upload_contract(legal_in_cardiology, "Foxtrot", 2)
    assert db.execute("SELECT COUNT(*) FROM contracts").fetchone()[0] == 5


def test_without_the_grant_upload_is_still_refused(db):
    with pytest.raises(PermissionError):
        queries.upload_contract({**LEGAL, "department_id": 1}, "Echo", 1)


def test_a_user_admin_granted_upload_has_no_department_to_upload_to(db):
    with pytest.raises(PermissionError):
        queries.upload_contract(granted(USER_ADMIN, "upload"), "Echo", 1)


# --- approve ----------------------------------------------------------------------------------------------


def test_a_granted_approve_only_reaches_contracts_the_person_can_see(db):
    supervisor = granted(SUPERVISOR, "approve")
    assert queries.approve_contract(supervisor, 3) is False  # another department
    assert row(db, 3)[1] == "Draft"
    assert queries.approve_contract(supervisor, 2) is True  # a supervisor sees the whole department
    assert queries.approve_contract(supervisor, 1) is True
    assert row(db, 1)[1] == "Approved" and row(db, 2)[1] == "Approved"


def test_without_the_grant_approve_is_refused(db):
    with pytest.raises(PermissionError):
        queries.approve_contract(SUPERVISOR, 1)


def test_a_contract_admin_still_approves_only_facilities_with_any_grants(db):
    admin = granted(CONTRACT_ADMIN, "view", "upload", "edit", "approve")
    assert queries.approve_contract(admin, 1) is False
    assert queries.approve_contract(admin, 3) is False
    assert queries.approve_contract(admin, FACILITIES_CONTRACT) is True
    assert row(db, 1)[1] == "Draft"


def test_a_user_admin_granted_approve_cannot_approve_anything(db):
    admin = granted(USER_ADMIN, "approve")
    for contract_id in (1, 2, 3, FACILITIES_CONTRACT):
        assert queries.approve_contract(admin, contract_id) is False
    assert {row(db, i)[1] for i in (1, 2, 3, 4)} == {"Draft"}


def test_a_manager_cannot_approve_outside_their_department_by_any_grant(db):
    assert queries.approve_contract(granted(MANAGER, "approve"), 3) is False


# --- edit ---------------------------------------------------------------------------------------------------


def test_a_granted_edit_only_changes_visible_contracts_and_needs_approval_again(db):
    supervisor = granted(SUPERVISOR, "edit")
    assert queries.edit_contract(supervisor, 3, "Changed") is False  # another department
    assert row(db, 3)[0] != "Changed"
    assert queries.edit_contract(supervisor, 2, "Changed") is True  # same department, not their upload
    assert queries.edit_contract(supervisor, 1, "Changed") is True
    assert row(db, 1)[:2] == ("Changed", "Draft")


def test_without_the_grant_edit_is_refused(db):
    with pytest.raises(PermissionError):
        queries.edit_contract(SUPERVISOR, 1, "Changed")


# --- the pages show what was granted ----------------------------------------------------------------------------


def test_the_home_page_lists_a_granted_action(fake_db):
    from tests.access_helpers import login_as

    client, uid = login_as(fake_db, "Supervisor")
    text = client.get("/").text
    assert "approve" not in text.split("you can:")[1].split("</p>")[0]
    fake_db.set_user_permissions(uid, ["approve"], "admin@example.test")
    text = client.get("/").text
    assert "approve" in text.split("you can:")[1].split("</p>")[0]


def test_a_user_admin_given_view_gets_the_contract_tabs_but_no_contracts(fake_db):
    from tests.access_helpers import login_as

    client, uid = login_as(fake_db, "User Admin")
    fake_db.set_user_permissions(uid, ["view"], "x")
    page = client.get("/")
    assert page.status_code == 200
    assert "Contracts visible: <strong>0</strong>" in page.text


# --- the database layer feeds a person's grants into their session ---------------------------------------------------


def test_the_session_carries_the_grants_from_the_person_and_their_active_groups(fake_db):
    uid = fake_db.add_user("a@example.test", role="Supervisor")
    fake_db.start_session(uid, "t1")
    from app.security import hash_token

    gid = fake_db.create_group("G", "", "x")
    fake_db.set_group_members(gid, [uid], "x")
    fake_db.set_group_permissions(gid, ["edit"], "x")
    fake_db.set_user_permissions(uid, ["approve"], "x")
    user = fake_db.get_user_by_session(hash_token("t1"))
    assert user["granted_permissions"] == ["approve", "edit"]
    fake_db.set_group_active(gid, False, "x")
    user = fake_db.get_user_by_session(hash_token("t1"))
    assert user["granted_permissions"] == ["approve"]
