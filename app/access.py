"""The "User and Groups" tab: users, permissions, groups and activity.

Only a User admin may open any of it. Nobody is ever deleted: a user or a group is
made "not active" and can be turned back on. Plain HTML forms, no JavaScript, and
every POST checks a CSRF token (read_form).
"""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from app import security
from app.auth import (
    DEPARTMENT_ROLES,
    MAX_PASSWORD,
    MIN_PASSWORD,
    ROLE_LABELS,
    _text,
    check_new_user,
    current_user,
    read_form,
    role_department_error,
)
from app.templating import render
from db import access_queries as xq
from db import auth_queries as aq
from db.queries import ACTIONS, CONTRACT_ADMIN_APPROVES, PERMISSIONS

router = APIRouter(prefix="/access")

SECTIONS = (
    ("users", "Users"),
    ("permissions", "Permissions"),
    ("groups", "Groups"),
    ("activity", "Activity"),
)
# What each role sees. Written once here, shown on the Permissions section.
ROLE_SCOPE = {
    "Supervisor": "Contracts they uploaded",
    "Manager": "Their department",
    "VP": "Their departments",
    "Contract Admin": "Every contract",
    "User Admin": "No contracts",
    "Legal": "Every contract",
    "Finance": "Every contract",
}
MAX_NAME = 100
MAX_DESCRIPTION = 500
SAVED_MESSAGES = {
    "details": "Saved.",
    "permissions": "Permissions saved.",
    "password": "Password changed. The person has been signed out everywhere.",
    "members": "Members saved.",
    "created": "Created.",
    "activated": "Turned back on.",
    "deactivated": "Deactivated.",
}


def _admin(request: Request):
    """(user, None) for a User admin, else (None, a response to return)."""
    user = current_user(request)
    if user is None:
        return None, RedirectResponse("/login", status_code=303)
    if user["role"] != "User Admin":
        raise HTTPException(status_code=403)
    return user, None


def _page(request, user, template, section, context=None, status_code=200):
    ctx = {"section": section, "sections": SECTIONS, "actions": ACTIONS}
    ctx.update(context or {})
    response = render(request, template, ctx, user=user, status_code=status_code)
    response.headers["Cache-Control"] = "no-store"
    return response


def _saved(request: Request) -> str:
    return SAVED_MESSAGES.get(request.query_params.get("saved", ""), "")


def _ticked(form: dict, prefix: str, allowed) -> list:
    return [a for a in allowed if f"{prefix}{a}" in form]


def _department_ids(form: dict) -> list[int]:
    return [
        d["department_id"]
        for d in aq.list_departments()
        if f"dept_{d['department_id']}" in form
    ]


def _fixed_name(form: dict, field: str, label: str, errors: list, limit: int) -> str:
    value = _text(form, field)
    if not 1 <= len(value) <= limit:
        errors.append(f"{label} must be 1 to {limit} characters long.")
    return value


@router.get("")
def index():
    return RedirectResponse("/access/users", status_code=303)


# --- Users -------------------------------------------------------------------


@router.get("/users")
def users(request: Request):
    user, early = _admin(request)
    if early:
        return early
    show = request.query_params.get("show", "all")
    people = xq.list_users()
    if show == "active":
        people = [p for p in people if p["is_active"]]
    elif show == "inactive":
        people = [p for p in people if not p["is_active"]]
    else:
        show = "all"
    return _page(
        request,
        user,
        "access_users.html",
        "users",
        {"people": people, "show": show, "saved": _saved(request)},
    )


def _new_user_page(request, user, form=None, errors=None, status_code=200):
    return _page(
        request,
        user,
        "access_user_new.html",
        "users",
        {
            "departments": aq.list_departments(),
            "form": form or {},
            "errors": errors,
        },
        status_code,
    )


@router.get("/users/new")
def new_user_form(request: Request):
    user, early = _admin(request)
    if early:
        return early
    return _new_user_page(request, user)


