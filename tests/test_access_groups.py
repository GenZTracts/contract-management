"""User and Groups tab: groups, permissions overview and activity."""

import pytest

from app import access
from tests.access_helpers import login_as, new_client, send

NOT_ADMIN = ["Supervisor", "Manager", "VP", "Contract Admin", "Legal", "Finance"]


@pytest.fixture
def admin(fake_db):
    return login_as(fake_db, "User Admin", email="admin@example.test")


def make_group(fake_db, name="Radiology Leads", description="", permissions=(), members=()):
    gid = fake_db.create_group(name, description, "seed@example.test")
    fake_db.set_group_permissions(gid, permissions, "seed@example.test")
    fake_db.set_group_members(gid, members, "seed@example.test")
    fake_db.audit.clear()
    return gid


def custom(fake_db):
    """The groups an admin made (not the seven core groups the migration seeds)."""
    return {i: g for i, g in fake_db.groups.items() if not g["is_core"]}


def person(fake_db, email="pat@example.test", role="User Admin", **extra):
    # User Admin's core group gives no permissions, so a test sees only what it adds.
    return fake_db.add_user(email, role=role, **extra)


# --- who may open it ----------------------------------------------------------------

GROUP_PAGES = [
    ("GET", "/access/groups"),
    ("GET", "/access/groups/G"),
    ("GET", "/access/groups/G/deactivate"),
    ("GET", "/access/permissions"),
    ("GET", "/access/activity"),
    ("POST", "/access/groups"),
    ("POST", "/access/groups/G/details"),
    ("POST", "/access/groups/G/members"),
    ("POST", "/access/groups/G/permissions"),
    ("POST", "/access/groups/G/deactivate"),
    ("POST", "/access/groups/G/activate"),
]


@pytest.mark.parametrize("method,path", GROUP_PAGES)
@pytest.mark.parametrize("role", NOT_ADMIN)
def test_only_a_user_admin_may_use_the_group_pages(fake_db, role, method, path):
    gid = make_group(fake_db)
    client, _ = login_as(fake_db, role)
    path = path.replace("/G", f"/{gid}")
    if method == "GET":
        assert client.get(path).status_code == 403
    else:
        r = send(client, path, {"name": "Hijack", "perm_approve": "1"})
        assert r.status_code == 403
    assert fake_db.groups[gid]["name"] == "Radiology Leads"
    assert fake_db.group_permissions[gid] == set()
    assert fake_db.audit == []


@pytest.mark.parametrize("method,path", GROUP_PAGES)
def test_logged_out_visitors_are_sent_to_login(fake_db, method, path):
    gid = make_group(fake_db)
    path = path.replace("/G", f"/{gid}")
    client = new_client()
    r = client.get(path) if method == "GET" else send(client, path, {})
    assert r.status_code in (303, 403)
    if method == "GET":
        assert r.headers["location"] == "/login"


@pytest.mark.parametrize("path", ["", "/deactivate", "/details", "/members", "/permissions"])
def test_an_unknown_group_is_a_404(fake_db, admin, path):
    client, _ = admin
    if path in ("", "/deactivate"):
        assert client.get(f"/access/groups/999{path}").status_code == 404
    else:
        assert send(client, f"/access/groups/999{path}", {"name": "x"}).status_code == 404


# --- create and edit -------------------------------------------------------------------


def test_the_groups_page_lists_the_core_groups_first_and_locked(fake_db, admin):
    client, _ = admin
    make_group(fake_db, "Aardvarks")
    page = client.get("/access/groups").text
    assert page.count("Core</span>") == 7
    assert page.index("Supervisor") < page.index("Aardvarks")
    supervisor = next(i for i, g in fake_db.groups.items() if g["name"] == "Supervisor")
    assert f"/access/groups/{supervisor}/deactivate" not in page


def test_a_group_is_created_and_logged(fake_db, admin):
    client, _ = admin
    r = send(client, "/access/groups", {"name": "  Radiology Leads ", "description": "Heads of imaging"})
    assert r.status_code == 303
    gid = max(fake_db.groups)
    assert r.headers["location"] == f"/access/groups/{gid}?saved=created"
    assert fake_db.groups[gid]["name"] == "Radiology Leads"
    assert fake_db.groups[gid]["is_active"] is True
    entry = fake_db.audit[0]
    assert (entry["action"], entry["acted_by"]) == ("group.create", "admin@example.test")
    page = client.get("/access/groups").text
    assert "Radiology Leads" in page and "Heads of imaging" in page


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
def test_a_group_needs_a_sensible_name(fake_db, admin, name):
    client, _ = admin
    r = send(client, "/access/groups", {"name": name})
    assert r.status_code == 400 and "must be 1 to 100" in r.text
    assert custom(fake_db) == {}


