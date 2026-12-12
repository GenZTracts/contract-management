# ruff: noqa: F811
"""Approve and reject on the Contracts page. All data is synthetic.

Reuses the in-memory SQLite contracts database from test_contract_detail.
Contracts there: 1 Cardiology Approved (uploaded by user 10), 2 Cardiology Draft,
3 Radiology Approved, 4 Facilities Draft.
"""

import pytest

from db import queries
from tests.test_contract_detail import (  # noqa: F401 - db is a fixture, reused here
    CONTRACT_ADMIN,
    FINANCE,
    LEGAL,
    MANAGER,
    SUPERVISOR,
    USER_ADMIN,
    VP,
    client_for,
    db,
    history,
    person,
    row,
    token,
)


def decide(client, contract_id, decision, reason="", version=None, db_=None, **extra):
    data = {
        "decision": decision,
        "reason": reason,
        "version": str(version if version is not None else 1),
        "csrf_token": token(client, "/contracts"),
        **extra,
    }
    return client.post(f"/contracts/{contract_id}/decision", data=data)


def buttons(page, contract_id):
    return f'action="/contracts/{contract_id}/decision"' in page


# --- The buttons are on the Contracts page ----------------------------------


def test_manager_sees_buttons_only_on_draft_contracts_in_their_department(
    db, monkeypatch
):
    page = client_for(monkeypatch, MANAGER).get("/contracts").text
    assert buttons(page, 2)  # Draft, own department
    assert not buttons(page, 1)  # already Approved
    assert 'value="approve"' in page and 'value="reject"' in page
    assert 'name="reason"' in page


def test_vp_sees_buttons_in_each_of_their_departments(db, monkeypatch):
    page = client_for(monkeypatch, VP).get("/contracts").text
    assert buttons(page, 4) and not buttons(page, 2)  # Cardiology is not theirs


def test_contract_admin_sees_buttons_only_for_facilities(db, monkeypatch):
    queries_names = ("Facilities Test",)
    monkeypatch.setattr(queries, "CONTRACT_ADMIN_APPROVES", queries_names)
    page = client_for(monkeypatch, CONTRACT_ADMIN).get("/contracts").text
    assert buttons(page, 4) and not buttons(page, 2)


@pytest.mark.parametrize("user", [SUPERVISOR, LEGAL, FINANCE])
def test_other_roles_get_no_buttons_or_decision_column(db, monkeypatch, user):
    page = client_for(monkeypatch, user).get("/contracts").text
    assert "/decision" not in page and "Decision</th>" not in page


def test_the_person_who_uploaded_it_gets_no_buttons(db, monkeypatch):
    db.execute("UPDATE contracts SET created_by = 20 WHERE contract_id = 2")
    page = client_for(monkeypatch, MANAGER).get("/contracts").text  # user 20
    assert not buttons(page, 2)


# --- Approving --------------------------------------------------------------


def test_manager_approves_a_draft(db, monkeypatch):
    client = client_for(monkeypatch, MANAGER)
    r = decide(client, 2, "approve")
    assert r.status_code == 303 and r.headers["location"] == "/contracts?done=approved"
    saved = row(db, 2)
    assert saved["status"] == "Approved" and saved["rejection_reason"] is None
    assert saved["decided_by"] == 20 and saved["version"] == 2
    assert history(db, 2) == [("status", "Draft", "Approved", 20)]
    assert "The contract was approved." in client.get("/contracts?done=approved").text


def test_vp_approves_in_their_department(db, monkeypatch):
    r = decide(client_for(monkeypatch, VP), 4, "approve")
    assert r.status_code == 303 and row(db, 4)["status"] == "Approved"


def test_contract_admin_approves_facilities_only(db, monkeypatch):
    monkeypatch.setattr(queries, "CONTRACT_ADMIN_APPROVES", ("Facilities Test",))
    client = client_for(monkeypatch, CONTRACT_ADMIN)
    assert decide(client, 4, "approve").status_code == 303
    assert row(db, 4)["status"] == "Approved"
    assert decide(client, 2, "approve").status_code == 403
    assert row(db, 2)["status"] == "Draft"


def test_the_uploader_cannot_approve_their_own_contract(db, monkeypatch):
    db.execute("UPDATE contracts SET created_by = 20 WHERE contract_id = 2")
    r = decide(client_for(monkeypatch, MANAGER), 2, "approve")
    assert r.status_code == 403 and row(db, 2)["status"] == "Draft"
    assert history(db, 2) == []


