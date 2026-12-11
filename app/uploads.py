"""Upload a contract PDF, read it, and save what was found.

From the Contracts tab it adds a new contract; from a contract's page it replaces
that contract's PDF.

Two steps, plain HTML forms. First the file is read and the start date, end date and
value are shown. Nothing on the contract changes until the person checks them and
saves. Who may do which is decided in db/uploads.py (may_upload, may_replace).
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
from app.contracts import _load, _page, _version, clean_amount, clean_edit_form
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


def _admin(request: Request, contract_id: int):
    user, contract = _load(request, contract_id)
    if user is not None and not store.may_replace(user):
        raise HTTPException(
            status_code=403, detail="Your role may not replace a contract's file."
        )
    return user, contract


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
    try:
        text = await run_in_threadpool(contract_reader.pdf_text, data)
    except Exception:  # any damaged or locked file
        log.warning("Could not read an uploaded PDF", exc_info=True)
        return None, "That PDF could not be opened. It may be damaged or locked.", 400

    digest = hashlib.sha256(data).hexdigest()
    if store.pdf_in_use(_pdf_path(digest)):
        return None, "That file has already been uploaded.", 409
    _keep(data, _folder() / _pdf_path(digest))

    found = contract_reader.read_fields(text)
    review = {
        "file": digest,
        "scanned": len(text) < 30,
        "vendor": found["vendor"] or "",
        "start_date": found["start_date"].isoformat() if found["start_date"] else "",
        "end_date": found["end_date"].isoformat() if found["end_date"] else "",
        "value": "" if found["value"] is None else f"{found['value']:.2f}",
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
        review = {**form, "file": digest, "scanned": False}
        return _new_page(
            request, user, review=review, errors=messages, status_code=status_code
        )

    if errors:
        return again(errors, 400)
    contract_id = store.add_contract(user, department_id, values, _pdf_path(digest))
    if contract_id is None:
        return again(["That file has already been uploaded."], 409)
    return RedirectResponse(f"/contracts/{contract_id}?done=added", status_code=303)


@router.post("/contracts/{contract_id}/upload")
async def upload_pdf(request: Request, contract_id: int):
    user, contract = _admin(request, contract_id)  # before any of the file is read
    if user is None:
        return RedirectResponse("/login", status_code=303)

    review, problem, status_code = await _read_upload(request)
    if problem:
        return _page(request, user, contract, errors=[problem], status_code=status_code)
    return _page(request, user, contract, review=_with_status(review))


@router.post("/contracts/{contract_id}/upload/save")
async def save_upload(request: Request, contract_id: int):
    user, contract = _admin(request, contract_id)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    form = await read_form(request)
    version = _version(form)
    digest = _stored_file(form)

    errors: list[str] = []
    vendor = form.get("vendor", "").strip()
    if not 1 <= len(vendor) <= 200:
        errors.append("Vendor is required (up to 200 characters).")
    dates = {}
    for name, label in (("start_date", "Start date"), ("end_date", "End date")):
        dates[name] = contract_reader._parse_date(form.get(name, "").strip())
        if dates[name] is None:
            errors.append(f"{label} must be a date.")
    start, end = dates["start_date"], dates["end_date"]
    if start and end and end < start:
        errors.append("The end date cannot be before the start date.")
    value = clean_amount(form.get("value", ""))
    if value is None:
        errors.append("Value must be an amount of money, 0 or more.")

    def again(messages: list[str], status_code: int):
        review = {
            "file": digest,
            "scanned": False,
            **{
                k: form.get(k, "")
                for k in ("vendor", "start_date", "end_date", "value")
            },
        }
        return _page(
            request,
            user,
            contract,
            review=_with_status(review),
            errors=messages,
            status_code=status_code,
        )

    if errors:
        return again(errors, 400)
    result = store.attach_pdf(
        user, contract_id, version, _pdf_path(digest), vendor, start, end, value
    )
    if result == "missing":
        raise HTTPException(status_code=404)
    if result == "duplicate":
        return again(["That file has already been uploaded."], 409)
    if result == "stale":
        return again(
            [
                "Someone else changed this contract after you opened it. Nothing was "
                "saved. Check the details and save again."
            ],
            409,
        )
    return RedirectResponse(f"/contracts/{contract_id}?done=uploaded", status_code=303)