def test_a_long_description_is_refused(fake_db, admin):
    client, _ = admin
    r = send(client, "/access/groups", {"name": "A", "description": "x" * 501})
    assert r.status_code == 400 and "up to 500" in r.text
    assert custom(fake_db) == {}


@pytest.mark.parametrize("again", ["Radiology Leads", "radiology leads"])
def test_two_groups_cannot_share_a_name(fake_db, admin, again):
    client, _ = admin
    make_group(fake_db)
    r = send(client, "/access/groups", {"name": again})
    assert r.status_code == 409 and "already exists" in r.text
    assert len(custom(fake_db)) == 1


def test_the_group_page_shows_what_was_saved(fake_db, admin):
    client, _ = admin
    gid = make_group(fake_db, description="Imaging", permissions=["view"])
    page = client.get(f"/access/groups/{gid}").text
    assert 'value="Radiology Leads"' in page and "Imaging" in page
    assert 'id="perm_view" name="perm_view" value="1" checked' in page
    assert 'id="perm_approve" name="perm_approve" value="1" checked' not in page


def test_a_group_is_renamed(fake_db, admin):
    client, _ = admin
    gid = make_group(fake_db)
    r = send(client, f"/access/groups/{gid}/details", {"name": "Imaging", "description": "New"})
    assert r.status_code == 303
    assert (fake_db.groups[gid]["name"], fake_db.groups[gid]["description"]) == ("Imaging", "New")
    assert fake_db.audit[0]["action"] == "group.update"


def test_a_rename_to_another_groups_name_is_refused(fake_db, admin):
    client, _ = admin
    make_group(fake_db, "One")
    two = make_group(fake_db, "Two")
    r = send(client, f"/access/groups/{two}/details", {"name": "one"})
    assert r.status_code == 409 and fake_db.groups[two]["name"] == "Two"


def test_keeping_the_same_name_is_not_a_clash(fake_db, admin):
    client, _ = admin
    gid = make_group(fake_db)
    r = send(client, f"/access/groups/{gid}/details", {"name": "Radiology Leads", "description": "x"})
    assert r.status_code == 303


def test_a_blank_rename_is_refused(fake_db, admin):
    client, _ = admin
    gid = make_group(fake_db)
    assert send(client, f"/access/groups/{gid}/details", {"name": " "}).status_code == 400
    assert fake_db.groups[gid]["name"] == "Radiology Leads"


# --- members ---------------------------------------------------------------------------------


def test_members_are_chosen_with_tick_boxes(fake_db, admin):
    client, _ = admin
    a = person(fake_db, "a@example.test")
    b = person(fake_db, "b@example.test")
    c = person(fake_db, "c@example.test")
    gid = make_group(fake_db, members=[c])
    r = send(client, f"/access/groups/{gid}/members", {f"member_{a}": "1", f"member_{b}": "1"})
    assert r.status_code == 303
    assert fake_db.group_members[gid] == {a, b}
    page = client.get(f"/access/groups/{gid}").text
    assert f'id="member_{a}" name="member_{a}" value="1" checked' in page
    assert f'id="member_{c}" name="member_{c}" value="1" checked' not in page
    assert fake_db.audit[0]["action"] == "group.members"


def test_ids_that_are_not_users_are_ignored(fake_db, admin):
    client, _ = admin
    a = person(fake_db, "a@example.test")
    gid = make_group(fake_db)
    send(client, f"/access/groups/{gid}/members", {f"member_{a}": "1", "member_999": "1", "member_x": "1"})
    assert fake_db.group_members[gid] == {a}


def test_saving_no_members_empties_the_group(fake_db, admin):
    client, _ = admin
    a = person(fake_db, "a@example.test")
    gid = make_group(fake_db, members=[a])
    send(client, f"/access/groups/{gid}/members")
    assert fake_db.group_members[gid] == set()


def test_a_person_can_be_in_several_groups(fake_db, admin):
    client, _ = admin
    a = person(fake_db, "a@example.test")
    g1 = make_group(fake_db, "One", members=[a])
    g2 = make_group(fake_db, "Two", members=[a])
    page = client.get("/access/users").text
    assert f"/access/groups/{g1}" in page and f"/access/groups/{g2}" in page


def test_not_active_people_can_still_be_listed_as_members(fake_db, admin):
    client, _ = admin
    a = person(fake_db, "gone@example.test", active=False)
    gid = make_group(fake_db, members=[a])
    assert "not active" in client.get(f"/access/groups/{gid}").text


