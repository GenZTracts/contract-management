import csv
import re
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from app import main
from db.queries import ANSWER_KEY_CSV, list_contracts_for_table

client = TestClient(main.app)


def _csv_rows():
    with open(ANSWER_KEY_CSV, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_page_shows_only_the_five_columns():
    response = client.get("/contracts")
    assert response.status_code == 200
    for header in ("Department", "Contract type", "Vendor", "End date", "Value"):
        assert f">{header}</th>" in response.text
    assert len(re.findall(r"<th[ >]", response.text)) == 5
    for hidden in ("auto_renew", "notice_period", "filename", "approval", ".pdf"):
        assert hidden not in response.text.lower()


def test_row_count_matches_csv():
    rows = list_contracts_for_table()
    assert len(rows) == len(_csv_rows())
    assert client.get("/contracts").text.count("<tr>") == len(rows) + 1  # + header


def test_sorted_by_end_date_soonest_first():
    end_dates = [c["end_date"] for c in list_contracts_for_table()]
    assert end_dates == sorted(end_dates)
    assert end_dates[0] == min(date.fromisoformat(r["end_date"]) for r in _csv_rows())


def test_same_end_date_ordered_by_vendor(tmp_path):
    p = tmp_path / "k.csv"
    p.write_text(
        "filename,counterparty,contract_type,services,start_date,end_date,"
        "auto_renew,notice_period_days,value,department,has_approval_page\n"
        "a.pdf,Zeta Co,lease,x,2024-01-01,2026-05-01,no,,100,Synthetic A,no\n"
        "b.pdf,Alpha Co,lease,x,2024-01-01,2026-05-01,no,,200,Synthetic B,no\n"
        "c.pdf,Mid Co,lease,x,2024-01-01,2026-01-01,no,,300,Synthetic C,no\n",
        encoding="utf-8",
    )
    vendors = [c["vendor"] for c in list_contracts_for_table(p)]
    assert vendors == ["Mid Co", "Alpha Co", "Zeta Co"]


def test_known_row_is_formatted():
    text = client.get("/contracts").text
    assert "Synthetic Cardiology" in text
    assert "Pinegrove Meridian Corp." in text
    assert "$81,600.00" in text
    assert "2026-11-30" in text


def test_missing_csv_returns_empty_list():
    assert list_contracts_for_table(Path("does_not_exist.csv")) == []


def test_empty_message_when_no_contracts(monkeypatch):
    monkeypatch.setattr(main, "list_contracts_for_table", lambda: [])
    response = client.get("/contracts")
    assert response.status_code == 200
    assert "No contracts found" in response.text


def test_banking_stylesheet_linked_and_no_javascript():
    text = client.get("/contracts").text
    assert "css/banking.css" in text
    assert "<script" not in text.lower()
