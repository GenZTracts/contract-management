"""The upload and review pages: upload, background extraction, save, approve, reject, retry.

The upload queries are replaced by an in-memory store that applies the same department
rule as the SQL (queries.can_see_department), so these tests need no database. The SQL
itself is checked in test_upload_rules.py.
"""

import hashlib
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from app import main, uploads
from db import queries
from tests.helpers import CARDIOLOGY, DEPARTMENTS, RADIOLOGY, USERS, csrf_from, logged_in_client

SAMPLE = Path(__file__).resolve().parent.parent / "sample_contracts" / "c01_equipment_lease_pinegrove.pdf"
DEPT_NAMES = {d["department_id"]: d["name"] for d in DEPARTMENTS}


class Store:
    """An in-memory contract_uploads table with the same rules as db/queries.py."""

    def __init__(self):
        self.rows, self.contracts = {}, {}

    def visible(self, user, row):
        return row is not None and queries.can_see_department(user, row["department_id"])

    def install(self, monkeypatch):
        names = {u["user_id"]: u["display_name"] for u in USERS.values()}
        s = self

        def list_departments(user):
            return [dict(d, department_id=d["department_id"]) for d in DEPARTMENTS
                    if queries.can_see_department(user, d["department_id"])]

        def find_duplicate_upload(sha):
            hits = [r for r in s.rows.values()
                    if r["file_sha256"] == sha and r["status"] not in ("Rejected", "Failed")]
            return hits[0]["upload_id"] if hits else None

        def create_upload(**kw):
            upload_id = len(s.rows) + 1
            s.rows[upload_id] = dict(
                kw, upload_id=upload_id, status="Processing", page_count=None,
                uploaded_at=datetime(2026, 12, 5, 10, 0), uploaded_by_name=names[kw["uploaded_by"]],
                department=DEPT_NAMES[kw["department_id"]], extraction_method=None,
                extraction_error=None, extraction_details=None, extracted_text=None,
                reviewed_by=None, reviewed_by_name=None, reviewed_at=None,
                rejection_reason=None, contract_id=None,
                **{f: None for f in queries.UPLOAD_FIELDS},
            )
            return upload_id

        def get_upload(user, upload_id):
            row = s.rows.get(upload_id)
            return dict(row) if s.visible(user, row) else None

        def list_uploads(user, status=None, view=None):
            rows = [dict(r) for r in s.rows.values() if s.visible(user, r)]
            if view == "mine":
                rows = [r for r in rows if r["uploaded_by"] == user["user_id"]]
            if view == "review":
                rows = [r for r in rows if r["status"] == "Needs review" and queries.can_review(user, r)]
            wanted = (status,) if isinstance(status, str) else status
            return [r for r in rows if not wanted or r["status"] in wanted]

        def get_upload_text(user, upload_id):
            row = s.rows.get(upload_id)
            return row["extracted_text"] if s.visible(user, row) else None

        def get_upload_path_for_processing(upload_id):
            row = s.rows.get(upload_id)
            return row["stored_path"] if row and row["status"] == "Processing" else None

        def save_extraction(upload_id, *, method, page_count, text, details_json, fields):
            row = s.rows[upload_id]
            if row["status"] == "Processing":
                row.update(fields, status="Needs review", extraction_method=method,
                           page_count=page_count, extracted_text=text,
                           extraction_details=details_json)

        def mark_upload_failed(upload_id, error):
            row = s.rows[upload_id]
            if row["status"] == "Processing":
                row.update(status="Failed", extraction_error=error)

        def retry_upload(user, upload_id):
            row = s.rows.get(upload_id)
            if s.visible(user, row) and row["status"] == "Failed":
                row.update(status="Processing", extraction_error=None)
                return True
            return False

        def update_upload_fields(user, upload_id, department_id, fields):
            row = s.rows.get(upload_id)
            if not s.visible(user, row) or row["status"] != "Needs review":
                return False
            row.update(fields, department_id=department_id, department=DEPT_NAMES[department_id])
            return True

        def find_duplicate_contract(file_sha256):
            for cid, c in s.contracts.items():
                if c.get("file_sha256") == file_sha256:
                    return cid
            return None

        def get_contract(user, contract_id):
            c = s.contracts.get(contract_id)
            return dict(c) if c and queries.can_see_department(user, c["department_id"]) else None

        def approve_upload(user, upload_id, department_id, fields):
            row = s.rows.get(upload_id)
            if (not s.visible(user, row) or row["status"] != "Needs review"
                    or not queries.can_review(user, row)
                    or not queries.can_review(user, dict(row, department_id=department_id))):
                return None
            existing = find_duplicate_contract(row["file_sha256"])
            if existing is not None:  # what the unique constraint does in the database
                raise queries.DuplicateContract(existing)
            contract_id = 100 + len(s.contracts)
            s.contracts[contract_id] = dict(fields, department_id=department_id,
                                            pdf_path=row["stored_path"], status="Approved",
                                            file_sha256=row["file_sha256"])
            row.update(fields, status="Approved", contract_id=contract_id,
                       reviewed_by=user["user_id"], reviewed_by_name=user["display_name"],
                       reviewed_at=datetime(2026, 12, 6, 9, 0))
            return contract_id

        def reject_upload(user, upload_id, reason):
            row = s.rows.get(upload_id)
            if (not s.visible(user, row) or row["status"] != "Needs review"
                    or not queries.can_review(user, row)):
                return False
            row.update(status="Rejected", rejection_reason=reason, reviewed_by=user["user_id"],
                       reviewed_by_name=user["display_name"], reviewed_at=datetime(2026, 12, 6))
            return True

        for name, fn in locals().items():
            if callable(fn) and hasattr(queries, name):
                monkeypatch.setattr(queries, name, fn)
        monkeypatch.setattr(queries, "list_all_department_names", lambda: list(DEPT_NAMES.values()))
        return self


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("PDF_BASE_DIR", str(tmp_path))
    return Store().install(monkeypatch)


