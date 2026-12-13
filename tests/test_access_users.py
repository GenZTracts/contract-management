"""User and Groups tab: creating, editing and deactivating users."""

import pytest

from app import security
from tests.access_helpers import DEPT, login_as, new_client, send
from tests.conftest import PASSWORD, PASSWORD_HASH
from tests.test_auth_flow import post

NOT_ADMIN = ["Supervisor", "Manager", "VP", "Contract Admin", "Legal", "Finance"]
PASSWORD_2 = "another long password 42"


@pytest.fixture
def admin(fake_db):
    client, uid = login_as(fake_db, "User Admin", email="admin@example.test")
    return client, uid


def person(fake_db, email="pat@example.test", role="Supervisor", **extra):
    return fake_db.add_user(email, role=role, password_hash=PASSWORD_HASH, **extra)


def log_of(fake_db, action):
    return [e for e in fake_db.audit if e["action"] == action]


# --- who may open it ------------------------------------------------------------


USER_PAGES = [
    ("GET", "/access/users"),
    ("GET", "/access/users/new"),
    ("GET", "/access/users/1/edit"),
    ("GET", "/access/users/1/deactivate"),
    ("POST", "/access/users/new"),
    ("POST", "/access/users/1/edit"),
    ("POST", "/access/users/1/password"),
    ("POST", "/access/users/1/deactivate"),
    ("POST", "/access/users/1/activate"),
]


@pytest.mark.parametrize("method,path", USER_PAGES)
@pytest.mark.parametrize("role", NOT_ADMIN)
def test_only_a_user_admin_may_use_the_user_pages(fake_db, role, method, path):
    victim = person(fake_db, "victim@example.test")
    client, _ = login_as(fake_db, role)
    path = path.replace("/1/", f"/{victim}/")
    if method == "GET":
        assert client.get(path).status_code == 403
    else:
        assert send(client, path, {"role": "Legal", "display_name": "X"}).status_code == 403
    assert fake_db.users[victim]["role"] == "Supervisor"
    assert fake_db.users[victim]["is_active"] is True
    assert fake_db.audit == []


@pytest.mark.parametrize("method,path", USER_PAGES)
def test_logged_out_visitors_go_to_the_login_page(fake_db, method, path):
    client = new_client()
    if method == "GET":
        r = client.get(path)
    else:
        r = send(client, path, {})
    assert r.status_code in (303, 403)
    if method == "GET":
        assert r.headers["location"] == "/login"


def test_a_post_without_a_form_token_is_refused_and_changes_nothing(fake_db, admin):
    client, _ = admin
    victim = person(fake_db)
    r = client.post(f"/access/users/{victim}/deactivate", data={})
    assert r.status_code == 403
    assert fake_db.users[victim]["is_active"] is True


def test_a_wrong_form_token_is_refused(fake_db, admin):
    client, _ = admin
    victim = person(fake_db)
    r = send(client, f"/access/users/{victim}/deactivate", token="forged")
    assert r.status_code == 403
    assert fake_db.users[victim]["is_active"] is True


def test_the_tab_link_is_only_in_the_header_for_a_user_admin(fake_db, admin):
    client, _ = admin
    assert "User and Groups" in client.get("/").text
    for role in NOT_ADMIN:
        other, _ = login_as(fake_db, role)
        assert "User and Groups" not in other.get("/").text


def test_every_page_of_the_tab_links_the_four_sections(fake_db, admin):
    client, _ = admin
    page = client.get("/access/users").text
    for label in ("Users", "Permissions", "Groups", "Activity"):
        assert f">{label}</a>" in page


# --- the list ---------------------------------------------------------------------


def test_the_list_shows_everyone_with_role_departments_and_status(fake_db, admin):
    client, _ = admin
    person(fake_db, "sup@example.test", "Supervisor")
    person(fake_db, "gone@example.test", "Manager", active=False)
    page = client.get("/access/users").text
    assert "sup@example.test" in page and "gone@example.test" in page
    assert "Synthetic Cardiology" in page
    assert "Not active" in page and "Reactivate" in page


