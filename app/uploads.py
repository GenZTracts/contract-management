"""Upload a contract PDF, review the fields read from it, then approve or reject it.

Flow: upload -> extraction runs in the background (status Processing) -> Needs review
-> a reviewer corrects the fields -> Approve (a contracts row is created) or Reject.

Who may do what is decided in db/queries.py (can_upload, can_edit_upload, can_review);
every query is scoped by visibility_condition, so another department's upload gives
the same 404 as a missing one. No JavaScript: the Processing page reloads itself
with a meta refresh, and the PDF is shown in an iframe.
"""

import hashlib
import json
import logging
import re
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath, PureWindowsPath

import pyodbc
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from starlette.datastructures import UploadFile

from app.auth import current_user
from app.extraction import CONTRACT_TYPES, ExtractionError, extract_pdf
from app.web import pdf_base_dir, safe_pdf_path, templates
from db import queries

log = logging.getLogger(__name__)
router = APIRouter()

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
UPLOAD_SUBDIR = "uploads"
MAX_VALUE = Decimal("9999999999.99")  # DECIMAL(12, 2)
MAX_NOTICE_DAYS = 3650
STATUS_SLUGS = {
    "needs-review": "Needs review",
    "processing": "Processing",
    "failed": "Failed",
    "approved": "Approved",
    "rejected": "Rejected",
}
# Old links keep working: every slug here is accepted by /uploads?status=...
STATUS_GROUPS = {
    "problems": ("Processing", "Failed"),
}
# The filter row: one entry per pill, in order. "approval" is special (see _filters).
FILTER_PILLS = (
    ("approval", "Waiting for approval"),
    ("approved", "Approved"),
    ("rejected", "Rejected"),
    ("problems", "Problems"),
)
FIELD_LABELS = {
    "counterparty": "Counterparty",
    "contract_type": "Contract type",
    "services": "Services",
    "start_date": "Start date",
    "end_date": "End date",
    "auto_renew": "Auto renews",
    "notice_period_days": "Notice period (days)",
    "value": "Value (USD)",
    "title": "Title",
    "department_id": "Department",
}
DB_ERRORS = (pyodbc.Error, RuntimeError)
CANNOT_REVIEW = (
    "You cannot approve or reject this upload. Approvers are Admin, Legal and the "
    "department's Department Head, and nobody approves their own upload."
)


def _unavailable(request: Request):
    return templates.TemplateResponse(
        request,
        "error.html",
        {"heading": "Unavailable", "message": "The database is unavailable. Try again shortly."},
        status_code=503,
    )


# --- Background extraction ---------------------------------------------------------


def process_upload(upload_id: int) -> None:
    """Read the upload's PDF, find its fields and store them. Runs after the response.

    Never raises: any failure marks the upload Failed with a message for the user.
    """
    try:
        stored = queries.get_upload_path_for_processing(upload_id)
        if stored is None:
            return  # already processed, or retried by someone else
        path = safe_pdf_path(stored)
        if path is None:
            queries.mark_upload_failed(upload_id, "The uploaded file is missing on the server.")
            return
        result = extract_pdf(path, queries.list_all_department_names())
        values = result.values()
        warnings = result.fields.warnings
        for name, limit in (("title", 200), ("counterparty", 200), ("services", 500)):
            if values.get(name) and len(values[name]) > limit:
                values[name] = values[name][:limit]
        if values.get("value") is not None and values["value"] > MAX_VALUE:
            values["value"] = None
            warnings.append("The value found is too large to store. Enter it by hand.")
        queries.save_extraction(
            upload_id,
            method=result.method,
            page_count=result.page_count,
            text=result.text,
            details_json=result.details_json(),
            fields=values,
        )
    except ExtractionError as exc:
        _mark_failed(upload_id, str(exc))
    except Exception:
        log.exception("Extraction failed for upload %s", upload_id)
        _mark_failed(upload_id, "The PDF could not be processed. Try again, or contact support.")


def _mark_failed(upload_id: int, message: str) -> None:
    try:
        queries.mark_upload_failed(upload_id, message)
    except DB_ERRORS:
        log.exception("Could not mark upload %s as failed", upload_id)


# --- Form parsing -------------------------------------------------------------------


