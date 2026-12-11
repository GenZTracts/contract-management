"""SQL for attaching an uploaded PDF to a contract.

The history and visibility helpers are the ones the detail page already uses, so a
contract outside a person's scope looks like one that does not exist.
"""

from datetime import date
from decimal import Decimal

from db import contracts as store
from db.connection import get_connection
from db.queries import (
    can,
    contract_exists_by_pdf_path,
    department_ids,
    upload_contract,
    visibility_clause,
)


def may_upload(user: dict | None) -> bool:
    """May add a new contract: Supervisor, Manager, VP, Contract admin, or a grant."""
    return can(user, "upload")


def may_replace(user: dict | None) -> bool:
    """May replace the file on an existing contract. That changes its vendor, dates and
    value, so it takes the right to edit as well as to upload."""
    return can(user, "upload") and can(user, "edit")


def upload_departments(user: dict, departments: list[dict]) -> list[dict]:
    """The departments this person may add a contract to: any for a Contract admin,
    their own for everyone else."""
    if user.get("role") == "Contract Admin":
        return departments
    own = set(department_ids(user))
    return [d for d in departments if d["department_id"] in own]


def pdf_in_use(pdf_path: str) -> bool:
    with get_connection() as conn:
        return contract_exists_by_pdf_path(conn.cursor(), pdf_path)


def attach_pdf(
    user: dict | None,
    contract_id: int,
    version: int,
    pdf_path: str,
    vendor: str,
    start_date: date,
    end_date: date,
    value: Decimal,
) -> str:
    """Put a PDF and its vendor, dates and value on a contract.

    Returns "updated", "duplicate" (that file is already on a contract), "stale" (the
    contract changed after the form was opened) or "missing". The contract goes back to
    Draft, and every change is written to the history in the same transaction.
    pdf_path is built by the server, never taken from a form.
    """
    if not may_replace(user):
        raise PermissionError("You may not replace the file on a contract.")
    visible, params = visibility_clause(user)
    new = {
        "pdf_path": pdf_path,
        "vendor": vendor,
        "start_date": start_date,
        "end_date": end_date,
        "value": value,
    }
    with get_connection() as conn:
        cursor = conn.cursor()
        row = store._find(cursor, user, contract_id)
        if row is None:
            return "missing"
        if contract_exists_by_pdf_path(cursor, pdf_path):
            return "duplicate"
        if row.version != version:
            return "stale"
        changes = []
        for field, value_ in new.items():
            before = store._as_text(field, getattr(row, field))
            after = store._as_text(field, value_)
            if before != after:
                changes.append((field, before, after))
        if row.status != "Draft":
            changes.append(("status", row.status, "Draft"))
        sql = (
            "UPDATE contracts SET pdf_path = ?, vendor = ?, start_date = ?, end_date = ?, "
            "value = ?, status = 'Draft', version = version + 1, updated_at = ? "
            "WHERE contract_id = ? AND version = ? "
            "AND contract_id IN (SELECT c.contract_id FROM contracts AS c "
            f"WHERE {visible})"
        )  # noqa: S608 - visible is a fixed fragment
        cursor.execute(sql, *new.values(), store._now(), contract_id, version, *params)
        if cursor.rowcount == 0:
            return "stale"
        store._record(cursor, contract_id, user["user_id"], changes)
    return "updated"


def add_contract(
    user: dict | None, department_id: int, values: dict, pdf_path: str
) -> int | None:
    """Add an uploaded contract as a Draft. Returns its id, or None if that file is
    already on a contract. pdf_path is built by the server, never taken from a form."""
    if not may_upload(user):
        raise PermissionError("You may not upload contracts.")
    if pdf_in_use(pdf_path):
        return None
    details = {name: value for name, value in values.items() if name != "title"}
    details["pdf_path"] = pdf_path
    return upload_contract(user, values["title"], department_id, details)