@pytest.mark.parametrize(
    "show,present,absent",
    [
        ("active", "alive@example.test", "gone@example.test"),
        ("inactive", "gone@example.test", "alive@example.test"),
        ("all", "alive@example.test", None),
        ("nonsense", "alive@example.test", None),
    ],
)
def test_the_list_can_be_filtered_by_status(fake_db, admin, show, present, absent):
    client, _ = admin
    person(fake_db, "alive@example.test")
    person(fake_db, "gone@example.test", active=False)
    page = client.get(f"/access/users?show={show}").text
    assert present in page
    if absent:
        assert absent not in page
    else:
        assert "gone@example.test" in page


def test_the_list_never_shows_a_password_hash(fake_db, admin):
    client, _ = admin
    person(fake_db)
    assert "scrypt" not in client.get("/access/users").text


# --- add a user -------------------------------------------------------------------


def new_user_form(**changes):
    form = {
        "email": "New.Person@Example.test",
        "password": PASSWORD,
        "role": "Supervisor",
        f"dept_{DEPT['cardiology']}": "1",
    }
    form.update(changes)
    return {k: v for k, v in form.items() if v is not None}


def test_a_user_admin_adds_a_user_who_can_then_log_in(fake_db, admin):
    client, _ = admin
    r = send(client, "/access/users/new", new_user_form())
    assert r.status_code == 303 and r.headers["location"] == "/access/users?saved=created"
    made = fake_db.get_user_by_email("new.person@example.test")
    assert made["role"] == "Supervisor" and made["department_names"] == ["Synthetic Cardiology"]
    assert made["password_hash"] != PASSWORD and "scrypt" in made["password_hash"]
    other = new_client()
    r = post(other, "/login", {"email": "new.person@example.test", "password": PASSWORD})
    assert r.status_code == 303
    assert log_of(fake_db, "user.create")[0]["acted_by"] == "admin@example.test"


def test_a_vp_can_be_given_several_departments(fake_db, admin):
    client, _ = admin
    form = new_user_form(role="VP", **{f"dept_{DEPT['radiology']}": "1"})
    assert send(client, "/access/users/new", form).status_code == 303
    made = fake_db.get_user_by_email("new.person@example.test")
    assert made["department_names"] == ["Synthetic Cardiology", "Synthetic Radiology"]


@pytest.mark.parametrize("role", ["Legal", "Finance", "Contract Admin", "User Admin"])
def test_roles_without_a_department_get_none(fake_db, admin, role):
    client, _ = admin
    assert send(client, "/access/users/new", new_user_form(role=role)).status_code == 303
    assert fake_db.get_user_by_email("new.person@example.test")["department_names"] == []


@pytest.mark.parametrize(
    "changes,message",
    [
        ({"email": "not-an-email"}, "valid email"),
        ({"email": "a" * 250 + "@example.test"}, "valid email"),
        ({"password": "short"}, "Password must be"),
        ({"password": "x" * 200}, "Password must be"),
        ({"role": ""}, "Choose a role"),
        ({"role": "Super Admin"}, "Choose a role"),
        ({"role": "VP", f"dept_{DEPT['cardiology']}": None}, "at least one department"),
        ({"role": "Manager", f"dept_{DEPT['cardiology']}": None}, "exactly one department"),
        ({"role": "Supervisor", f"dept_{DEPT['radiology']}": "1"}, "exactly one department"),
    ],
)
def test_bad_new_user_forms_are_refused(fake_db, admin, changes, message):
    client, _ = admin
    r = send(client, "/access/users/new", new_user_form(**changes))
    assert r.status_code == 400 and message in r.text
    assert len(fake_db.users) == 1  # only the admin
    assert fake_db.audit == []


