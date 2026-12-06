"""The sample loader stores each PDF's hash, so loaded contracts are covered by the constraint."""

import hashlib

from db import queries
from scripts import load_sample_contracts as loader

ROW = dict(
    filename="c01_equipment_lease_pinegrove.pdf", counterparty="Pinegrove Meridian Corp.",
    contract_type="equipment lease", services="Lease", start_date="2024-12-01",
    end_date="2026-11-30", auto_renew="no", notice_period_days="", value="81600.00",
    department="Synthetic Cardiology",
)


def test_loader_stores_the_sha256_of_the_pdf(monkeypatch):
    inserted = []
    monkeypatch.setattr(queries, "get_user_id_by_email", lambda cursor, email: 1)
    monkeypatch.setattr(queries, "contract_exists", lambda cursor, path: False)
    monkeypatch.setattr(queries, "get_department_id_by_name", lambda cursor, name: 1)
    monkeypatch.setattr(queries, "insert_contract", lambda cursor, **kw: inserted.append(kw) or 1)

    assert loader.load([ROW], cursor=None) == (1, 0)

    expected = hashlib.sha256((loader.ANSWER_KEY.parent / ROW["filename"]).read_bytes()).hexdigest()
    assert inserted[0]["file_sha256"] == expected