# --- permissions given to a group -------------------------------------------------------


def test_group_permissions_are_saved_and_logged(fake_db, admin):
    client, _ = admin
    gid = make_group(fake_db)
    r = send(client, f"/access/groups/{gid}/permissions", {"perm_upload": "1", "perm_approve": "1"})
    assert r.status_code == 303
    assert fake_db.group_permissions[gid] == {"upload", "approve"}
    assert fake_db.audit[0]["detail"] == "approve, upload"


def test_only_the_four_contract_actions_can_be_given_to_a_group(fake_db, admin):
    client, _ = admin
    gid = make_group(fake_db)
    send(client, f"/access/groups/{gid}/permissions", {"perm_manage_users": "1", "perm_edit": "1"})
    assert fake_db.group_permissions[gid] == {"edit"}


def test_a_group_permission_reaches_every_member(fake_db, admin):
    client, _ = admin
    a = person(fake_db, "a@example.test")
    b = person(fake_db, "b@example.test")
    gid = make_group(fake_db, members=[a], permissions=["approve"])
    assert fake_db.granted(a) == ["approve"]
    assert fake_db.granted(b) == []
    send(client, f"/access/groups/{gid}/members", {f"member_{b}": "1"})
    assert fake_db.granted(a) == [] and fake_db.granted(b) == ["approve"]


def test_removing_a_group_permission_takes_it_from_the_members(fake_db, admin):
    client, _ = admin
    a = person(fake_db, "a@example.test")
    gid = make_group(fake_db, members=[a], permissions=["approve", "edit"])
    send(client, f"/access/groups/{gid}/permissions", {"perm_edit": "1"})
    assert fake_db.granted(a) == ["edit"]


def test_a_person_gets_the_union_of_every_group_they_are_in(fake_db):
    a = person(fake_db, "a@example.test", "Supervisor")
    make_group(fake_db, "One", members=[a], permissions=["view", "edit"])
    make_group(fake_db, "Two", members=[a], permissions=["edit", "approve"])
    assert fake_db.granted(a) == ["approve", "edit", "upload", "view"]  # Supervisor: view, upload


def test_unknown_permission_names_are_refused_by_the_database_layer(fake_db):
    gid = make_group(fake_db)
    for bad in (["manage_users"], ["view", "delete"]):
        with pytest.raises(ValueError):
            fake_db.set_group_permissions(gid, bad, "x")


# --- core groups --------------------------------------------------------------------------


def core_id(fake_db, name):
    return next(i for i, g in fake_db.groups.items() if g["name"] == name and g["is_core"])


def test_a_core_group_cannot_be_deactivated(fake_db, admin):
    client, _ = admin
    gid = core_id(fake_db, "Legal")
    assert client.get(f"/access/groups/{gid}/deactivate").status_code == 400
    send(client, f"/access/groups/{gid}/deactivate")
    assert fake_db.groups[gid]["is_active"] is True
    assert fake_db.audit == []


def test_a_core_groups_members_follow_the_persons_role(fake_db, admin):
    client, _ = admin
    a = person(fake_db, "a@example.test", "Legal")
    gid = core_id(fake_db, "Legal")
    assert send(client, f"/access/groups/{gid}/members", {}).status_code == 400
    assert a in fake_db.group_members[gid]


def test_changing_a_core_groups_permissions_asks_for_a_confirmation(fake_db, admin):
    client, _ = admin
    gid = core_id(fake_db, "Legal")
    r = send(client, f"/access/groups/{gid}/permissions", {"perm_view": "1", "perm_upload": "1"})
    assert r.status_code == 400 and "core group" in r.text
    assert fake_db.group_permissions[gid] == {"view"}
    r = send(client, f"/access/groups/{gid}/permissions", {"perm_view": "1", "perm_upload": "1", "confirm_core": "1"})
    assert r.status_code == 303 and fake_db.group_permissions[gid] == {"view", "upload"}
    assert fake_db.audit[-1]["action"] == "group.permissions"
    legal = person(fake_db, "l@example.test", "Legal")
    assert fake_db.granted(legal) == ["upload", "view"]  # the edit reaches the whole role


def test_the_last_group_that_allows_viewing_cannot_lose_it(fake_db, admin):
    client, _ = admin
    for name in ("Supervisor", "Manager", "VP", "Contract Admin", "Legal"):
        fake_db.group_permissions[core_id(fake_db, name)] = set()
    finance = core_id(fake_db, "Finance")
    r = send(client, f"/access/groups/{finance}/permissions", {"confirm_core": "1"})
    assert r.status_code == 409 and "viewing" in r.text
    assert fake_db.group_permissions[finance] == {"view"}


