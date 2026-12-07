"""Correcting an approved contract (typos and mistakes).

Admin only (queries.can_edit_contract). Amendments and renewals do not come through
here. The department and the PDF cannot be changed. Every change is written to
contract_changes in the same transaction as the update, and the form carries the
contract's version so a stale form cannot overwrite someone else's edit.
"""

import logging
from datetime import date
from decimal import Decimal

import pyodbc
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from app.auth import current_user
from app.extraction import CONTRACT_TYPES
from app.uploads import FIELD_LABELS, parse_review_form
from app.web import templates
from db import queries

log = logging.getLogger(__name__)
router = APIRouter()
DB_ERRORS = (pyodbc.Error, RuntimeError)
CANNOT_EDIT = "Only an Admin can edit a contract."


def _unavailable(request: Request):
    return templates.TemplateResponse(
        request, "error.html",
        {"heading": "Unavailable", "message": "The database is unavailable. Try again shortly."},
        status_code=503,
    )


def _form_values(contract: dict) -> dict:
    """The contract's fields as form strings."""
    out = {}
    for name in queries.EDIT_FIELDS:
        v = contract.get(name)
        if v is None:
            out[name] = ""
        elif name == "auto_renew":
            out[name] = "yes" if v else "no"
        elif isinstance(v, date):
            out[name] = v.isoformat()
        elif isinstance(v, Decimal):
            out[name] = f"{v:.2f}"
        else:
            out[name] = str(v)
    return out


def _load(user: dict, contract_id: int) -> dict:
    """The contract for an edit: 404 if it is missing or not visible, 403 if not an Admin."""
    contract = queries.get_contract(user, contract_id)
    if contract is None:
        raise HTTPException(status_code=404)
    if not queries.can_edit_contract(user):
        raise HTTPException(status_code=403, detail=CANNOT_EDIT)
    return contract


def _page(request, contract, *, values=None, errors=None, message=None, version=None, status=200):
    return templates.TemplateResponse(
        request,
        "contract_edit.html",
        {
            "contract": contract,
            "values": values or _form_values(contract),
            "errors": errors or {},
            "message": message,
            "version": contract["version"] if version is None else version,
            "contract_types": CONTRACT_TYPES,
            "labels": FIELD_LABELS,
        },
        status_code=status,
    )


@router.get("/contracts/{contract_id}/edit")
def edit_form(request: Request, contract_id: int, user: dict = Depends(current_user)):
    try:
        contract = _load(user, contract_id)
    except DB_ERRORS:
        log.exception("Could not load contract %s for editing", contract_id)
        return _unavailable(request)
    return _page(request, contract)


@router.post("/contracts/{contract_id}/edit")
async def edit_save(request: Request, contract_id: int, user: dict = Depends(current_user)):
    form = await request.form()
    try:
        contract = _load(user, contract_id)
        # The department cannot be changed here: it is always the contract's own.
        own_department = [{"department_id": contract["department_id"]}]
        fields, _, errors = parse_review_form(
            {**dict(form), "department_id": str(contract["department_id"])}, own_department, strict=True
        )
        raw_version = str(form.get("version", ""))
        if not raw_version.isdigit():
            raise HTTPException(status_code=400, detail="The form is incomplete. Reload and try again.")
        version = int(raw_version)
        if errors:
            return _page(
                request, contract, values=dict(form), errors=errors, version=version,
                message="Fix the fields marked below, then save again.", status=400,
            )
        changes = queries.update_contract(user, contract_id, version, fields)
    except DB_ERRORS:
        log.exception("Could not save contract %s", contract_id)
        return _unavailable(request)
    if changes is None:
        return _page(
            request, contract, status=409,
            message="This contract was changed by someone else while you were editing. "
            "Their changes are shown below; make your correction again if it is still needed.",
        )
    log.info("Contract %s edited by user %s: %s", contract_id, user["user_id"], [c["field"] for c in changes])
    return RedirectResponse(f"/contracts/{contract_id}?saved={len(changes)}", status_code=303)
