# ruff: noqa: F811 - tests take the imported "db" fixture by name
"""Uploading a contract PDF: who may, what is read, and what gets added."""

import hashlib
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app import main
from app import uploads as upload_pages
from app.contract_reader import pdf_text, read_fields
from db import auth_queries, queries
from db import uploads as store
from tests.test_contract_detail import (
    CONTRACT_ADMIN,
    FINANCE,
    LEGAL,
    MANAGER,
    SUPERVISOR,
    USER_ADMIN,
    VP,
    Connection,
    Cursor,
    client_for as detail_client_for,
    db,  # noqa: F401 - the fixture
    row,
)

SAMPLES = Path(__file__).resolve().parent.parent / "sample_contracts"
SAMPLE = (SAMPLES / "c01_equipment_lease_pinegrove.pdf").read_bytes()
# May not add a contract at all.
CANNOT_UPLOAD = [LEGAL, FINANCE, USER_ADMIN]
CSRF = r'name="csrf_token" value="([^"]+)"'


def client_for(monkeypatch, user):
    monkeypatch.setattr(upload_pages, "current_user", lambda request: user)
    return detail_client_for(monkeypatch, user)


class InsertingCursor(Cursor):
    """SQLite says RETURNING where SQL Server says OUTPUT INSERTED."""

    def execute(self, sql, *params):
        if "OUTPUT INSERTED.contract_id " in sql:
            sql = sql.replace("OUTPUT INSERTED.contract_id ", "")
            sql += " RETURNING contract_id"
        return super().execute(sql, *params)


class InsertingConnection(Connection):
    def cursor(self):
        return InsertingCursor(self.db)


@pytest.fixture(autouse=True)
def folder(db, tmp_path, monkeypatch):
    # These modules open their own connections: point them at the test database too.
    for module in (store, auth_queries):
        monkeypatch.setattr(module, "get_connection", lambda: Connection(db))
    monkeypatch.setattr(queries, "get_connection", lambda: InsertingConnection(db))
    monkeypatch.setenv("PDF_BASE_DIR", str(tmp_path))
    return tmp_path


def blank_pdf():
    """A valid one-page PDF with no text, like a scan before OCR."""
    return b"""%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj
3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]>>endobj
trailer<</Root 1 0 R>>
%%EOF"""


# --- Reading -------------------------------------------------------------------


def test_the_reader_agrees_with_the_answer_key_on_every_text_sample():
    key = (SAMPLES / "answer_key.csv").read_text(encoding="utf-8")
    read = 0
    for line in key.splitlines()[1:]:
        name = line.split(",")[0]
        text = pdf_text((SAMPLES / name).read_bytes())
        if len(text) < 30:
            continue  # a scan: needs OCR, not set up yet
        start, end = re.findall(r"\d{4}-\d{2}-\d{2}", line)
        value = re.search(r",(\d+),Synthetic ", line).group(1)
        vendor = line.split(",")[1]
        assert read_fields(text) == {
            "vendor": vendor,
            "start_date": date.fromisoformat(start),
            "end_date": date.fromisoformat(end),
            "value": Decimal(value),
        }, name
        read += 1
    assert read == 14


def test_what_is_not_stated_is_left_empty_not_guessed():
    text = "Signed: 3 May 2026. The Hospital pays $500.00 per month."
    assert set(read_fields(text).values()) == {None}


def test_an_impossible_date_is_ignored():
    assert read_fields("Effective date: February 31, 2026.")["start_date"] is None


# --- The file -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"just text", "not a PDF"),
        (b"%PDF-1.4 broken", "could not be opened"),
    ],
)
def test_bad_files_are_refused(db, folder, monkeypatch, data, message):
    r = send_new(client_for(monkeypatch, CONTRACT_ADMIN), data)
    assert r.status_code == 400 and message in r.text
    assert not (folder / "uploads").exists()


def test_a_file_over_the_limit_is_refused(db, monkeypatch):
    monkeypatch.setattr(upload_pages, "MAX_BYTES", 100)
    r = send_new(client_for(monkeypatch, CONTRACT_ADMIN))
    assert r.status_code == 413 and "larger than" in r.text


def test_a_pdf_without_text_asks_the_person_to_type(db, monkeypatch):
    page = send_new(client_for(monkeypatch, CONTRACT_ADMIN), blank_pdf()).text
    assert "is a scan" in page and 'name="start_date" required value=""' in page


def test_a_forged_token_is_refused(db, folder, monkeypatch):
    client = client_for(monkeypatch, CONTRACT_ADMIN)
    assert send_new(client, csrf="forged.value").status_code == 403
    assert not (folder / "uploads").exists()


def test_signed_out_goes_to_login(db, monkeypatch):
    client = client_for(monkeypatch, None)
    r = client.post("/contracts/upload", data={"csrf_token": "x"})
    assert r.status_code == 303 and r.headers["location"] == "/login"


@pytest.mark.parametrize("digest", ["../../secrets", "0" * 64])
def test_only_a_file_that_was_uploaded_can_be_added(db, monkeypatch, digest):
    client = client_for(monkeypatch, CONTRACT_ADMIN)
    before = count(db)
    assert save_new(client, file=digest).status_code == 400
    assert count(db) == before


def test_a_contract_page_has_no_upload_button(db, monkeypatch):
    client = client_for(monkeypatch, CONTRACT_ADMIN)
    page = client.get("/contracts/3").text
    assert "Upload contract" not in page and "multipart/form-data" not in page
    assert client.post("/contracts/3/upload", data={}).status_code == 404


# --- Uploading a new contract from the Contracts tab ----------------------------