@router.post("/users/new")
async def new_user(request: Request):
    user, early = _admin(request)
    if early:
        return early
    form = await read_form(request)
    email = form.get("email", "").strip().lower()
    password = form.get("password", "")
    role = form.get("role", "")
    chosen = _department_ids(form)
    errors = check_new_user(email, password, role, chosen)
    if errors:
        return _new_user_page(request, user, form, errors, 400)
    if role not in DEPARTMENT_ROLES:
        chosen = []
    if not aq.create_user(
        email,
        role,
        chosen,
        security.hash_password(password),
        first_name=_text(form, "first_name") or None,
        middle_name=_text(form, "middle_name") or None,
        last_name=_text(form, "last_name") or None,
        acted_by=user["email"],
    ):
        return _new_user_page(
            request,
            user,
            form,
            ["That email already has an account or a request."],
            409,
        )
    return RedirectResponse("/access/users?saved=created", status_code=303)


def _target_user(user_id: int) -> dict:
    target = xq.get_user(user_id)
    if target is None:
        raise HTTPException(status_code=404)
    return target


def _edit_page(request, user, target, form=None, errors=None, status_code=200):
    return _page(
        request,
        user,
        "access_user_edit.html",
        "users",
        {
            "target": target,
            "form": form,
            "errors": errors,
            "saved": _saved(request),
            "departments": aq.list_departments(),
            "is_self": target["user_id"] == user["user_id"],
        },
        status_code,
    )


@router.get("/users/{user_id}/edit")
def edit_user_form(request: Request, user_id: int):
    user, early = _admin(request)
    if early:
        return early
    return _edit_page(request, user, _target_user(user_id))


@router.post("/users/{user_id}/edit")
async def edit_user(request: Request, user_id: int):
    user, early = _admin(request)
    if early:
        return early
    target = _target_user(user_id)
    form = await read_form(request)
    errors = []
    name = _fixed_name(form, "display_name", "The name", errors, MAX_NAME)
    role = form.get("role", "")
    chosen = _department_ids(form)
    problem = role_department_error(role, chosen)
    if problem:
        errors.append(problem)
    if target["user_id"] == user["user_id"] and role != target["role"]:
        errors.append("You cannot change your own role. Ask another User admin.")
    if errors:
        return _edit_page(request, user, target, form, errors, 400)
    if role not in DEPARTMENT_ROLES:
        chosen = []
    if not xq.update_user(user_id, name, role, chosen, user["email"]):
        return _edit_page(
            request,
            user,
            target,
            form,
            ["Not saved. The last active User admin cannot be changed to another role."],
            409,
        )
    return RedirectResponse(f"/access/users/{user_id}/edit?saved=details", status_code=303)


@router.post("/users/{user_id}/permissions")
async def edit_user_permissions(request: Request, user_id: int):
    user, early = _admin(request)
    if early:
        return early
    _target_user(user_id)
    form = await read_form(request)
    xq.set_user_permissions(user_id, _ticked(form, "perm_", ACTIONS), user["email"])
    return RedirectResponse(
        f"/access/users/{user_id}/edit?saved=permissions", status_code=303
    )


@router.post("/users/{user_id}/password")
async def reset_password(request: Request, user_id: int):
    user, early = _admin(request)
    if early:
        return early
    target = _target_user(user_id)
    form = await read_form(request)
    password = form.get("new_password", "")
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        return _edit_page(
            request,
            user,
            target,
            None,
            [f"Password must be {MIN_PASSWORD} to {MAX_PASSWORD} characters long."],
            400,
        )
    xq.set_user_password(user_id, security.hash_password(password), user["email"])
    return RedirectResponse(
        f"/access/users/{user_id}/edit?saved=password", status_code=303
    )


def _cannot_deactivate(user: dict, target: dict) -> str | None:
    if target["user_id"] == user["user_id"]:
        return "You cannot deactivate your own account."
    return None


@router.get("/users/{user_id}/deactivate")
def deactivate_user_form(request: Request, user_id: int):
    user, early = _admin(request)
    if early:
        return early
    target = _target_user(user_id)
    return _page(
        request,
        user,
        "access_confirm.html",
        "users",
        {
            "what": "user",
            "name": target["email"],
            "action": f"/access/users/{user_id}/deactivate",
            "back": f"/access/users/{user_id}/edit",
            "problem": _cannot_deactivate(user, target),
            "consequences": [
                "They can no longer log in, and anyone signed in is signed out now.",
                "Their account and the contracts they uploaded stay in the system.",
                "You can turn the account back on at any time.",
            ],
        },
    )