def _client(monkeypatch, key):
    return logged_in_client(monkeypatch, key)


def _upload(client, data=None, department_id=CARDIOLOGY, filename="Pinegrove lease.pdf", csrf=True):
    page = client.get("/uploads/new")
    form = {"department_id": str(department_id)}
    if csrf:
        form["csrf_token"] = csrf_from(page.text)
    content = SAMPLE.read_bytes() if data is None else data
    return client.post(
        "/uploads/new",
        data=form,
        files={"file": (filename, content, "application/pdf")},
        follow_redirects=False,
    )


def _review_form(client, upload_id, **overrides):
    page = client.get(f"/uploads/{upload_id}")
    form = {
        "csrf_token": csrf_from(page.text),
        "counterparty": "Pinegrove Meridian Corp.",
        "contract_type": "equipment lease",
        "services": "Lease of two bedside patient-monitoring systems",
        "start_date": "2024-12-01",
        "end_date": "2026-11-30",
        "auto_renew": "no",
        "notice_period_days": "",
        "value": "81,600.00",
        "title": "",
        "department_id": str(CARDIOLOGY),
    }
    form.update(overrides)
    return {k: v for k, v in form.items() if v is not None}


# --- Upload ------------------------------------------------------------------------------


def test_upload_form_offers_only_the_users_own_department(monkeypatch, store):
    html = _client(monkeypatch, "employee").get("/uploads/new").text

    assert 'enctype="multipart/form-data"' in html
    assert "Synthetic Cardiology" in html and "Synthetic Radiology" not in html
    assert "<script" not in html