def _text(form, name: str, limit: int) -> tuple[str | None, str | None]:
    value = " ".join(str(form.get(name, "")).split())
    if not value:
        return None, None
    if len(value) > limit:
        return value, f"Use at most {limit} characters."
    return value, None


def _parse_date(raw: str) -> date | None:
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        return None


def parse_review_form(form, departments: list[dict], strict: bool) -> tuple[dict, int | None, dict]:
    """(fields, department_id, errors). strict=True is for Approve: every required field."""
    fields, errors = {}, {}

    for name, limit in (("counterparty", 200), ("services", 500), ("title", 200)):
        fields[name], err = _text(form, name, limit)
        if err:
            errors[name] = err

    ctype = str(form.get("contract_type", "")).strip()
    if ctype and ctype not in CONTRACT_TYPES:
        errors["contract_type"] = "Choose a type from the list."
    fields["contract_type"] = ctype or None

    for name in ("start_date", "end_date"):
        raw = str(form.get(name, "")).strip()
        fields[name] = _parse_date(raw) if raw else None
        if raw and fields[name] is None:
            errors[name] = "Enter a valid date."
    if fields["start_date"] and fields["end_date"] and fields["end_date"] < fields["start_date"]:
        errors["end_date"] = "The end date must be on or after the start date."

    renew = str(form.get("auto_renew", "")).strip()
    fields["auto_renew"] = {"yes": True, "no": False}.get(renew)
    if renew and fields["auto_renew"] is None:
        errors["auto_renew"] = "Choose yes or no."

    raw = str(form.get("notice_period_days", "")).strip()
    fields["notice_period_days"] = None
    if raw:
        if raw.isdigit() and int(raw) <= MAX_NOTICE_DAYS:
            fields["notice_period_days"] = int(raw)
        else:
            errors["notice_period_days"] = f"Enter whole days, 0 to {MAX_NOTICE_DAYS}."
    if fields["auto_renew"] is False:
        fields["notice_period_days"] = None  # only renewing contracts have a notice period

    raw = re.sub(r"[\s$,]|USD", "", str(form.get("value", "")))
    fields["value"] = None
    if raw:
        try:
            value = Decimal(raw)
            if value < 0 or value > MAX_VALUE or value != value.quantize(Decimal("0.01")):
                raise InvalidOperation
            fields["value"] = value
        except InvalidOperation:
            errors["value"] = "Enter an amount such as 81600 or 81,600.00."

    department_id = None
    raw = str(form.get("department_id", "")).strip()
    allowed = {d["department_id"] for d in departments}
    if raw.isdigit() and int(raw) in allowed:
        department_id = int(raw)
    else:
        errors["department_id"] = "Choose a department."

    if strict:
        for name in ("counterparty", "contract_type", "services", "start_date", "end_date",
                     "auto_renew", "value"):
            if fields.get(name) is None and name not in errors:
                errors[name] = "Required before approval."
        if fields["title"] is None and fields["counterparty"] and fields["contract_type"]:
            fields["title"] = f"{fields['counterparty']}, {fields['contract_type']}"[:200]
    return fields, department_id, errors


def _form_values(upload: dict) -> dict:
    """The upload's stored fields as form strings."""
    out = {}
    for name in queries.UPLOAD_FIELDS:
        v = upload.get(name)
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
    out["department_id"] = str(upload["department_id"])
    return out


def _details(upload: dict) -> dict:
    try:
        return json.loads(upload.get("extraction_details") or "{}")
    except ValueError:
        return {}


# --- Pages ---------------------------------------------------------------------------


