"""SQL for adding a contract from an uploaded PDF."""

from db.connection import get_connection
from db.queries import contract_exists_by_pdf_path, upload_contract

# The only role that may upload a contract.
UPLOAD_ROLE = "Contract Admin"


def may_upload(user: dict | None) -> bool:
    return bool(user) and user.get("role") == UPLOAD_ROLE


def pdf_in_use(pdf_path: str) -> bool:
    with get_connection() as conn:
        return contract_exists_by_pdf_path(conn.cursor(), pdf_path)


def add_contract(
    user: dict | None, department_id: int, values: dict, pdf_path: str
) -> int | None:
    """Add an uploaded contract as a Draft. Returns its id, or None if that file is
    already on a contract. pdf_path is built by the server, never taken from a form."""
    if not may_upload(user):
        raise PermissionError("Only a Contract admin may upload a contract here.")
    if pdf_in_use(pdf_path):
        return None
    details = {name: value for name, value in values.items() if name != "title"}
    details["pdf_path"] = pdf_path
    return upload_contract(user, values["title"], department_id, details)