def test_core_group_names_cannot_be_reused_by_a_custom_group(fake_db, admin):
    client, _ = admin
    r = send(client, "/access/groups", {"name": "legal"})
    assert r.status_code == 409 and custom(fake_db) == {}


# --- the all-departments setting ----------------------------------------------------------


def test_a_group_that_sees_all_departments_needs_the_confirmation_box(fake_db, admin):
    client, _ = admin
    r = send(client, "/access/groups", {"name": "Auditors", "all_departments": "1"})
    assert r.status_code == 400 and "sees all departments" in r.text
    assert custom(fake_db) == {}
    r = send(client, "/access/groups", {"name": "Auditors", "all_departments": "1", "confirm_all": "1"})
    assert r.status_code == 303
    gid = max(fake_db.groups)
    assert fake_db.groups[gid]["all_departments"] is True
    assert "All departments" in client.get("/access/groups").text


def test_the_flag_reaches_every_member_and_is_logged_when_it_changes(fake_db, admin):
    client, _ = admin
    a = person(fake_db, "a@example.test", "Supervisor")
    gid = make_group(fake_db, "Auditors", members=[a], permissions=["view"])
    assert fake_db.sees_all(a) is False
    send(client, f"/access/groups/{gid}/details", {"name": "Auditors", "all_departments": "1"})
    assert fake_db.sees_all(a) is False  # no confirmation, no change
    r = send(client, f"/access/groups/{gid}/details", {"name": "Auditors", "all_departments": "1", "confirm_all": "1"})
    assert r.status_code == 303 and fake_db.sees_all(a) is True
    assert [e["action"] for e in fake_db.audit] == ["group.update", "group.all_departments"]
    send(client, f"/access/groups/{gid}/details", {"name": "Auditors"})
    assert fake_db.sees_all(a) is False


def test_a_not_active_group_gives_no_all_departments(fake_db, admin):
    a = person(fake_db, "a@example.test", "Supervisor")
    gid = make_group(fake_db, "Auditors", members=[a])
    fake_db.groups[gid]["all_departments"] = True
    assert fake_db.sees_all(a) is True
    fake_db.set_group_active(gid, False, "x")
    assert fake_db.sees_all(a) is False


# --- deactivate and reactivate ----------------------------------------------------------


def test_a_not_active_group_grants_nothing_but_keeps_its_members(fake_db, admin):
    client, _ = admin
    a = person(fake_db, "a@example.test")
    gid = make_group(fake_db, members=[a], permissions=["approve"])
    assert "Deactivate group Radiology Leads?" in client.get(f"/access/groups/{gid}/deactivate").text
    assert fake_db.groups[gid]["is_active"] is True  # asking changed nothing
    r = send(client, f"/access/groups/{gid}/deactivate")
    assert r.status_code == 303 and r.headers["location"] == "/access/groups?saved=deactivated"
    assert fake_db.groups[gid]["is_active"] is False
    assert fake_db.granted(a) == []
    assert fake_db.group_members[gid] == {a} and fake_db.group_permissions[gid] == {"approve"}
    assert fake_db.audit[0]["action"] == "group.deactivate"


def test_reactivating_a_group_gives_the_permissions_back(fake_db, admin):
    client, _ = admin
    a = person(fake_db, "a@example.test")
    gid = make_group(fake_db, members=[a], permissions=["approve"])
    send(client, f"/access/groups/{gid}/deactivate")
    r = send(client, f"/access/groups/{gid}/activate")
    assert r.status_code == 303 and r.headers["location"].endswith("saved=activated")
    assert fake_db.granted(a) == ["approve"]
    assert fake_db.audit[-1]["action"] == "group.activate"


def test_a_group_is_never_deleted(fake_db, admin):
    client, _ = admin
    gid = make_group(fake_db)
    assert send(client, f"/access/groups/{gid}/delete").status_code in (404, 405)
    assert client.delete(f"/access/groups/{gid}").status_code in (404, 405)
    assert gid in fake_db.groups


def test_deactivating_twice_logs_once(fake_db, admin):
    client, _ = admin
    gid = make_group(fake_db)
    send(client, f"/access/groups/{gid}/deactivate")
    send(client, f"/access/groups/{gid}/deactivate")
    assert [e["action"] for e in fake_db.audit] == ["group.deactivate"]


def test_the_list_marks_not_active_groups(fake_db, admin):
    client, _ = admin
    gid = make_group(fake_db)
    fake_db.set_group_active(gid, False, "x")
    page = client.get("/access/groups").text
    assert "Not active" in page and "Reactivate" in page


# --- the permissions overview -----------------------------------------------------------------


