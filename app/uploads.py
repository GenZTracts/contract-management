"""Upload a contract PDF, read it, and save what was found.

Used from the Contracts tab to add a new contract. Two steps, plain HTML forms: first
the file is read and what was found is shown, then nothing is added until the Contract
admin checks it and submits. Who may is decided in db/uploads.py (may_upload).
"""

import hashlib
import logging
import os
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse
from starlette.datastructures import UploadFile

from app import contract_reader, security
from app.auth import CSRF_COOKIE, current_user, read_form
from app.contracts import clean_edit_form
from app.templating import render
from db import uploads as store
from db.auth_queries import list_departments

router = APIRouter()
log = logging.getLogger(__name__)

MAX_BYTES = 25 * 1024 * 1024
FORM_OVERHEAD = 64 * 1024  # the multipart wrapping around the file


def _folder() -> Path:
    from app.main import pdf_folder  # main imports this module

    folder = pdf_folder()
    if folder is None:
        raise HTTPException(status_code=503, detail="PDF storage is not set up.")
    return folder


def _pdf_path(digest: str) -> str:
    """Where one uploaded file is kept, relative to the PDF folder."""
    return f"uploads/{digest}.pdf"


def _keep(data: bytes, path: Path) -> None:
    # The name is the file's own SHA-256, so a file already there is this same file.
    # Writing over it can fail on Windows while something else has it open.
    if path.is_file():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_bytes(data)
    os.replace(part, path)


async def _read_upload(request: Request) -> tuple[dict | None, str, int]:
    """Check, read and keep the posted PDF: (what was found, problem, status code).

    Call it only after the person was checked: this is where the file is read in.
    """
    length = request.headers.get("content-length", "")
    if not length.isdigit():
        raise HTTPException(status_code=411)
    too_big = (None, "The file is larger than 25 MB.", 413)
    if int(length) > MAX_BYTES + FORM_OVERHEAD:
        return too_big

    async with request.form(max_files=1, max_fields=5) as form:
        if not security.csrf_is_valid(
            request.cookies.get(CSRF_COOKIE), form.get("csrf_token")
        ):
            raise HTTPException(
                status_code=403, detail="Invalid or missing form token."
            )
        file = form.get("file")
        if not isinstance(file, UploadFile) or not file.filename:
            return None, "Choose a PDF file first.", 400
        data = await file.read(MAX_BYTES + 1)

    if len(data) > MAX_BYTES:
        return too_big
    if not data.startswith(b"%PDF-"):
        return None, "That file is not a PDF.", 400
    # The same file is refused by its SHA-256, never by its name, and before the slow
    # work of reading it.
    digest = hashlib.sha256(data).hexdigest()
    if store.file_in_use(digest) or store.pdf_in_use(_pdf_path(digest)):
        return None, "That file has already been uploaded.", 409
    try:
        text, scanned = await run_in_threadpool(contract_reader.read_pdf, data)
    except Exception:  # any damaged or locked file
        log.warning("Could not read an uploaded PDF", exc_info=True)
        return None, "That PDF could not be opened. It may be damaged or locked.", 400
    _keep(data, _folder() / _pdf_path(digest))

    found = contract_reader.read_fields(text)

    def shown(name: str) -> str:
        value = found[name]
        return "" if value is None else str(value)

    review = {
        "file": digest,
        "scanned": scanned,
        "text_found": bool(text),
        "nothing_read": all(v is None for v in found.values()),
        "vendor": shown("vendor"),
        "title": shown("title"),
        "contract_type": shown("contract_type"),
        "services": shown("services"),
        "department": shown("department"),
        "start_date": shown("start_date"),
        "end_date": shown("end_date"),
        "value": "" if found["value"] is None else f"{found['value']:.2f}",
        "value_note": found["value_note"] or "",
        "notice_period_days": shown("notice_period_days"),
        "auto_renew": "1" if found["auto_renew"] else "",
        "renewal_not_stated": found["auto_renew"] is None,
    }
    return review, "", 200


def _with_status(review: dict) -> dict:
    """Adds "state": Active, Coming due or Expired, from the dates being reviewed."""
    from app.main import contract_status, today  # main imports this module

    start = contract_reader._parse_date(review.get("start_date") or "")
    end = contract_reader._parse_date(review.get("end_date") or "")
    state = None
    if start and end and start <= end:
        state = contract_status(start, end, today())
    return {**review, "state": state}


def _uploader(request: Request):
    """The signed-in person if they may upload, or None when signed out. Others get a 403."""
    user = current_user(request)
    if user is not None and not store.may_upload(user):
        raise HTTPException(status_code=403, detail="Your role may not upload contracts.")
    return user


def _stored_file(form: dict[str, str]) -> str:
    """The uploaded file a review form points at. It must really be there."""
    digest = form.get("file", "")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise HTTPException(status_code=400, detail="Unknown file.")
    if not (_folder() / _pdf_path(digest)).is_file():
        raise HTTPException(status_code=400, detail="Upload the file again.")
    return digest


def _new_page(
    request: Request,
    user: dict,
    *,
    review: dict | None = None,
    errors: list[str] | None = None,
    status_code: int = 200,
):
    from app.main import TABS  # main imports this module

    context = {
        "tab": "contracts",
        "tabs": [(key, label, path) for key, label, path in TABS],
        "review": _with_status(review) if review else None,
        "errors": errors or [],
        "departments": store.upload_departments(user, list_departments()) if review else [],
    }
    response = render(
        request, "contract_upload.html", context, user=user, status_code=status_code
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/contracts/upload")
async def upload_new(request: Request):
    user = _uploader(request)  # before any of the file is read
    if user is None:
        return RedirectResponse("/login", status_code=303)
    review, problem, status_code = await _read_upload(request)
    if problem:
        return _new_page(request, user, errors=[problem], status_code=status_code)
    # Pre-select the department the contract names, only if this person may add to it.
    review["department_id"] = store.department_for(
        user, list_departments(), review.pop("department")
    )
    return _new_page(request, user, review=review)


@router.post("/contracts/upload/new")
async def save_new(request: Request):
    user = _uploader(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    form = await read_form(request)
    digest = _stored_file(form)
    values, errors = clean_edit_form(form)
    chosen = form.get("department_id", "")
    department_id = next(
        (
            d["department_id"]
            for d in store.upload_departments(user, list_departments())
            if str(d["department_id"]) == chosen
        ),
        None,
    )
    if department_id is None:
        errors.append("Choose a department.")

    def again(messages: list[str], status_code: int):
        review = {**form, "file": digest}
        return _new_page(
            request, user, review=review, errors=messages, status_code=status_code
        )

    if errors:
        return again(errors, 400)
    contract_id = store.add_contract(
        user, department_id, values, _pdf_path(digest), digest
    )
    if contract_id is None:
        return again(["That file has already been uploaded."], 409)
    return RedirectResponse(f"/contracts/{contract_id}?done=added", status_code=303)
