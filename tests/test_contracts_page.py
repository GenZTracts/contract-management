import csv
import re
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from app import main
from db.queries import ANSWER_KEY_CSV, list_contracts_for_table

client = TestClient(main.app)


def _contracts_table(html):
    start = html.index('<table class="bank-table"')
    return html[start : html.index("</table>", start)]


def _csv_rows():
    with open(ANSWER_KEY_CSV, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_page_shows_only_the_five_columns():
    response = client.get("/contracts")
    assert response.status_code == 200
    table = _contracts_table(response.text)
    for header in ("Department", "Contract type", "Vendor", "End date", "Value"):
        assert f">{header}</th>" in table
    assert len(re.findall(r"<th[ >]", table)) == 5
    for hidden in ("auto_renew", "notice_period", "filename", "approval", ".pdf"):
        assert hidden not in response.text.lower()


def test_row_count_matches_csv():
    rows = list_contracts_for_table()
    assert len(rows) == len(_csv_rows())
    assert (
        _contracts_table(client.get("/contracts").text).count("<tr>") == len(rows) + 1
    )  # + header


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
    monkeypatch.setattr(main, "list_contracts_for_table", lambda **kwargs: [])
    response = client.get("/contracts")
    assert response.status_code == 200
    assert "No contracts found" in response.text


def test_banking_stylesheet_linked_and_no_javascript():
    text = client.get("/contracts").text
    assert "css/banking.css" in text
    assert "<script" not in text.lower()


def _column(sort, order, field):
    return [c[field] for c in list_contracts_for_table(sort=sort, order=order)]


def test_every_column_sorts_ascending_and_descending():
    for field in ("department", "contract_type", "vendor", "end_date", "value"):
        asc = _column(field, "asc", field)
        desc = _column(field, "desc", field)
        key = (lambda v: v.lower()) if isinstance(asc[0], str) else (lambda v: v)
        assert asc == sorted(asc, key=key)
        assert desc == sorted(desc, key=key, reverse=True)


def test_value_sorts_as_a_number_not_text():
    values = _column("value", "asc", "value")
    assert values == sorted(values)  # Decimal compare; text order would differ


def test_invalid_sort_params_fall_back_to_default():
    default = list_contracts_for_table()
    assert list_contracts_for_table(sort="nope", order="sideways") == default
    response = client.get("/contracts?sort=services;DROP&order=up")
    assert response.status_code == 200


def test_page_respects_query_and_selects_current_choice():
    text = client.get("/contracts?sort=value&order=desc").text
    amounts = [
        float(m.replace(",", "")) for m in re.findall(r'value">\$([\d,.]+)<', text)
    ]
    assert amounts == sorted(amounts, reverse=True)
    assert '<option value="value" selected>' in text
    assert '<option value="desc" selected>' in text


def test_default_page_is_end_date_ascending():
    text = client.get("/contracts").text
    assert '<option value="end_date" selected>' in text
    assert '<option value="asc" selected>' in text


def test_sort_by_form_lists_all_columns_and_has_no_header_links():
    text = client.get("/contracts").text
    assert '<form method="get" action="/contracts"' in text
    for key in ("department", "contract_type", "vendor", "end_date", "value"):
        assert f'<option value="{key}"' in text
    assert '<option value="asc"' in text and '<option value="desc"' in text
    assert 'type="submit"' in text
    assert "sort-link" not in text
    assert "<script" not in text.lower()
