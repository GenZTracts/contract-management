"""Remembers the departments ticked on the dashboard, so they are still ticked when
the user comes back from the Contracts list (or any other page).

The choice is kept in a browser cookie. It only holds department names, it is tied to
the signed-in user, and it can only ever narrow what that user is allowed to see.
"""

from urllib.parse import parse_qs, urlencode

from fastapi import Request

from app.templating import cookie_secure

COOKIE = "dashboard_departments"


def asked(request: Request, user: dict) -> tuple[list[str], bool]:
    """(departments to show, whether this request is a new choice to remember).

    A request from the filter (Apply or Show all), or one that names departments, is a
    new choice. A plain visit to the dashboard gets the remembered one.
    """
    query = request.query_params
    names = [n.strip()[:100] for n in query.getlist("department")]
    if names or "apply" in query:
        return names, True
    saved = parse_qs(request.cookies.get(COOKIE, ""))
    if saved.get("u") != [str(user.get("user_id"))]:
        return [], False  # nothing saved, or saved by someone else on this computer
    return saved.get("d", []), False


def remember(response, user: dict, selected: list[str]) -> None:
    """Keep the choice (or forget it when every department is showing)."""
    if not selected:
        response.delete_cookie(COOKIE, path="/")
        return
    response.set_cookie(
        COOKIE,
        urlencode({"u": user.get("user_id"), "d": selected}, doseq=True),
        httponly=True,
        samesite="lax",
        secure=cookie_secure(),
        path="/",
    )