def send_new(client, data=SAMPLE, csrf=None):
    page = client.get("/contracts").text
    return client.post(
        "/contracts/upload",
        data={"csrf_token": csrf or re.search(CSRF, page).group(1)},
        files={"file": ("lease.pdf", data, "application/pdf")},
    )


def save_new(client, **changes):
    page = client.get("/contracts").text
    form = {
        "csrf_token": re.search(CSRF, page).group(1),
        "file": hashlib.sha256(SAMPLE).hexdigest(),
        "title": "New lease",
        "vendor": "Echo Vendor",
        "contract_type": "Equipment lease",
        "services": "Synthetic monitors",
        "department_id": "2",
        "start_date": "2024-12-01",
        "end_date": "2026-11-30",
        "value": "81600.00",
        **changes,
    }
    return client.post("/contracts/upload/new", data=form)


def count(db):
    return db.execute("SELECT COUNT(*) FROM contracts").fetchone()[0]


def test_only_uploading_roles_get_the_button_on_the_contracts_tab(db, monkeypatch):
    for user in (CONTRACT_ADMIN, MANAGER, VP, SUPERVISOR):
        page = client_for(monkeypatch, user).get("/contracts").text
        assert 'action="/contracts/upload"' in page and "Upload contract" in page
    for user in CANNOT_UPLOAD:
        other = client_for(monkeypatch, user).get("/contracts").text
        assert "Upload contract" not in other


@pytest.mark.parametrize("user", CANNOT_UPLOAD)
def test_other_roles_cannot_read_review_or_add(db, folder, monkeypatch, user):
    client = client_for(monkeypatch, user)
    before = count(db)
    files = {"file": ("a.pdf", SAMPLE, "application/pdf")}
    r = client.post("/contracts/upload", data={"csrf_token": "x"}, files=files)
    assert r.status_code == 403 and "Check what was read" not in r.text
    assert client.post("/contracts/upload/new", data={}).status_code == 403
    assert count(db) == before and not (folder / "uploads").exists()
    with pytest.raises(PermissionError):
        store.add_contract(user, 1, {}, "uploads/x.pdf")


def test_the_contract_admin_reviews_then_adds_a_draft(db, monkeypatch):
    client = client_for(monkeypatch, CONTRACT_ADMIN)
    before = count(db)
    review = send_new(client).text
    for text in ('value="2024-12-01"', 'value="2026-11-30"', 'value="81600.00"'):
        assert text in review
    assert count(db) == before  # nothing is added until it is reviewed

    r = save_new(client)
    assert r.status_code == 303
    new_id = int(re.search(r"/contracts/(\d+)\?done=added", r.headers["location"])[1])
    saved = row(db, new_id)
    assert saved["status"] == "Draft" and saved["department_id"] == 2
    assert saved["vendor"] == "Echo Vendor" and saved["start_date"] == "2024-12-01"
    assert saved["created_by"] == CONTRACT_ADMIN["user_id"]
    assert client.get(f"/contracts/{new_id}/pdf").content == SAMPLE
    assert "Echo Vendor" in client.get("/contracts").text

    assert save_new(client).status_code == 409  # the same file again
    assert count(db) == before + 1


@pytest.mark.parametrize(
    "changes",
    [{"vendor": ""}, {"department_id": "999"}, {"value": "lots"}, {"end_date": ""}],
)
def test_an_incomplete_review_adds_nothing(db, monkeypatch, changes):
    client = client_for(monkeypatch, CONTRACT_ADMIN)
    send_new(client)
    before = count(db)
    r = save_new(client, **changes)
    assert r.status_code == 400 and "Check what was read" in r.text
    assert count(db) == before


def test_reading_the_same_file_again_does_not_write_over_it(db, monkeypatch):
    client = client_for(monkeypatch, CONTRACT_ADMIN)
    assert send_new(client).status_code == 200

    def locked(*args):
        raise PermissionError("the file is open somewhere else")

    monkeypatch.setattr(upload_pages.os, "replace", locked)
    again = send_new(client)
    assert again.status_code == 200 and 'value="81600.00"' in again.text


@pytest.mark.parametrize(
    ("today", "label"),
    [
        (date(2026, 1, 15), "Active"),
        (date(2026, 11, 10), "Coming due"),
        (date(2026, 12, 15), "Expired"),
    ],
)
def test_the_review_shows_the_vendor_and_status(db, monkeypatch, today, label):
    client = client_for(monkeypatch, CONTRACT_ADMIN)
    monkeypatch.setattr(main, "today", lambda: today)  # the sample ends 2026-11-30
    page = send_new(client).text
    assert 'value="Pinegrove Meridian Corp."' in page
    assert f">{label}</span>" in page.split("Check what was read")[1]


@pytest.mark.parametrize("user, own, other", [(SUPERVISOR, 1, 2), (MANAGER, 1, 2), (VP, 2, 1)])
def test_a_department_role_adds_only_into_its_own_department(db, monkeypatch, user, own, other):
    client = client_for(monkeypatch, user)
    before = count(db)
    review = send_new(client).text
    assert f'<option value="{own}"' in review and f'<option value="{other}"' not in review
    assert save_new(client, department_id=str(other)).status_code == 400
    assert count(db) == before
    assert save_new(client, department_id=str(own)).status_code == 303
    assert count(db) == before + 1


def test_the_contract_page_has_an_edit_button_for_those_who_can_edit(db, monkeypatch):
    for user, contract in ((CONTRACT_ADMIN, 3), (MANAGER, 1), (VP, 3)):
        page = client_for(monkeypatch, user).get(f"/contracts/{contract}").text
        assert 'href="#edit-title">Edit contract</a>' in page and 'id="edit-title"' in page
    for user in (SUPERVISOR, LEGAL, FINANCE):
        assert "Edit contract</a>" not in client_for(monkeypatch, user).get("/contracts/1").text