@router.post("/users/{user_id}/deactivate")
async def deactivate_user(request: Request, user_id: int):
    user, early = _admin(request)
    if early:
        return early
    target = _target_user(user_id)
    await read_form(request)
    problem = _cannot_deactivate(user, target)
    if problem:
        return _edit_page(request, user, target, None, [problem], 400)
    if not target["is_active"]:
        return RedirectResponse(f"/access/users/{user_id}/edit", status_code=303)
    if not xq.set_user_active(user_id, False, user["email"]):
        return _edit_page(
            request,
            user,
            target,
            None,
            ["Not deactivated. The last active User admin cannot be deactivated."],
            409,
        )
    return RedirectResponse("/access/users?saved=deactivated", status_code=303)


@router.post("/users/{user_id}/activate")
async def activate_user(request: Request, user_id: int):
    user, early = _admin(request)
    if early:
        return early
    _target_user(user_id)
    await read_form(request)
    xq.set_user_active(user_id, True, user["email"])
    return RedirectResponse("/access/users?saved=activated", status_code=303)


# --- Permissions ---------------------------------------------------------------


def _role_rows() -> list[dict]:
    rows = []
    for role, label in ROLE_LABELS.items():
        allowed = PERMISSIONS.get(role, frozenset())
        rows.append(
            {
                "label": label,
                "scope": ROLE_SCOPE[role],
                "actions": {a: a in allowed for a in ACTIONS},
                "approve_note": (
                    f"{CONTRACT_ADMIN_APPROVES[0]} only"
                    if role == "Contract Admin"
                    else ""
                ),
                "manages_users": role == "User Admin",
            }
        )
    return rows


def permission_sources(person: dict, groups: list[dict]) -> dict[str, list[str]]:
    """For each action, where this person's right to do it comes from.

    A right can come from their role, from a permission given to them, or from an
    active group they belong to. An empty list means they may not.
    """
    by_id = {g["group_id"]: g for g in groups}
    found = {}
    for action in ACTIONS:
        sources = []
        if action in PERMISSIONS.get(person["role"], ()):
            sources.append("Role")
        if action in person.get("direct_permissions", ()):
            sources.append("Given to them")
        for g in person.get("groups", ()):
            full = by_id.get(g["group_id"])
            if full and full["is_active"] and action in full["permissions"]:
                sources.append(f"Group: {full['name']}")
        found[action] = sources
    return found


@router.get("/permissions")
def permissions(request: Request):
    user, early = _admin(request)
    if early:
        return early
    groups = xq.list_groups()
    people = [p for p in xq.list_users() if p["is_active"]]
    return _page(
        request,
        user,
        "access_permissions.html",
        "permissions",
        {
            "role_rows": _role_rows(),
            "groups": groups,
            "people": [(p, permission_sources(p, groups)) for p in people],
        },
    )


# --- Groups ----------------------------------------------------------------------


def _groups_page(request, user, form=None, errors=None, status_code=200):
    return _page(
        request,
        user,
        "access_groups.html",
        "groups",
        {
            "groups": xq.list_groups(),
            "form": form or {},
            "errors": errors,
            "saved": _saved(request),
        },
        status_code,
    )


@router.get("/groups")
def groups(request: Request):
    user, early = _admin(request)
    if early:
        return early
    return _groups_page(request, user)


def _group_fields(form: dict, errors: list) -> tuple[str, str]:
    name = _fixed_name(form, "name", "The name", errors, MAX_NAME)
    description = _text(form, "description")
    if len(description) > MAX_DESCRIPTION:
        errors.append(f"The description can be up to {MAX_DESCRIPTION} characters.")
    return name, description