def _review_page(request, user, upload, *, values=None, errors=None, message=None, status=200):
    details = _details(upload)
    warnings = list(details.get("warnings", []))
    suggested = details.get("fields", {}).get("department", {}).get("value")
    if suggested and suggested != upload["department"]:
        warnings.append(
            f"The contract text names the department \"{suggested}\", "
            f"but it was uploaded for {upload['department']}. Check the department."
        )
    try:
        departments = queries.list_departments(user)
    except DB_ERRORS:
        log.exception("Could not load departments")
        return _unavailable(request)
    return templates.TemplateResponse(
        request,
        "upload_review.html",
        {
            "upload": upload,
            "values": values or _form_values(upload),
            "errors": errors or {},
            "message": message,
            "warnings": warnings,
            "confidence": {k: v.get("confidence") for k, v in details.get("fields", {}).items()},
            "evidence": {k: v.get("evidence") for k, v in details.get("fields", {}).items()},
            "departments": departments,
            "contract_types": CONTRACT_TYPES,
            "labels": FIELD_LABELS,
            "can_edit": queries.can_edit_upload(user, upload),
            "can_review": queries.can_review(user, upload),
            "is_own": upload["uploaded_by"] == user["user_id"],
        },
        status_code=status,
    )


def _uploads_url(status: str | None = None, view: str | None = None) -> str:
    params = [f"{k}={v}" for k, v in (("view", view), ("status", status)) if v]
    return "/uploads" + ("?" + "&".join(params) if params else "")


def _filters(reviewer: bool, status: str | None, view: str | None) -> list[dict]:
    """The one row of filter pills. For a reviewer, "Waiting for approval" is the review
    queue (only what they may approve); for everyone else it is every upload in review."""
    pills = [{"label": "All", "href": _uploads_url(view="mine" if view == "mine" else None),
              "active": status is None and view != "review"}]
    for slug, label in FILTER_PILLS:
        if slug == "approval":
            if reviewer:
                href, active = _uploads_url(view="review"), view == "review"
            else:
                href = _uploads_url("needs-review", "mine" if view == "mine" else None)
                active = status == "needs-review"
        else:
            href = _uploads_url(slug, "mine" if view == "mine" else None)
            active = status == slug and view != "review"
        pills.append({"label": label, "href": href, "active": active})
    return pills


@router.get("/uploads")
def uploads_list(
    request: Request,
    status: str | None = None,
    view: str | None = None,
    user: dict = Depends(current_user),
):
    if status is not None and status not in STATUS_SLUGS and status not in STATUS_GROUPS:
        raise HTTPException(status_code=404)
    if view is not None and view not in queries.UPLOAD_VIEWS:
        raise HTTPException(status_code=404)
    reviewer = queries.can_review_any(user)
    if view == "review" and not reviewer:
        raise HTTPException(status_code=404)  # this role has no review queue
    selected = STATUS_GROUPS.get(status) or STATUS_SLUGS.get(status)
    try:
        rows = queries.list_uploads(user, selected, view)
    except DB_ERRORS:
        log.exception("Could not load uploads")
        return _unavailable(request)
    mine_link = None
    if view != "review":
        mine_on = view == "mine"
        mine_link = {"on": mine_on, "href": _uploads_url(status, None if mine_on else "mine")}
    return templates.TemplateResponse(
        request,
        "uploads.html",
        {
            "uploads": rows,
            "view": view,
            "filters": _filters(reviewer, status, view),
            "mine_link": mine_link,
        },
    )


def _upload_departments(user: dict) -> list[dict]:
    """The departments `user` may upload to, for the drop-down."""
    return [d for d in queries.list_departments(user) if queries.can_upload(user, d["department_id"])]


def _already_a_contract(user: dict, contract_id: int | None) -> str:
    """The message for a file that is already a contract. The number is shown only if the
    user may see that contract, so a contract in another department stays hidden."""
    visible = contract_id is not None and queries.get_contract(user, contract_id) is not None
    where = f" as contract #{contract_id}" if visible else ""
    return f"This file is already in the system{where}."


@router.get("/uploads/new")
def upload_form(request: Request, user: dict = Depends(current_user)):
    try:
        departments = _upload_departments(user)
    except DB_ERRORS:
        log.exception("Could not load departments")
        return _unavailable(request)
    return templates.TemplateResponse(
        request, "upload_new.html", {"departments": departments, "error": None, "selected": ""}
    )


def _new_form_error(request, departments, message, selected="", status=400):
    return templates.TemplateResponse(
        request,
        "upload_new.html",
        {"departments": departments, "error": message, "selected": selected},
        status_code=status,
    )


def _clean_filename(name: str) -> str:
    """The last part of a browser-sent file name, for display only."""
    name = PureWindowsPath(PurePosixPath(name or "").name).name
    name = "".join(ch for ch in name if ch.isprintable()).strip()
    return (name or "contract.pdf")[:255]


