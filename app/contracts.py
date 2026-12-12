"""The contract detail page: see one contract, edit it, and change its owner.

It opens from the contract name in the Contracts tab. Plain HTML forms, no JavaScript.
Every POST checks a CSRF token. A contract the person may not see is a 404, the same as
one that does not exist. Only roles that may edit (Manager, VP, Contract admin) get the
forms; everyone else who can see the contract gets a read-only page.
"""

from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from app.auth import current_user, read_form
from app.templating import render
from db import contracts as store
from db.queries import can

router = APIRouter()

MAX_VALUE = Decimal("9999999999.99")  # the column is DECIMAL(12, 2)


def clean_edit_form(form: dict[str, str]) -> tuple[dict, list[str]]:
    """Check an edit form. Returns the values to save and a list of problems."""
    errors: list[str] = []

    def text(name: str, label: str, longest: int) -> str:
        value = form.get(name, "").replace("\r\n", "\n").strip()
        if not 1 <= len(value) <= longest:
            errors.append(f"{label} is required (up to {longest} characters).")
        return value

    def day(name: str, label: str) -> date | None:
        try:
            return date.fromisoformat(form.get(name, "").strip())
        except ValueError:
            errors.append(f"{label} must be a date.")
            return None

    values = {
        "title": text("title", "Title", 200),
        "vendor": text("vendor", "Vendor", 200),
        "contract_type": text("contract_type", "Contract type", 50).lower(),
        "services": text("services", "Services", 500),
        "start_date": day("start_date", "Start date"),
        "end_date": day("end_date", "End date"),
        "auto_renew": form.get("auto_renew") == "1",
    }
    if values["start_date"] and values["end_date"]:
        if values["end_date"] < values["start_date"]:
            errors.append("The end date cannot be before the start date.")

    notice = form.get("notice_period_days", "").strip()
    values["notice_period_days"] = None
    if notice:
        if notice.isdecimal() and int(notice) <= 3650:
            values["notice_period_days"] = int(notice)
        else:
            errors.append("Notice period must be a whole number of days (0 to 3650).")

    values["value"] = clean_amount(form.get("value", ""))
    if values["value"] is None:
        errors.append("Value must be an amount of money, 0 or more.")
    return values, errors


def clean_amount(text: str) -> Decimal | None:
    """An amount of money from a form, "$" and commas allowed, or None if invalid."""
    try:
        amount = Decimal(text.replace(",", "").replace("$", "").strip())
        if not amount.is_finite() or not 0 <= amount <= MAX_VALUE:
            return None
        return amount.quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _version(form: dict[str, str]) -> int:
    text = form.get("version", "")
    if not (text.isdecimal() and len(text) <= 9):
        raise HTTPException(status_code=400, detail="Missing form version.")
    return int(text)


def _page(
    request: Request,
    user: dict,
    contract: dict,
    *,
    form: dict | None = None,
    errors: list[str] | None = None,
    message: str = "",
    status_code: int = 200,
):
    # The main module owns the tabs and the status wording; import it when needed
    # because it imports this file.
    from app.main import TABS, contract_status, today

    state = None
    if contract["start_date"] and contract["end_date"]:
        state = contract_status(contract["start_date"], contract["end_date"], today())
    can_edit = can(user, "edit")
    context = {
        "tab": "contracts",
        "tabs": [(key, label, path) for key, label, path in TABS],
        "c": contract,
        "state": state,
        "can_edit": can_edit,
        "form": form,
        "errors": errors or [],
        "message": message,
        "changes": store.list_changes(contract["contract_id"]),
        "owners": (
            store.list_owner_candidates(contract["department_id"]) if can_edit else []
        ),
    }
    response = render(
        request, "contract_detail.html", context, user=user, status_code=status_code
    )
    response.headers["Cache-Control"] = "no-store"
    return response


# Roles that never get the detail page: a User admin has no contracts. A Supervisor sees
# their whole department, so they can open the page to read it, but cannot edit.
# (The Contracts tab shows a User admin no link either.)
NO_DETAIL_PAGE = frozenset({"User Admin"})