def test_the_role_table_matches_the_core_groups(fake_db):
    from db.queries import ACTIONS

    rows = {r["label"]: r for r in access._role_rows(fake_db.list_groups())}
    assert len(rows) == 7
    for g in fake_db.list_groups():
        row = rows[access.ROLE_LABELS[g["name"]]]
        for action in ACTIONS:
            assert row["actions"][action] == (action in g["permissions"])
        assert row["scope"] == ("Every contract" if g["all_departments"] else "Their departments")
    assert sum(r["manages_users"] for r in rows.values()) == 1


def test_the_permissions_page_has_only_the_per_person_table(fake_db, admin):
    client, _ = admin
    page = client.get("/access/permissions").text
    assert page.count("<table") == 1
    for gone in ("What each role may do", "What each group gives", "Where each person's rights come from</h2>"):
        assert gone not in page


def test_the_page_shows_where_each_persons_rights_come_from(fake_db, admin):
    client, _ = admin
    a = person(fake_db, "a@example.test", "Legal")
    make_group(fake_db, "Radiology Leads", members=[a], permissions=["approve"])
    page = client.get("/access/permissions").text
    section = page.split("<table")[1]
    assert "mark-yes" in section and "mark-no" in section


def test_permission_sources_name_every_active_group_that_gives_the_right():
    person_ = {
        "role": "Manager",
        "groups": [
            {"group_id": 0, "name": "Manager", "is_active": True},
            {"group_id": 1, "name": "G1", "is_active": True},
            {"group_id": 2, "name": "G2", "is_active": False},
        ],
    }
    groups = [
        {"group_id": 0, "name": "Manager", "is_active": True, "permissions": ["view", "upload"]},
        {"group_id": 1, "name": "G1", "is_active": True, "permissions": ["approve", "view"]},
        {"group_id": 2, "name": "G2", "is_active": False, "permissions": ["edit"]},
    ]
    found = access.permission_sources(person_, groups)
    assert found["approve"] == ["Group: G1"]
    assert found["upload"] == ["Group: Manager"]
    assert found["view"] == ["Group: Manager", "Group: G1"]
    assert found["edit"] == []  # the not-active group gives nothing


def test_a_person_in_no_group_shows_no_sources():
    person_ = {"role": "User Admin", "groups": []}
    assert all(v == [] for v in access.permission_sources(person_, []).values())


# --- activity ----------------------------------------------------------------------


def test_there_is_no_departments_section(fake_db, admin):
    client, _ = admin
    assert client.get("/access/departments").status_code == 404
    assert ">Departments</a>" not in client.get("/access/users").text


def test_the_activity_page_lists_changes_newest_first(fake_db, admin):
    client, _ = admin
    assert "Nothing has been recorded" in client.get("/access/activity").text
    send(client, "/access/groups", {"name": "First"})
    send(client, "/access/groups", {"name": "Second"})
    page = client.get("/access/activity").text
    assert page.index("Second") < page.index("First")
    assert "admin@example.test" in page and "group.create" in page


def test_the_eastern_filter_follows_daylight_saving():
    from datetime import datetime

    from app.templating import eastern

    assert eastern(datetime(2026, 1, 15, 15, 0)) == "2026-01-15 10:00"  # EST, 5 hours
    assert eastern(datetime(2026, 7, 15, 15, 0)) == "2026-07-15 11:00"  # EDT, 4 hours


def test_the_activity_page_shows_eastern_time_after_the_detail(fake_db, admin):
    client, _ = admin
    send(client, "/access/groups", {"name": "First"})
    page = client.get("/access/activity").text
    head = page.split("<thead>")[1].split("</thead>")[0]
    assert "UTC" not in head
    cells = [c.split("</th>")[0] for c in head.split("<th>")[1:]]
    assert cells == ["Who", "What", "About", "Detail", "When (EST)"]


def test_the_activity_page_cannot_be_used_to_change_anything(fake_db, admin):
    client, _ = admin
    assert send(client, "/access/activity", {"x": "1"}).status_code == 405
    assert client.delete("/access/activity").status_code == 405


# --- text is shown safely --------------------------------------------------------------------------------


def test_group_names_are_escaped_on_every_page(fake_db, admin):
    client, _ = admin
    evil = "<script>alert(1)</script>"
    assert send(client, "/access/groups", {"name": evil}).status_code == 303
    for path in ("/access/groups", "/access/permissions", "/access/activity"):
        page = client.get(path).text
        assert "<script>alert(1)</script>" not in page
    gid = max(fake_db.groups)
    assert "<script>alert(1)</script>" not in client.get(f"/access/groups/{gid}").text