@router.post("/groups")
async def create_group(request: Request):
    user, early = _admin(request)
    if early:
        return early
    form = await read_form(request)
    errors = []
    name, description = _group_fields(form, errors)
    if errors:
        return _groups_page(request, user, form, errors, 400)
    group_id = xq.create_group(name, description, user["email"])
    if group_id is None:
        return _groups_page(
            request, user, form, ["A group with that name already exists."], 409
        )
    return RedirectResponse(f"/access/groups/{group_id}?saved=created", status_code=303)


def _target_group(group_id: int) -> dict:
    group = xq.get_group(group_id)
    if group is None:
        raise HTTPException(status_code=404)
    return group


def _group_page(request, user, group, form=None, errors=None, status_code=200):
    return _page(
        request,
        user,
        "access_group.html",
        "groups",
        {
            "group": group,
            "form": form,
            "errors": errors,
            "saved": _saved(request),
            "everyone": xq.list_users(),
            "member_ids": {m["user_id"] for m in group["members"]},
        },
        status_code,
    )


@router.get("/groups/{group_id}")
def group_page(request: Request, group_id: int):
    user, early = _admin(request)
    if early:
        return early
    return _group_page(request, user, _target_group(group_id))


@router.post("/groups/{group_id}/details")
async def edit_group(request: Request, group_id: int):
    user, early = _admin(request)
    if early:
        return early
    group = _target_group(group_id)
    form = await read_form(request)
    errors = []
    name, description = _group_fields(form, errors)
    if errors:
        return _group_page(request, user, group, form, errors, 400)
    if not xq.update_group(group_id, name, description, user["email"]):
        return _group_page(
            request, user, group, form, ["A group with that name already exists."], 409
        )
    return RedirectResponse(f"/access/groups/{group_id}?saved=details", status_code=303)


@router.post("/groups/{group_id}/members")
async def edit_group_members(request: Request, group_id: int):
    user, early = _admin(request)
    if early:
        return early
    _target_group(group_id)
    form = await read_form(request)
    chosen = [
        p["user_id"] for p in xq.list_users() if f"member_{p['user_id']}" in form
    ]
    xq.set_group_members(group_id, chosen, user["email"])
    return RedirectResponse(f"/access/groups/{group_id}?saved=members", status_code=303)


@router.post("/groups/{group_id}/permissions")
async def edit_group_permissions(request: Request, group_id: int):
    user, early = _admin(request)
    if early:
        return early
    _target_group(group_id)
    form = await read_form(request)
    xq.set_group_permissions(group_id, _ticked(form, "perm_", ACTIONS), user["email"])
    return RedirectResponse(
        f"/access/groups/{group_id}?saved=permissions", status_code=303
    )


@router.get("/groups/{group_id}/deactivate")
def deactivate_group_form(request: Request, group_id: int):
    user, early = _admin(request)
    if early:
        return early
    group = _target_group(group_id)
    return _page(
        request,
        user,
        "access_confirm.html",
        "groups",
        {
            "what": "group",
            "name": group["name"],
            "action": f"/access/groups/{group_id}/deactivate",
            "back": f"/access/groups/{group_id}",
            "problem": None,
            "consequences": [
                "The group stops giving its members any permissions.",
                "Its members and permissions are kept.",
                "You can turn the group back on at any time.",
            ],
        },
    )


@router.post("/groups/{group_id}/deactivate")
async def deactivate_group(request: Request, group_id: int):
    user, early = _admin(request)
    if early:
        return early
    _target_group(group_id)
    await read_form(request)
    xq.set_group_active(group_id, False, user["email"])
    return RedirectResponse("/access/groups?saved=deactivated", status_code=303)


@router.post("/groups/{group_id}/activate")
async def activate_group(request: Request, group_id: int):
    user, early = _admin(request)
    if early:
        return early
    _target_group(group_id)
    await read_form(request)
    xq.set_group_active(group_id, True, user["email"])
    return RedirectResponse("/access/groups?saved=activated", status_code=303)


# --- Activity ---------------------------------------------------------------------


@router.get("/activity")
def activity(request: Request):
    user, early = _admin(request)
    if early:
        return early
    return _page(
        request,
        user,
        "access_activity.html",
        "activity",
        {"entries": xq.list_audit(200)},
    )