def _load(request: Request, contract_id: int):
    """The signed-in user and the contract, or a redirect to log in, or a 403/404."""
    user = current_user(request)
    if user is None:
        return None, None
    if user.get("role") in NO_DETAIL_PAGE:
        raise HTTPException(
            status_code=403, detail="Your role has no access to this page."
        )
    contract = store.get_contract_detail(user, contract_id)
    if contract is None:
        raise HTTPException(status_code=404)  # not yours looks like not there
    return user, contract


def _must_edit(user: dict) -> None:
    if not can(user, "edit"):
        raise HTTPException(status_code=403, detail="Your role may not edit contracts.")


@router.get("/contracts/{contract_id}")
def contract_detail(request: Request, contract_id: int):
    user, contract = _load(request, contract_id)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    asked = request.query_params
    message = {
        "saved": "Saved. The contract is a Draft again until it is approved.",
        "owner": "The owner was changed.",
        "same": "Nothing was changed.",
        "added": "The contract was added. It is a Draft until it is approved.",
    }.get(asked.get("done", ""), "")
    return _page(request, user, contract, message=message)


@router.post("/contracts/{contract_id}/edit")
async def edit_contract(request: Request, contract_id: int):
    user, contract = _load(request, contract_id)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    form = await read_form(request)
    _must_edit(user)
    version = _version(form)
    values, errors = clean_edit_form(form)
    if errors:
        return _page(request, user, contract, form=form, errors=errors, status_code=400)
    result = store.update_contract(user, contract_id, version, values)
    if result == "missing":
        raise HTTPException(status_code=404)
    if result == "stale":
        return _page(
            request,
            user,
            contract,
            errors=[
                "Someone else changed this contract after you opened it. Nothing was "
                "saved. The current details are shown below; make your change again."
            ],
            status_code=409,
        )
    done = "saved" if result == "updated" else "same"
    return RedirectResponse(f"/contracts/{contract_id}?done={done}", status_code=303)


@router.post("/contracts/{contract_id}/owner")
async def change_owner(request: Request, contract_id: int):
    user, contract = _load(request, contract_id)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    form = await read_form(request)
    _must_edit(user)
    chosen = form.get("owner_user_id", "").strip()
    if chosen and not (chosen.isdecimal() and len(chosen) <= 9):
        raise HTTPException(status_code=400, detail="Unknown owner.")
    result = store.set_owner(user, contract_id, int(chosen) if chosen else None)
    if result == "missing":
        raise HTTPException(status_code=404)
    if result == "invalid":
        return _page(
            request,
            user,
            contract,
            errors=["The owner must be a Supervisor of this contract's department."],
            status_code=400,
        )
    done = "owner" if result == "updated" else "same"
    return RedirectResponse(f"/contracts/{contract_id}?done={done}", status_code=303)


# What the Contracts page says after an approve or reject. Plain words, no markup.
DECISION_NOTES = {
    "approved": "The contract was approved.",
    "rejected": "The contract was rejected and the reason was saved.",
}
DECISION_ERRORS = {
    "reason": "Give a reason to reject a contract. Nothing was changed.",
    "stale": "That contract changed or was already decided. Nothing was changed.",
}


@router.post("/contracts/{contract_id}/decision")
async def decide(request: Request, contract_id: int):
    """Approve or reject a Draft contract from the Contracts page."""
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    form = await read_form(request)
    if not can(user, "approve"):
        raise HTTPException(status_code=403, detail="Your role may not approve contracts.")
    if form.get("decision") not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="Choose approve or reject.")
    approve = form["decision"] == "approve"
    reason = form.get("reason", "").replace("\r\n", "\n").strip()
    if not approve and not 1 <= len(reason) <= 500:
        return RedirectResponse("/contracts?problem=reason", status_code=303)
    result = store.decide_contract(user, contract_id, _version(form), approve, reason)
    if result == "missing":
        raise HTTPException(status_code=404)
    if result == "forbidden":
        raise HTTPException(status_code=403, detail="You may not decide this contract.")
    if result == "stale":
        return RedirectResponse("/contracts?problem=stale", status_code=303)
    return RedirectResponse(f"/contracts?done={result}", status_code=303)
