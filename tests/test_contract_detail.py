from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app import main
from db.queries import get_contract, list_contracts_for_table

TODAY = date(2026, 6, 15)
HEADER = (
    "filename,counterparty,contract_type,services,start_date,end_date,"
    "auto_renew,notice_period_days,value,department,has_approval_page\n"
)
C01 = "c01_equipment_lease_pinegrove"  # Synthetic Cardiology in the sample data


def d(n):
    return (TODAY + timedelta(days=n)).isoformat()


def make_csv(tmp_path, rows):
    """rows: (id, vendor, start, end, value, dept, auto_renew, notice)"""
    lines = [
        f"{i}.pdf,{v},lease,Some services,{s},{e},{ar},{n},{val},{dept},yes"
        for i, v, s, e, val, dept, ar, n in rows
    ]
    p = tmp_path / "k.csv"
    p.write_text(HEADER + "\n".join(lines) + "\n", encoding="utf-8")
    return p


def login(fake_db, role="Admin", department=None, token="t"):
    uid = fake_db.add_user(
        f"{token}@example.test", "Synthetic Viewer", role=role, department=department
    )
    client = TestClient(main.app, follow_redirects=False)
    client.cookies.set("session", fake_db.start_session(uid, token))
    return client


# --- query -------------------------------------------------------------------


def test_get_contract_computes_term_money_and_progress(tmp_path):
    p = make_csv(
        tmp_path,
        [
            ("a", "Alpha", "2026-01-01", "2027-01-01", 1000, "Dept X", "no", ""),
            ("b", "Beta", d(-1), d(1), 3000, "Dept X", "no", ""),
            ("c", "Gamma", d(-1), d(1), 6000, "Dept Y", "no", ""),
        ],
    )
    a = get_contract("a", p, today=TODAY)
    assert a["term_days"] == 365 and a["term_months"] == 12
    assert a["days_remaining"] == (date(2027, 1, 1) - TODAY).days
    assert 0 < a["progress_pct"] < 100
    assert a["annual_value"].quantize(Decimal("0.01")) == Decimal(
        "1000.68"
    )  # 365.25-day year
    assert a["dept_share_pct"] == pytest.approx(25.0)  # 1000 of Dept X's 4000
    assert a["total_share_pct"] == pytest.approx(10.0)  # 1000 of 10000
    assert a["status"] == "Active" and a["cancel_by"] is None


def test_get_contract_progress_is_clamped(tmp_path):
    p = make_csv(
        tmp_path,
        [
            ("old", "Old", "2020-01-01", "2021-01-01", 1, "X", "no", ""),
            ("new", "New", d(10), d(100), 1, "X", "no", ""),
        ],
    )
    assert get_contract("old", p, today=TODAY)["progress_pct"] == 100.0
    new = get_contract("new", p, today=TODAY)
    assert new["progress_pct"] == 0.0 and new["days_until_start"] == 10


def test_get_contract_notice_deadline(tmp_path):
    p = make_csv(
        tmp_path,
        [
            ("late", "Late", "2020-01-01", d(20), 1, "X", "yes", 60),
            ("manual", "Manual", "2020-01-01", d(20), 1, "X", "no", 60),
            ("nonotice", "NoNotice", "2020-01-01", d(20), 1, "X", "yes", ""),
        ],
    )
    late = get_contract("late", p, today=TODAY)
    assert (
        late["cancel_by"] == TODAY + timedelta(days=-40)
        and late["notice_days_left"] == -40
    )
    assert get_contract("manual", p, today=TODAY)["cancel_by"] is None
    assert get_contract("nonotice", p, today=TODAY)["notice_period_days"] is None


def test_get_contract_hides_other_departments_and_unknown_ids(tmp_path):
    p = make_csv(
        tmp_path,
        [
            ("mine", "Mine", "2020-01-01", d(50), 1, "Dept X", "no", ""),
            ("theirs", "Theirs", "2020-01-01", d(50), 1, "Dept Y", "no", ""),
        ],
    )
    assert get_contract("mine", p, ["Dept X"], TODAY)["vendor"] == "Mine"
    assert get_contract("theirs", p, ["Dept X"], TODAY) is None
    assert get_contract("theirs", p, [], TODAY) is None
    assert get_contract("theirs", p, None, TODAY)["vendor"] == "Theirs"
    for bad in ("nope", "", "../../etc/passwd", "a' OR '1'='1", "mine.pdf"):
        assert get_contract(bad, p, None, TODAY) is None


def test_table_rows_carry_the_id_used_for_links():
    ids = {c["id"] for c in list_contracts_for_table()}
    assert C01 in ids and len(ids) == 20


# --- page --------------------------------------------------------------------


def test_detail_page_has_every_section(fake_db):
    text = login(fake_db).get(f"/contracts/{C01}").text
    for section in (
        "Overview",
        "Term and timeline",
        "Financials",
        "Renewal and notice",
        "Document",
    ):
        assert f'aria-label="{section}"' in text
    assert "Pinegrove Meridian Corp." in text and "Synthetic Cardiology" in text
    assert "$81,600.00" in text and "2024-12-01" in text and "2026-11-30" in text
    assert "Lease of two bedside patient-monitoring systems" in text
    assert f"{C01}.pdf" in text
    assert "&larr; All contracts" in text and 'href="/contracts"' in text
    assert "<script" not in text.lower()


def test_detail_page_for_an_ended_auto_renew_contract(fake_db):
    # c03 ended on 2026-02-28 and auto-renews, so it reads "ended" on any later date.
    text = login(fake_db).get("/contracts/c03_software_license_northcrest").text
    assert "Contract has ended" in text
    assert "Ended " in text and "days ago" in text
    assert "Yes" in text  # renews automatically
    assert "2026-02-28" in text


def test_table_vendors_link_to_their_detail_page(fake_db):
    text = login(fake_db).get("/contracts?per_page=100").text
    assert f'href="/contracts/{C01}"' in text
    assert text.count('class="vendor-link"') == 20


def test_detail_requires_login(fake_db):
    r = TestClient(main.app, follow_redirects=False).get(f"/contracts/{C01}")
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_other_department_looks_exactly_like_a_missing_contract(fake_db):
    employee = login(fake_db, "Employee", "Synthetic Radiology")  # C01 is Cardiology
    blocked = employee.get(f"/contracts/{C01}")
    missing = employee.get("/contracts/does-not-exist")
    assert blocked.status_code == missing.status_code == 404
    assert blocked.text == missing.text
    assert "Pinegrove" not in blocked.text
    assert "Contract not found" in blocked.text


def test_own_department_is_allowed_and_privileged_roles_see_all(fake_db):
    assert (
        login(fake_db, "Employee", "Synthetic Cardiology", "e1")
        .get(f"/contracts/{C01}")
        .status_code
        == 200
    )
    assert (
        login(fake_db, "Employee", None, "e2").get(f"/contracts/{C01}").status_code
        == 404
    )
    for i, role in enumerate(("Legal", "Finance", "Admin")):
        assert (
            login(fake_db, role, None, f"p{i}").get(f"/contracts/{C01}").status_code
            == 200
        )


def test_odd_ids_never_crash(fake_db):
    client = login(fake_db)
    for bad in ("%2e%2e%2fsecret", "a%27%20OR%20%271%27%3D%271", "x" * 500, "%00"):
        assert client.get(f"/contracts/{bad}").status_code in (404, 400)