@pytest.mark.parametrize("user", [SUPERVISOR, LEGAL, FINANCE])
@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_roles_without_approve_cannot_decide(db, monkeypatch, user, decision):
    client = client_for(monkeypatch, user)
    r = client.post(
        "/contracts/2/decision",
        data={"decision": decision, "reason": "no", "version": "1", "csrf_token": "x"},
    )
    assert r.status_code == 403 and row(db, 2)["status"] == "Draft"


def test_user_admin_cannot_decide(db, monkeypatch):
    client = client_for(monkeypatch, USER_ADMIN)
    r = client.post("/contracts/2/decision", data={"decision": "approve"})
    assert r.status_code == 403 and row(db, 2)["status"] == "Draft"


def test_a_contract_outside_the_department_is_a_404(db, monkeypatch):
    client = client_for(monkeypatch, MANAGER)
    assert decide(client, 4, "approve").status_code == 404  # Facilities
    assert decide(client, 99, "approve").status_code == 404
    assert row(db, 4)["status"] == "Draft"


def test_an_already_decided_contract_is_not_changed(db, monkeypatch):
    r = decide(client_for(monkeypatch, MANAGER), 1, "reject", "too late")
    assert r.headers["location"] == "/contracts?problem=stale"
    assert row(db, 1)["status"] == "Approved" and history(db) == []


def test_a_contract_edited_after_the_page_loaded_is_not_decided(db, monkeypatch):
    db.execute("UPDATE contracts SET version = 2 WHERE contract_id = 2")
    r = decide(client_for(monkeypatch, MANAGER), 2, "approve", version=1)
    assert r.headers["location"] == "/contracts?problem=stale"
    assert row(db, 2)["status"] == "Draft"


def test_a_form_without_the_token_is_refused(db, monkeypatch):
    client = client_for(monkeypatch, MANAGER)
    r = client.post("/contracts/2/decision", data={"decision": "approve", "version": "1"})
    assert r.status_code == 403 and row(db, 2)["status"] == "Draft"


# --- Rejecting --------------------------------------------------------------


def test_reject_saves_the_reason_and_shows_it_on_the_page(db, monkeypatch):
    client = client_for(monkeypatch, MANAGER)
    r = decide(client, 2, "reject", "  Price is above budget  ")
    assert r.headers["location"] == "/contracts?done=rejected"
    saved = row(db, 2)
    assert saved["status"] == "Rejected"
    assert saved["rejection_reason"] == "Price is above budget"
    assert history(db, 2) == [
        ("status", "Draft", "Rejected", 20),
        ("rejection_reason", None, "Price is above budget", 20),
    ]
    page = client.get("/contracts").text
    assert "Reason: Price is above budget" in page and not buttons(page, 2)


@pytest.mark.parametrize("reason", ["", "   "])
def test_reject_needs_a_reason(db, monkeypatch, reason):
    client = client_for(monkeypatch, MANAGER)
    r = decide(client, 2, "reject", reason)
    assert r.headers["location"] == "/contracts?problem=reason"
    assert row(db, 2)["status"] == "Draft"
    assert "Give a reason to reject" in client.get("/contracts?problem=reason").text


def test_a_reason_over_500_characters_is_not_saved(db, monkeypatch):
    r = decide(client_for(monkeypatch, MANAGER), 2, "reject", "x" * 501)
    assert r.headers["location"] == "/contracts?problem=reason"
    assert row(db, 2)["status"] == "Draft"


def test_the_reason_is_escaped_on_the_page(db, monkeypatch):
    client = client_for(monkeypatch, MANAGER)
    decide(client, 2, "reject", "<b>bold</b>")
    page = client.get("/contracts").text
    assert "<b>bold</b>" not in page and "&lt;b&gt;bold&lt;/b&gt;" in page


def test_an_unknown_decision_is_a_400(db, monkeypatch):
    assert decide(client_for(monkeypatch, MANAGER), 2, "maybe").status_code == 400


def test_editing_a_rejected_contract_sends_it_back_to_draft_and_clears_the_reason(
    db, monkeypatch
):
    from tests.test_contract_detail import edit

    client = client_for(monkeypatch, MANAGER)
    decide(client, 2, "reject", "Fix the price")
    r = edit(client, db, 2, vendor="Bravo Vendor Revised")
    assert r.status_code == 303
    saved = row(db, 2)
    assert saved["status"] == "Draft" and saved["rejection_reason"] is None
    assert buttons(client.get("/contracts").text, 2)  # it can be decided again