def test_upload_saves_the_file_and_reads_the_fields(monkeypatch, store, tmp_path):
    client = _client(monkeypatch, "employee")
    response = _upload(client)

    assert response.status_code == 303
    assert response.headers["location"] == "/uploads/1"
    row = store.rows[1]
    # the stored name is generated; the browser's file name is only displayed
    assert re.fullmatch(r"uploads/\d{4}/\d{2}/[0-9a-f]{32}\.pdf", row["stored_path"])
    assert (tmp_path / row["stored_path"]).read_bytes() == SAMPLE.read_bytes()
    assert row["original_filename"] == "Pinegrove lease.pdf"
    # extraction ran after the response (TestClient runs background tasks)
    assert row["status"] == "Needs review"
    assert row["counterparty"] == "Pinegrove Meridian Corp."
    assert row["value"] == Decimal("81600.00")
    assert row["end_date"] == date(2026, 11, 30)


def test_review_page_shows_fields_confidence_and_the_pdf(monkeypatch, store):
    client = _client(monkeypatch, "employee")
    _upload(client)
    html = client.get("/uploads/1").text

    assert 'value="Pinegrove Meridian Corp."' in html
    assert 'value="2026-11-30"' in html
    assert "Found" in html and "From the PDF" in html
    assert '<iframe class="pdf-frame" src="/uploads/1/pdf"' in html
    assert client.get("/uploads/1/pdf").headers["content-type"] == "application/pdf"
    assert "Pinegrove" in client.get("/uploads/1/text").text


@pytest.mark.parametrize("key, department", [("employee", RADIOLOGY), ("head", RADIOLOGY)])
def test_department_roles_cannot_upload_to_another_department(monkeypatch, store, key, department):
    response = _upload(_client(monkeypatch, key), department_id=department)

    assert response.status_code == 400
    assert "Choose a department" in response.text
    assert store.rows == {}


def test_global_role_can_upload_to_any_department(monkeypatch, store):
    assert _upload(_client(monkeypatch, "finance"), department_id=RADIOLOGY).status_code == 303


def test_a_file_that_is_not_a_pdf_is_refused(monkeypatch, store):
    response = _upload(_client(monkeypatch, "employee"), data=b"hello, not a pdf")

    assert response.status_code == 400
    assert "not a PDF" in response.text


def test_the_same_file_twice_is_refused(monkeypatch, store):
    client = _client(monkeypatch, "employee")
    _upload(client)
    response = _upload(client)

    assert response.status_code == 409
    assert "already been uploaded (upload #1)" in response.text


def test_a_duplicate_in_another_department_does_not_reveal_the_upload(monkeypatch, store):
    _upload(_client(monkeypatch, "employee"))
    response = _upload(_client(monkeypatch, "employee_rad"), department_id=RADIOLOGY)

    assert response.status_code == 409
    assert "#1" not in response.text


def test_upload_needs_a_csrf_token(monkeypatch, store):
    assert _upload(_client(monkeypatch, "employee"), csrf=False).status_code == 403


def test_oversized_upload_is_refused_before_it_is_read(monkeypatch, store):
    monkeypatch.setattr(main, "MAX_UPLOAD_REQUEST_BYTES", 1000)
    response = _upload(_client(monkeypatch, "employee"))

    assert response.status_code == 413
    assert store.rows == {}


def test_file_over_the_limit_is_refused_by_the_route_too(monkeypatch, store):
    monkeypatch.setattr(uploads, "MAX_UPLOAD_BYTES", 100)
    response = _upload(_client(monkeypatch, "employee"))

    assert response.status_code == 413
    assert "larger than 25 MB" in response.text


def test_unreadable_pdf_fails_with_a_message_and_can_be_retried(monkeypatch, store):
    client = _client(monkeypatch, "employee")
    _upload(client, data=b"%PDF-1.4 not really a pdf")

    assert store.rows[1]["status"] == "Failed"
    html = client.get("/uploads/1").text
    assert "could not be opened as a PDF" in html and "Try again" in html

    page = client.get("/uploads/1")
    response = client.post("/uploads/1/retry", data={"csrf_token": csrf_from(page.text)},
                           follow_redirects=False)
    assert response.status_code == 303
    assert store.rows[1]["status"] == "Failed"  # retried, and failed again the same way


