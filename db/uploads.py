"""SQL for adding a contract from an uploaded PDF."""

import pyodbc

from db.connection import get_connection
from db.queries import (
    can,
    contract_exists_by_file_hash,
    contract_exists_by_pdf_path,
    department_ids,
    upload_contract,
)


def may_upload(user: dict | None) -> bool:
    """May add a new contract: one of the person's groups gives "upload"."""
    return can(user, "upload")


def upload_departments(user: dict, departments: list[dict]) -> list[dict]:
    """The departments this person may add a contract to: any for someone whose
    groups give all departments, their own for everyone else."""
    if user.get("all_departments"):
        return departments
    own = set(department_ids(user))
    return [d for d in departments if d["department_id"] in own]


def department_for(user: dict, departments: list[dict], name: str | None) -> str:
    """The id (as text, for the form) of the department a contract names, but only if
    this person may add to it. "" when the name is missing, unknown or not theirs."""
    wanted = (name or "").strip().casefold()
    for d in upload_departments(user, departments):
        if wanted and d["name"].casefold() == wanted:
            return str(d["department_id"])
    return ""


def file_in_use(file_hash: str) -> bool:
    """True if a contract already has a file with this SHA-256."""
    with get_connection() as conn:
        return contract_exists_by_file_hash(conn.cursor(), file_hash)


def pdf_in_use(pdf_path: str) -> bool:
    with get_connection() as conn:
        return contract_exists_by_pdf_path(conn.cursor(), pdf_path)


def add_contract(
    user: dict | None,
    department_id: int,
    values: dict,
    pdf_path: str,
    file_hash: str,
) -> int | None:
    """Add an uploaded contract as a Draft. Returns its id, or None if that file is
    already on a contract (found by its SHA-256, never by its name). pdf_path is built
    by the server, never taken from a form."""
    if not may_upload(user):
        raise PermissionError("You may not upload contracts.")
    if file_in_use(file_hash) or pdf_in_use(pdf_path):
        return None
    details = {name: value for name, value in values.items() if name != "title"}
    details["pdf_path"] = pdf_path
    details["file_hash"] = file_hash
    try:
        return upload_contract(user, values["title"], department_id, details)
    except pyodbc.IntegrityError:  # two uploads of the same file at the same moment
        return None