def test_an_email_that_already_has_an_account_is_refused(fake_db, admin):
    client, _ = admin
    person(fake_db, "new.person@example.test")
    r = send(client, "/access/users/new", new_user_form())
    assert r.status_code == 409 and "already has an account" in r.text


def test_the_new_user_form_keeps_what_was_typed(fake_db, admin):
    client, _ = admin
    r = send(client, "/access/users/new", new_user_form(email="keep@example.test", password="x"))
    assert 'value="keep@example.test"' in r.text
    assert "password" in r.text and 'value="x"' not in r.text


# --- edit a user ------------------------------------------------------------------


def test_the_edit_page_shows_the_current_values(fake_db, admin):
    client, _ = admin
    uid = person(fake_db, "pat@example.test", display_name="Pat Example")
    page = client.get(f"/access/users/{uid}/edit").text
    assert 'value="Pat Example"' in page and "pat@example.test" in page
    assert 'id="dept_1" name="dept_1" value="1" checked' in page


def test_a_user_admin_changes_name_role_and_departments(fake_db, admin):
    client, _ = admin
    uid = person(fake_db)
    data = {"display_name": "  Pat Q  ", "role": "VP", "dept_1": "1", "dept_2": "1"}
    r = send(client, f"/access/users/{uid}/edit", data)
    assert r.status_code == 303 and r.headers["location"].endswith("saved=details")
    u = fake_db.users[uid]
    assert (u["display_name"], u["role"]) == ("Pat Q", "VP")
    assert u["department_names"] == ["Synthetic Cardiology", "Synthetic Radiology"]
    entry = log_of(fake_db, "user.update")[0]
    assert entry["detail"] == "role Supervisor -> VP" and entry["target_label"] == "pat@example.test"


def test_moving_to_a_role_without_departments_clears_them(fake_db, admin):
    client, _ = admin
    uid = person(fake_db, role="Manager")
    r = send(client, f"/access/users/{uid}/edit", {"display_name": "Pat", "role": "Legal", "dept_1": "1"})
    assert r.status_code == 303
    assert fake_db.users[uid]["department_names"] == []


@pytest.mark.parametrize(
    "data,message",
    [
        ({"display_name": "", "role": "Supervisor", "dept_1": "1"}, "must be 1 to 100"),
        ({"display_name": "x" * 101, "role": "Supervisor", "dept_1": "1"}, "must be 1 to 100"),
        ({"display_name": "Pat", "role": "Boss", "dept_1": "1"}, "Choose a role"),
        ({"display_name": "Pat", "role": "VP"}, "at least one department"),
        ({"display_name": "Pat", "role": "Manager", "dept_1": "1", "dept_2": "1"}, "exactly one"),
    ],
)
def test_bad_edits_change_nothing(fake_db, admin, data, message):
    client, _ = admin
    uid = person(fake_db, display_name="Pat Example")
    r = send(client, f"/access/users/{uid}/edit", data)
    assert r.status_code == 400 and message in r.text
    assert fake_db.users[uid]["display_name"] == "Pat Example"
    assert fake_db.users[uid]["role"] == "Supervisor"
    assert fake_db.audit == []


def test_an_admin_cannot_change_their_own_role(fake_db, admin):
    client, me = admin
    r = send(client, f"/access/users/{me}/edit", {"display_name": "Me", "role": "Legal"})
    assert r.status_code == 400 and "cannot change your own role" in r.text
    assert fake_db.users[me]["role"] == "User Admin"


def test_an_admin_can_still_rename_themselves(fake_db, admin):
    client, me = admin
    r = send(client, f"/access/users/{me}/edit", {"display_name": "Renamed", "role": "User Admin"})
    assert r.status_code == 303 and fake_db.users[me]["display_name"] == "Renamed"


def test_another_user_admin_can_be_moved_to_another_role(fake_db, admin):
    client, _ = admin
    other = person(fake_db, "second@example.test", "User Admin")
    r = send(client, f"/access/users/{other}/edit", {"display_name": "S", "role": "Legal"})
    assert r.status_code == 303 and fake_db.users[other]["role"] == "Legal"