@router.post("/uploads/new")
async def upload_create(
    request: Request, background: BackgroundTasks, user: dict = Depends(current_user)
):
    form = await request.form()
    try:
        departments = _upload_departments(user)
    except DB_ERRORS:
        log.exception("Could not load departments")
        return _unavailable(request)

    raw_dept = str(form.get("department_id", "")).strip()
    selected = raw_dept
    if not raw_dept.isdigit() or not queries.can_upload(user, int(raw_dept)) or int(raw_dept) not in {
        d["department_id"] for d in departments
    }:
        return _new_form_error(request, departments, "Choose a department.", selected)
    department_id = int(raw_dept)

    file = form.get("file")
    if not isinstance(file, UploadFile) or not file.filename:
        return _new_form_error(request, departments, "Choose a PDF file to upload.", selected)

    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        return _new_form_error(request, departments, "The file is larger than 25 MB.", selected, 413)
    if not data.startswith(b"%PDF-"):
        return _new_form_error(request, departments, "The file is not a PDF.", selected)

    sha256 = hashlib.sha256(data).hexdigest()
    try:
        duplicate = queries.find_duplicate_upload(sha256)
        if duplicate is not None:
            visible = queries.get_upload(user, duplicate) is not None
            where = f" (upload #{duplicate})" if visible else ""
            return _new_form_error(
                request, departments, f"This file has already been uploaded{where}.", selected, 409
            )

        existing = queries.find_duplicate_contract(sha256)
        if existing is not None:
            return _new_form_error(
                request, departments, _already_a_contract(user, existing), selected, 409
            )

        now = datetime.now()
        stored_path = f"{UPLOAD_SUBDIR}/{now:%Y}/{now:%m}/{uuid.uuid4().hex}.pdf"
        target = pdf_base_dir() / Path(*stored_path.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        upload_id = queries.create_upload(
            original_filename=_clean_filename(file.filename),
            stored_path=stored_path,
            file_sha256=sha256,
            file_size=len(data),
            department_id=department_id,
            uploaded_by=user["user_id"],
        )
    except DB_ERRORS:
        log.exception("Could not record the upload")
        return _unavailable(request)
    background.add_task(process_upload, upload_id)
    return RedirectResponse(f"/uploads/{upload_id}", status_code=303)


def _load(request, user, upload_id):
    """The upload, or raises 404 (missing or not visible)."""
    upload = queries.get_upload(user, upload_id)
    if upload is None:
        raise HTTPException(status_code=404)
    return upload


@router.get("/uploads/{upload_id}")
def upload_review(request: Request, upload_id: int, saved: int = 0, user: dict = Depends(current_user)):
    try:
        upload = _load(request, user, upload_id)
    except DB_ERRORS:
        log.exception("Could not load upload %s", upload_id)
        return _unavailable(request)
    return _review_page(request, user, upload, message="Changes saved." if saved else None)


@router.get("/uploads/{upload_id}/pdf")
def upload_pdf(upload_id: int, user: dict = Depends(current_user)):
    try:
        upload = queries.get_upload(user, upload_id)
    except DB_ERRORS:
        log.exception("Could not load upload %s", upload_id)
        raise HTTPException(status_code=503, detail="Database unavailable")
    path = safe_pdf_path(upload["stored_path"]) if upload else None
    if path is None:
        raise HTTPException(status_code=404)
    return FileResponse(path, media_type="application/pdf", headers={"Content-Disposition": "inline"})


@router.get("/uploads/{upload_id}/text")
def upload_text(upload_id: int, user: dict = Depends(current_user)):
    try:
        text = queries.get_upload_text(user, upload_id)
    except DB_ERRORS:
        log.exception("Could not load text for upload %s", upload_id)
        raise HTTPException(status_code=503, detail="Database unavailable")
    if text is None:
        raise HTTPException(status_code=404)
    return PlainTextResponse(text)


async def _review_action(request: Request, user: dict, upload_id: int):
    """Shared start of save and approve: the upload, the departments and the parsed form."""
    upload = _load(request, user, upload_id)
    form = await request.form()
    departments = queries.list_departments(user)
    return upload, form, departments


@router.post("/uploads/{upload_id}/save")
async def upload_save(request: Request, upload_id: int, user: dict = Depends(current_user)):
    try:
        upload, form, departments = await _review_action(request, user, upload_id)
        if upload["status"] != "Needs review" or not queries.can_edit_upload(user, upload):
            raise HTTPException(status_code=403, detail="You cannot edit this upload.")
        fields, department_id, errors = parse_review_form(form, departments, strict=False)
        if department_id is not None and not queries.can_upload(user, department_id):
            errors["department_id"] = "You cannot move the upload to that department."
        if errors:
            return _review_page(request, user, upload, values=dict(form), errors=errors, status=400)
        if not queries.update_upload_fields(user, upload_id, department_id, fields):
            raise HTTPException(status_code=409, detail="The upload changed. Reload and try again.")
    except DB_ERRORS:
        log.exception("Could not save upload %s", upload_id)
        return _unavailable(request)
    return RedirectResponse(f"/uploads/{upload_id}?saved=1", status_code=303)


@router.post("/uploads/{upload_id}/approve")
async def upload_approve(request: Request, upload_id: int, user: dict = Depends(current_user)):
    try:
        upload, form, departments = await _review_action(request, user, upload_id)
        if upload["status"] != "Needs review" or not queries.can_review(user, upload):
            raise HTTPException(status_code=403, detail=CANNOT_REVIEW)
        fields, department_id, errors = parse_review_form(form, departments, strict=True)
        if department_id is not None and not queries.can_review(
            user, {**upload, "department_id": department_id}
        ):
            errors["department_id"] = "You cannot approve contracts for that department."
        if errors:
            return _review_page(
                request, user, upload, values=dict(form), errors=errors,
                message="Fix the fields marked below, then approve again.", status=400,
            )
        contract_id = queries.approve_upload(user, upload_id, department_id, fields)
    except queries.DuplicateContract as dup:
        return _review_page(
            request, user, upload, values=dict(form), status=409,
            message=_already_a_contract(user, dup.contract_id) + " Reject this upload instead.",
        )
    except DB_ERRORS:
        log.exception("Could not approve upload %s", upload_id)
        return _unavailable(request)
    if contract_id is None:
        raise HTTPException(status_code=409, detail="The upload changed. Reload and try again.")
    log.info("Upload %s approved as contract %s by user %s", upload_id, contract_id, user["user_id"])
    return RedirectResponse(f"/contracts/{contract_id}", status_code=303)


@router.post("/uploads/{upload_id}/reject")
async def upload_reject(request: Request, upload_id: int, user: dict = Depends(current_user)):
    try:
        upload = _load(request, user, upload_id)
        if upload["status"] != "Needs review" or not queries.can_review(user, upload):
            raise HTTPException(status_code=403, detail=CANNOT_REVIEW)
        form = await request.form()
        reason = " ".join(str(form.get("reason", "")).split())
        if len(reason) < 5:
            return _review_page(
                request, user, upload, errors={"reason": "Give a reason (at least 5 characters)."},
                message="The upload was not rejected.", status=400,
            )
        if not queries.reject_upload(user, upload_id, reason):
            raise HTTPException(status_code=409, detail="The upload changed. Reload and try again.")
    except DB_ERRORS:
        log.exception("Could not reject upload %s", upload_id)
        return _unavailable(request)
    return RedirectResponse(f"/uploads/{upload_id}", status_code=303)


@router.post("/uploads/{upload_id}/retry")
async def upload_retry(
    request: Request, upload_id: int, background: BackgroundTasks, user: dict = Depends(current_user)
):
    try:
        upload = _load(request, user, upload_id)
        if not queries.can_edit_upload(user, upload):
            raise HTTPException(status_code=403, detail="You cannot retry this upload.")
        if not queries.retry_upload(user, upload_id):
            raise HTTPException(status_code=409, detail="Only a failed upload can be retried.")
    except DB_ERRORS:
        log.exception("Could not retry upload %s", upload_id)
        return _unavailable(request)
    background.add_task(process_upload, upload_id)
    return RedirectResponse(f"/uploads/{upload_id}", status_code=303)