def test_unexpected_extraction_errors_mark_the_upload_failed(monkeypatch, store):
    def boom(path, departments):
        raise ValueError("bug")

    monkeypatch.setattr(uploads, "extract_pdf", boom)
    _upload(_client(monkeypatch, "employee"))

    assert store.rows[1]["status"] == "Failed"
    assert "could not be processed" in store.rows[1]["extraction_error"]


# --- Visibility ------------------------------------------------------------------------------


@pytest.mark.parametrize("url", ["/uploads/1", "/uploads/1/pdf", "/uploads/1/text"])
def test_another_departments_upload_is_404(monkeypatch, store, url):
    _upload(_client(monkeypatch, "employee"))

    assert _client(monkeypatch, "employee_rad").get(url).status_code == 404
    assert _client(monkeypatch, "nodept").get(url).status_code == 404


def test_upload_list_shows_only_visible_uploads(monkeypatch, store):
    _upload(_client(monkeypatch, "employee"))

    assert "Pinegrove lease.pdf" in _client(monkeypatch, "head").get("/uploads").text
    assert "Pinegrove lease.pdf" in _client(monkeypatch, "legal").get("/uploads").text
    assert "Pinegrove lease.pdf" not in _client(monkeypatch, "employee_rad").get("/uploads").text


def test_upload_list_filters_by_status(monkeypatch, store):
    client = _client(monkeypatch, "employee")
    _upload(client)

    assert "Pinegrove lease.pdf" in client.get("/uploads?status=needs-review").text
    assert "Pinegrove lease.pdf" not in client.get("/uploads?status=approved").text
    assert client.get("/uploads?status=deleted").status_code == 404


# --- Approve ---------------------------------------------------------------------------------