def test_the_last_user_admin_cannot_be_moved_to_another_role(fake_db):
    # Only the database layer can see this case, so make the layer refuse.
    only = person(fake_db, "only@example.test", "User Admin")
    assert fake_db.update_user(only, "Only", "Legal", [], "x@example.test") is False
    assert fake_db.users[only]["role"] == "User Admin"


def test_the_page_says_so_when_the_database_refuses_the_change(fake_db, admin, monkeypatch):
    from db import access_queries

    client, _ = admin
    uid = person(fake_db, role="User Admin")
    monkeypatch.setattr(access_queries, "update_user", lambda *a: False)
    r = send(client, f"/access/users/{uid}/edit", {"display_name": "P", "role": "Legal"})
    assert r.status_code == 409 and "last active User admin" in r.text


@pytest.mark.parametrize("path", ["edit", "deactivate", "permissions", "password", "activate"])
def test_an_unknown_user_is_a_404(fake_db, admin, path):
    client, _ = admin
    assert client.get(f"/access/users/999/{path}").status_code in (404, 405)
    assert send(client, f"/access/users/999/{path}", {"role": "Legal"}).status_code in (404, 405)


def test_a_bad_user_id_is_not_a_server_error(fake_db, admin):
    client, _ = admin
    assert client.get("/access/users/abc/edit").status_code == 422


# --- extra groups on one person --------------------------------------------------


def test_extra_groups_are_chosen_on_the_user_page_and_logged(fake_db, admin):
    client, _ = admin
    uid = person(fake_db)
    gid = fake_db.create_group("Special", "", "x")
    fake_db.set_group_permissions(gid, ["approve"], "x")
    r = send(
        client,
        f"/access/users/{uid}/edit",
        {"display_name": "Pat", "role": "Supervisor", "dept_1": "1", f"group_{gid}": "1"},
    )
    assert r.status_code == 303
    assert uid in fake_db.group_members[gid]
    assert fake_db.granted(uid) == ["approve", "upload", "view"]
    assert log_of(fake_db, "user.update")[0]["detail"] == "groups"
    page = client.get(f"/access/users/{uid}/edit").text
    assert f'id="group_{gid}" name="group_{gid}" value="1" checked' in page


def test_unticking_an_extra_group_takes_its_permissions_away(fake_db, admin):
    client, _ = admin
    uid = person(fake_db)
    gid = fake_db.create_group("Special", "", "x")
    fake_db.set_group_permissions(gid, ["approve"], "x")
    fake_db.group_members[gid].add(uid)
    send(client, f"/access/users/{uid}/edit", {"display_name": "Pat", "role": "Supervisor", "dept_1": "1"})
    assert fake_db.granted(uid) == ["upload", "view"]


def test_a_core_group_cannot_be_added_as_an_extra_group(fake_db, admin):
    client, _ = admin
    uid = person(fake_db)
    manager = next(g for g, v in fake_db.groups.items() if v["name"] == "Manager")
    send(
        client,
        f"/access/users/{uid}/edit",
        {"display_name": "Pat", "role": "Supervisor", "dept_1": "1", f"group_{manager}": "1"},
    )
    assert uid not in fake_db.group_members[manager]
    assert "approve" not in fake_db.granted(uid)


def test_changing_the_role_moves_the_person_to_that_core_group(fake_db, admin):
    client, _ = admin
    uid = person(fake_db)
    send(client, f"/access/users/{uid}/edit", {"display_name": "Pat", "role": "Legal"})
    core = [g["name"] for g in fake_db.get_user(uid)["groups"] if g["is_core"]]
    assert core == ["Legal"] and fake_db.users[uid]["role"] == "Legal"
    assert fake_db.granted(uid) == ["view"] and fake_db.sees_all(uid)


