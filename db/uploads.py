"""SQL for adding a contract from an uploaded PDF."""

from db.connection import get_connection
from db.queries import can, contract_exists_by_pdf_path, department_ids, upload_contract


def may_upload(user: dict | None) -> bool:
    """May add a new contract: Supervisor, Manager, VP, Contract admin, or a grant."""
    return can(user, "upload")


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