def test_department_head_approves_and_the_contract_is_created(monkeypatch, store):
    _upload(_client(monkeypatch, "employee"))
    head = _client(monkeypatch, "head")
    assert "Approve and add contract" in head.get("/uploads/1").text

    response = head.post("/uploads/1/approve", data=_review_form(head, 1), follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/contracts/100"
    contract = store.contracts[100]
    assert contract["value"] == Decimal("81600.00")
    assert contract["title"] == "Pinegrove Meridian Corp., equipment lease"
    assert contract["pdf_path"] == store.rows[1]["stored_path"]
    assert store.rows[1]["status"] == "Approved"


def test_approval_fills_in_the_reviewers_corrections(monkeypatch, store):
    _upload(_client(monkeypatch, "employee"))
    head = _client(monkeypatch, "head")
    form = _review_form(head, 1, value="$90,000", auto_renew="yes", notice_period_days="45")

    head.post("/uploads/1/approve", data=form)

    assert store.contracts[100]["value"] == Decimal("90000")
    assert store.contracts[100]["auto_renew"] is True
    assert store.contracts[100]["notice_period_days"] == 45


def test_approve_with_missing_fields_shows_errors_and_creates_nothing(monkeypatch, store):
    _upload(_client(monkeypatch, "employee"))
    head = _client(monkeypatch, "head")
    form = _review_form(head, 1, counterparty="", value="", end_date="2020-01-01")

    response = head.post("/uploads/1/approve", data=form)

    assert response.status_code == 400
    assert "Required before approval" in response.text
    assert "on or after the start date" in response.text
    assert store.contracts == {}
    assert store.rows[1]["status"] == "Needs review"


@pytest.mark.parametrize("key", ["employee", "finance"])
def test_employee_and_finance_cannot_approve(monkeypatch, store, key):
    _upload(_client(monkeypatch, "admin"), department_id=CARDIOLOGY)
    client = _client(monkeypatch, key)
    assert "Approve and add contract" not in client.get("/uploads/1").text

    response = client.post("/uploads/1/approve", data=_review_form(client, 1))

    assert response.status_code == 403
    assert "cannot approve" in response.text
    assert store.contracts == {}


def test_nobody_approves_their_own_upload(monkeypatch, store):
    admin = _client(monkeypatch, "admin")
    _upload(admin)

    response = admin.post("/uploads/1/approve", data=_review_form(admin, 1))

    assert response.status_code == 403
    assert store.contracts == {}


def test_head_cannot_approve_into_another_department(monkeypatch, store):
    _upload(_client(monkeypatch, "employee"))
    head = _client(monkeypatch, "head")

    response = head.post("/uploads/1/approve",
                         data=_review_form(head, 1, department_id=str(RADIOLOGY)))

    assert response.status_code == 400
    assert store.contracts == {}


def test_an_approved_upload_cannot_be_approved_again(monkeypatch, store):
    _upload(_client(monkeypatch, "employee"))
    head = _client(monkeypatch, "head")
    form = _review_form(head, 1)
    head.post("/uploads/1/approve", data=form)

    assert head.post("/uploads/1/approve", data=form).status_code == 403
    assert len(store.contracts) == 1


# --- Save and reject ---------------------------------------------------------------------------


def test_uploader_can_save_corrections_but_not_approve(monkeypatch, store):
    client = _client(monkeypatch, "employee")
    _upload(client)

    response = client.post("/uploads/1/save", data=_review_form(client, 1, counterparty="Pinegrove Corp."),
                           follow_redirects=False)

    assert response.status_code == 303
    assert store.rows[1]["counterparty"] == "Pinegrove Corp."
    assert "Changes saved" in client.get("/uploads/1?saved=1").text


def test_save_allows_blank_fields_but_checks_formats(monkeypatch, store):
    client = _client(monkeypatch, "employee")
    _upload(client)

    ok = client.post("/uploads/1/save", data=_review_form(client, 1, value=""), follow_redirects=False)
    bad = client.post("/uploads/1/save", data=_review_form(client, 1, value="lots"))

    assert ok.status_code == 303 and store.rows[1]["value"] is None
    assert bad.status_code == 400 and "Enter an amount" in bad.text


def test_others_cannot_save(monkeypatch, store):
    _upload(_client(monkeypatch, "employee"))
    finance = _client(monkeypatch, "finance")

    assert finance.post("/uploads/1/save", data=_review_form(finance, 1)).status_code == 403


def test_reject_needs_a_reason_and_a_reviewer(monkeypatch, store):
    _upload(_client(monkeypatch, "employee"))
    head = _client(monkeypatch, "head")
    token = csrf_from(head.get("/uploads/1").text)

    short = head.post("/uploads/1/reject", data={"csrf_token": token, "reason": "no"})
    assert short.status_code == 400 and store.rows[1]["status"] == "Needs review"

    done = head.post("/uploads/1/reject", data={"csrf_token": token, "reason": "Wrong file uploaded"},
                     follow_redirects=False)
    assert done.status_code == 303
    assert store.rows[1]["status"] == "Rejected"
    assert "Wrong file uploaded" in head.get("/uploads/1").text


def test_uploader_cannot_reject(monkeypatch, store):
    client = _client(monkeypatch, "employee")
    _upload(client)
    token = csrf_from(client.get("/uploads/1").text)

    response = client.post("/uploads/1/reject", data={"csrf_token": token, "reason": "Changed my mind"})

    assert response.status_code == 403


# --- Dashboard and navigation --------------------------------------------------------------------


def test_dashboard_shows_the_review_queue_count(monkeypatch):
    client = logged_in_client(monkeypatch, "head")
    monkeypatch.setattr(main, "count_uploads_awaiting_review", lambda u: 3)

    html = client.get("/").text

    assert "<strong>3</strong> uploaded contracts waiting for your review" in html
    assert 'href="/uploads?view=review"' in html
    assert "waiting for approval" not in html


def test_navigation_links_to_uploads(monkeypatch, store):
    html = _client(monkeypatch, "employee").get("/uploads").text

    nav = html[html.index('<nav class="app-nav"') : html.index("</nav>")]
    assert '<a href="/uploads">Uploads</a>' in nav
    assert "Upload a contract" not in nav  # the Uploads page has the upload button instead
    assert 'class="btn btn-primary" href="/uploads/new">Upload a contract</a>' in html


# --- Form parsing ---------------------------------------------------------------------------------

DEPTS = [{"department_id": CARDIOLOGY, "name": "Synthetic Cardiology"}]


def _parse(strict=True, **overrides):
    form = {
        "counterparty": "  Acme   Inc. ", "contract_type": "supplies", "services": "Gloves",
        "start_date": "2026-01-01", "end_date": "2026-12-31", "auto_renew": "yes",
        "notice_period_days": "30", "value": "USD 1,234.50", "title": "",
        "department_id": str(CARDIOLOGY),
    }
    form.update(overrides)
    return uploads.parse_review_form(form, DEPTS, strict)


def test_parse_cleans_and_converts_every_field():
    fields, department_id, errors = _parse()

    assert errors == {}
    assert department_id == CARDIOLOGY
    assert fields["counterparty"] == "Acme Inc."
    assert fields["value"] == Decimal("1234.50")
    assert fields["start_date"] == date(2026, 1, 1)
    assert fields["auto_renew"] is True and fields["notice_period_days"] == 30
    assert fields["title"] == "Acme Inc., supplies"


@pytest.mark.parametrize(
    "overrides, field",
    [
        ({"value": "-5"}, "value"),
        ({"value": "1.234"}, "value"),
        ({"value": "99999999999"}, "value"),
        ({"notice_period_days": "-1"}, "notice_period_days"),
        ({"notice_period_days": "ten"}, "notice_period_days"),
        ({"contract_type": "pizza"}, "contract_type"),
        ({"start_date": "2026-02-30"}, "start_date"),
        ({"auto_renew": "maybe"}, "auto_renew"),
        ({"department_id": str(RADIOLOGY)}, "department_id"),
        ({"counterparty": "x" * 201}, "counterparty"),
    ],
)
def test_parse_rejects_bad_values(overrides, field):
    _, _, errors = _parse(**overrides)

    assert field in errors


def test_notice_is_cleared_when_the_contract_does_not_renew():
    fields, _, errors = _parse(auto_renew="no", notice_period_days="30")

    assert errors == {} and fields["notice_period_days"] is None


def test_strict_parse_requires_fields_save_does_not():
    blank = {k: "" for k in ("counterparty", "contract_type", "services", "start_date",
                             "end_date", "auto_renew", "value")}

    _, _, strict_errors = _parse(True, **blank)
    _, _, save_errors = _parse(False, **blank)

    assert set(strict_errors) == set(blank)
    assert save_errors == {}


@pytest.mark.parametrize(
    "name, expected",
    [("C:\\Users\\me\\contract.pdf", "contract.pdf"), ("../../etc/x.pdf", "x.pdf"), ("", "contract.pdf")],
)
def test_browser_file_names_are_reduced_to_a_display_name(name, expected):
    assert uploads._clean_filename(name) == expected


# --- Dashboard banners and the review queue -------------------------------------------------------


def _dashboard(monkeypatch, key, *, review=0, mine=0):
    client = logged_in_client(monkeypatch, key)
    monkeypatch.setattr(main, "count_uploads_awaiting_review", lambda u: review)
    monkeypatch.setattr(main, "count_my_uploads_awaiting_review", lambda u: mine)
    return client.get("/").text


def test_admin_with_only_their_own_pending_upload_sees_only_the_my_uploads_banner(monkeypatch):
    html = _dashboard(monkeypatch, "admin", review=0, mine=1)

    assert 'id="awaiting-review"' not in html
    assert "<strong>1</strong> of your uploads is waiting for approval" in html
    assert 'href="/uploads?view=mine&amp;status=needs-review"' in html


def test_both_banners_show_when_both_counts_are_set(monkeypatch):
    html = _dashboard(monkeypatch, "legal", review=2, mine=3)

    assert "<strong>2</strong> uploaded contracts waiting for your review" in html
    assert "<strong>3</strong> of your uploads are waiting for approval" in html


def test_no_banner_when_nothing_is_waiting(monkeypatch):
    html = _dashboard(monkeypatch, "head")

    assert 'id="awaiting-review"' not in html and 'id="my-awaiting"' not in html


def test_employee_sees_the_my_uploads_banner_but_never_a_review_banner(monkeypatch):
    html = _dashboard(monkeypatch, "employee", review=0, mine=1)

    assert 'id="awaiting-review"' not in html and 'id="my-awaiting"' in html


def test_uploads_page_has_one_filter_row_and_no_view_tabs(monkeypatch, store):
    html = _client(monkeypatch, "employee").get("/uploads").text

    for label in ("All", "Waiting for approval", "Approved", "Rejected", "Problems"):
        assert f">{label}</a>" in html
    assert "My uploads</a>" not in html and "Review queue" not in html
    assert ">Processing</a>" not in html and ">Failed</a>" not in html
    assert "Only my uploads" in html


def test_waiting_for_approval_means_the_review_queue_only_for_reviewers(monkeypatch, store):
    assert 'href="/uploads?view=review"' in _client(monkeypatch, "head").get("/uploads").text
    assert 'href="/uploads?view=review"' in _client(monkeypatch, "admin").get("/uploads").text
    for key in ("employee", "finance"):
        html = _client(monkeypatch, key).get("/uploads").text
        assert 'href="/uploads?view=review"' not in html
        assert 'href="/uploads?status=needs-review"' in html


def test_problems_filter_shows_processing_and_failed_only(monkeypatch, store):
    for i, status in enumerate(("Processing", "Failed", "Needs review", "Approved"), start=1):
        _add_upload(store, i, USERS["employee"]["user_id"], CARDIOLOGY, status=status)

    html = _client(monkeypatch, "employee").get("/uploads?status=problems").text

    assert "/uploads/1" in html and "/uploads/2" in html
    assert "/uploads/3" not in html and "/uploads/4" not in html


def test_old_status_links_still_work(monkeypatch, store):
    client = _client(monkeypatch, "employee")
    for slug in ("needs-review", "processing", "failed", "approved", "rejected", "problems"):
        assert client.get(f"/uploads?status={slug}").status_code == 200
    assert client.get("/uploads?status=nonsense").status_code == 404


def test_mine_only_link_toggles_and_keeps_the_status(monkeypatch, store):
    client = _client(monkeypatch, "employee")

    off = client.get("/uploads?status=approved").text
    on = client.get("/uploads?view=mine&status=approved").text

    assert 'aria-checked="false"' in off and 'href="/uploads?view=mine&amp;status=approved"' in off
    assert 'aria-checked="true"' in on and 'href="/uploads?status=approved"' in on


def test_review_queue_has_no_mine_toggle(monkeypatch, store):
    assert "Only my uploads" not in _client(monkeypatch, "admin").get("/uploads?view=review").text


@pytest.mark.parametrize("key", ["employee", "finance", "nodept"])
def test_review_queue_is_404_for_roles_that_cannot_approve(monkeypatch, store, key):
    assert _client(monkeypatch, key).get("/uploads?view=review").status_code == 404


def test_unknown_view_is_404(monkeypatch, store):
    assert _client(monkeypatch, "admin").get("/uploads?view=everyone").status_code == 404


def _add_upload(store, upload_id, uploaded_by, department_id, status="Needs review"):
    store.rows[upload_id] = dict(
        upload_id=upload_id, original_filename=f"file{upload_id}.pdf", status=status,
        uploaded_by=uploaded_by, department_id=department_id,
        department=DEPT_NAMES[department_id], uploaded_by_name="Someone",
        uploaded_at=datetime(2026, 12, 5, 10, 0), counterparty=None,
    )


def test_review_queue_lists_only_what_the_user_may_approve(monkeypatch, store):
    _add_upload(store, 1, USERS["admin"]["user_id"], CARDIOLOGY)       # admin's own
    _add_upload(store, 2, USERS["employee"]["user_id"], CARDIOLOGY)    # someone else's
    _add_upload(store, 3, USERS["employee_rad"]["user_id"], RADIOLOGY) # another department
    _add_upload(store, 4, USERS["employee"]["user_id"], CARDIOLOGY, status="Approved")

    admin = _client(monkeypatch, "admin").get("/uploads?view=review").text
    head = _client(monkeypatch, "head").get("/uploads?view=review").text

    assert "/uploads/1" not in admin and "/uploads/2" in admin and "/uploads/3" in admin
    assert "/uploads/4" not in admin
    # The head may approve the admin's Cardiology upload, but not another department's.
    assert "/uploads/1" in head and "/uploads/2" in head and "/uploads/3" not in head


def test_my_uploads_view_lists_only_the_users_own(monkeypatch, store):
    _add_upload(store, 1, USERS["admin"]["user_id"], CARDIOLOGY)
    _add_upload(store, 2, USERS["employee"]["user_id"], CARDIOLOGY)

    html = _client(monkeypatch, "admin").get("/uploads?view=mine").text

    assert "/uploads/1" in html and "/uploads/2" not in html


def test_own_upload_page_says_someone_else_must_approve(monkeypatch, store):
    _add_upload(store, 1, USERS["admin"]["user_id"], CARDIOLOGY)
    store.rows[1].update(extraction_details="{}", extracted_text="", page_count=1, stored_path="x",
                         extraction_method="text", extraction_error=None, reviewed_by=None,
                         reviewed_by_name=None, reviewed_at=None, rejection_reason=None,
                         contract_id=None, **{f: None for f in queries.UPLOAD_FIELDS})

    html = _client(monkeypatch, "admin").get("/uploads/1").text

    assert "You uploaded this, so someone else must approve it." in html
    assert "Approve and add contract" not in html


# --- A file can only become one contract -------------------------------------------------------


def _sample_sha():
    return hashlib.sha256(SAMPLE.read_bytes()).hexdigest()


def test_uploading_a_file_that_is_already_a_contract_is_refused_and_names_the_contract(monkeypatch, store):
    store.contracts[7] = {"department_id": CARDIOLOGY, "file_sha256": _sample_sha()}

    response = _upload(_client(monkeypatch, "employee"))

    assert response.status_code == 409
    assert "This file is already in the system as contract #7." in response.text
    assert store.rows == {}  # nothing was saved


def test_the_contract_number_is_hidden_when_the_user_may_not_see_that_contract(monkeypatch, store):
    store.contracts[7] = {"department_id": RADIOLOGY, "file_sha256": _sample_sha()}

    response = _upload(_client(monkeypatch, "employee"))  # a Cardiology employee

    assert response.status_code == 409
    assert "This file is already in the system." in response.text
    assert "#7" not in response.text


def test_approval_that_hits_the_database_constraint_shows_a_message_and_changes_nothing(monkeypatch, store):
    _upload(_client(monkeypatch, "employee"))
    store.contracts[7] = {"department_id": CARDIOLOGY, "file_sha256": _sample_sha()}  # appeared meanwhile
    head = _client(monkeypatch, "head")

    response = head.post("/uploads/1/approve", data=_review_form(head, 1), follow_redirects=False)

    assert response.status_code == 409
    assert "This file is already in the system as contract #7. Reject this upload instead." in response.text
    assert store.rows[1]["status"] == "Needs review" and len(store.contracts) == 1


def test_a_different_file_is_not_blocked(monkeypatch, store):
    store.contracts[7] = {"department_id": CARDIOLOGY, "file_sha256": "0" * 64}

    assert _upload(_client(monkeypatch, "employee")).status_code == 303