def test_a_given_group_shows_on_the_persons_next_request(fake_db, admin):
    client, _ = admin
    uid = person(fake_db, "pat@example.test")
    fake_db.users[uid]["role"] = "Legal"  # a role that cannot upload on its own
    fake_db._leave_core(uid)
    fake_db._join_core(uid, "Legal")
    gid = fake_db.create_group("Loaders", "", "x")
    fake_db.set_group_permissions(gid, ["upload"], "x")
    pat = new_client()
    fake_db.start_session(uid, "pat-token")
    pat.cookies.set("session", "pat-token")
    assert 'action="/contracts/upload"' not in pat.get("/contracts").text
    send(client, f"/access/groups/{gid}/members", {f"member_{uid}": "1"})
    assert 'action="/contracts/upload"' in pat.get("/contracts").text


# --- reset a password --------------------------------------------------------------


def test_a_reset_password_works_and_the_old_one_does_not(fake_db, admin):
    client, _ = admin
    uid = person(fake_db, "pat@example.test")
    r = send(client, f"/access/users/{uid}/password", {"new_password": PASSWORD_2})
    assert r.status_code == 303 and r.headers["location"].endswith("saved=password")
    assert PASSWORD_2 not in fake_db.users[uid]["password_hash"]
    assert security.verify_password(PASSWORD_2, fake_db.users[uid]["password_hash"])
    assert post(new_client(), "/login", {"email": "pat@example.test", "password": PASSWORD}).status_code == 401
    assert post(new_client(), "/login", {"email": "pat@example.test", "password": PASSWORD_2}).status_code == 303
    assert "password" in log_of(fake_db, "user.password_reset")[0]["action"]


def test_a_reset_signs_the_person_out_everywhere(fake_db, admin):
    client, _ = admin
    uid = person(fake_db)
    fake_db.start_session(uid, "pat-token")
    pat = new_client()
    pat.cookies.set("session", "pat-token")
    assert pat.get("/").status_code == 200
    send(client, f"/access/users/{uid}/password", {"new_password": PASSWORD_2})
    assert pat.get("/").status_code == 303


@pytest.mark.parametrize("bad", ["", "short", "x" * 129])
def test_a_bad_new_password_is_refused(fake_db, admin, bad):
    client, _ = admin
    uid = person(fake_db)
    before = fake_db.users[uid]["password_hash"]
    r = send(client, f"/access/users/{uid}/password", {"new_password": bad})
    assert r.status_code == 400 and "Password must be" in r.text
    assert fake_db.users[uid]["password_hash"] == before


# --- deactivate and reactivate ------------------------------------------------------


def test_the_deactivate_page_asks_first_and_changes_nothing(fake_db, admin):
    client, _ = admin
    uid = person(fake_db, "pat@example.test")
    page = client.get(f"/access/users/{uid}/deactivate").text
    assert "Deactivate user pat@example.test?" in page and "Yes, deactivate" in page
    assert fake_db.users[uid]["is_active"] is True


def test_deactivating_blocks_login_and_ends_open_sessions(fake_db, admin):
    client, _ = admin
    uid = person(fake_db, "pat@example.test")
    fake_db.start_session(uid, "pat-token")
    pat = new_client()
    pat.cookies.set("session", "pat-token")
    assert pat.get("/").status_code == 200
    r = send(client, f"/access/users/{uid}/deactivate")
    assert r.status_code == 303 and r.headers["location"] == "/access/users?saved=deactivated"
    assert fake_db.users[uid]["is_active"] is False
    assert pat.get("/").status_code == 303  # signed out on the next click
    r = post(new_client(), "/login", {"email": "pat@example.test", "password": PASSWORD})
    assert r.status_code == 403 and "not active" in r.text
    assert log_of(fake_db, "user.deactivate")[0]["target_label"] == "pat@example.test"


def test_a_deactivated_user_is_kept_not_deleted(fake_db, admin):
    client, _ = admin
    uid = person(fake_db, "pat@example.test", display_name="Pat Example")
    send(client, f"/access/users/{uid}/deactivate")
    assert uid in fake_db.users and fake_db.users[uid]["display_name"] == "Pat Example"
    assert "pat@example.test" in client.get("/access/users?show=inactive").text


def test_there_is_no_way_to_delete_a_user(fake_db, admin):
    client, _ = admin
    uid = person(fake_db)
    assert send(client, f"/access/users/{uid}/delete").status_code in (404, 405)
    assert client.delete(f"/access/users/{uid}").status_code in (404, 405)
    assert uid in fake_db.users


def test_reactivating_lets_the_person_log_in_again(fake_db, admin):
    client, _ = admin
    uid = person(fake_db, "pat@example.test", active=False)
    r = send(client, f"/access/users/{uid}/activate")
    assert r.status_code == 303 and r.headers["location"].endswith("saved=activated")
    assert fake_db.users[uid]["is_active"] is True
    assert post(new_client(), "/login", {"email": "pat@example.test", "password": PASSWORD}).status_code == 303
    assert log_of(fake_db, "user.activate")


def test_an_admin_cannot_deactivate_themselves(fake_db, admin):
    client, me = admin
    assert "cannot deactivate your own account" in client.get(f"/access/users/{me}/deactivate").text
    r = send(client, f"/access/users/{me}/deactivate")
    assert r.status_code == 400 and fake_db.users[me]["is_active"] is True
    assert "Deactivate</a>" not in client.get("/access/users").text.split("admin@example.test")[1].split("</tr>")[0]


def test_the_last_active_user_admin_cannot_be_deactivated(fake_db):
    only = person(fake_db, "only@example.test", "User Admin")
    assert fake_db.set_user_active(only, False, "x@example.test") is False
    assert fake_db.users[only]["is_active"] is True


def test_the_page_says_so_when_the_last_admin_would_be_deactivated(fake_db, admin, monkeypatch):
    from db import access_queries

    client, _ = admin
    uid = person(fake_db, "second@example.test", "User Admin")
    monkeypatch.setattr(access_queries, "set_user_active", lambda *a: False)
    r = send(client, f"/access/users/{uid}/deactivate")
    assert r.status_code == 409 and "last active User admin" in r.text
    assert fake_db.users[uid]["is_active"] is True


def test_one_admin_can_deactivate_another_while_one_stays(fake_db, admin):
    client, _ = admin
    other = person(fake_db, "second@example.test", "User Admin")
    assert send(client, f"/access/users/{other}/deactivate").status_code == 303
    assert fake_db.users[other]["is_active"] is False


def test_deactivating_twice_is_harmless(fake_db, admin):
    client, _ = admin
    uid = person(fake_db)
    send(client, f"/access/users/{uid}/deactivate")
    r = send(client, f"/access/users/{uid}/deactivate")
    assert r.status_code == 303 and len(log_of(fake_db, "user.deactivate")) == 1


def test_the_edit_page_offers_the_right_button_for_each_state(fake_db, admin):
    client, _ = admin
    live = person(fake_db, "live@example.test")
    gone = person(fake_db, "gone@example.test", active=False)
    assert "Deactivate this user" in client.get(f"/access/users/{live}/edit").text
    page = client.get(f"/access/users/{gone}/edit").text
    assert "Reactivate this user" in page and "Deactivate this user" not in page


# --- adding a user is logged ---------------------------------------------------------------


def test_adding_a_user_logs_who_did_it(fake_db, admin):
    client, _ = admin
    r = send(client, "/access/users/new", new_user_form(email="old.way@example.test"))
    assert r.status_code == 303
    assert log_of(fake_db, "user.create")[0]["target_label"] == "old.way@example.test"


def test_the_users_page_has_no_link_to_the_removed_sign_up_pages(fake_db, admin):
    client, _ = admin
    page = client.get("/access/users").text
    assert "/approvals" not in page and "sign-up" not in page.lower()
