import csv
import re

import pytest
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from app import main
from db.queries import ANSWER_KEY_CSV, list_contracts_for_table

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def _signed_in_admin(fake_db):
    uid = fake_db.add_user("admin@example.test", "Synthetic Admin", role="Admin")
    client.cookies.set("session", fake_db.start_session(uid))
    yield
    client.cookies.clear()


def _contracts_table(html):
    start = html.index('<table class="bank-table"')
    return html[start : html.index("</table>", start)]


def _csv_rows():
    with open(ANSWER_KEY_CSV, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_page_shows_only_the_chosen_columns():
    response = client.get("/contracts")
    assert response.status_code == 200
    table = _contracts_table(response.text)
    for header in (
        "Department",
        "Contract type",
        "Vendor",
        "End date",
        "Time left",
        "Status",
        "Value",
    ):
        assert re.search(rf">\s*{header}\s*<span", table)
    assert len(re.findall(r"<th[ >]", table)) == 7
    for hidden in ("auto_renew", "notice_period", "filename", "approval", ".pdf"):
        assert hidden not in response.text.lower()


def test_row_count_matches_csv():
    rows = list_contracts_for_table()
    assert len(rows) == len(_csv_rows())
    assert (
        _contracts_table(client.get("/contracts?per_page=100").text).count("<tr>")
        == len(rows) + 1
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
    text = client.get("/contracts?per_page=100").text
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


def test_page_respects_query_and_marks_the_sorted_column():
    text = client.get("/contracts?sort=value&order=desc").text
    amounts = [
        float(m.replace(",", "")) for m in re.findall(r'value">\$([\d,.]+)<', text)
    ]
    assert amounts == sorted(amounts, reverse=True)
    assert text.count('aria-sort="descending"') == 1
    assert "▼" in text
    # the sorted column's link flips to ascending; the others start ascending
    assert "/contracts?sort=value&amp;order=asc" in text
    assert "/contracts?sort=vendor&amp;order=asc" in text


def test_default_page_is_end_date_ascending():
    text = client.get("/contracts?per_page=100").text
    assert text.count('aria-sort="ascending"') == 1
    assert "/contracts?sort=end_date&amp;order=desc" in text


def test_every_column_heading_is_a_sort_link_and_there_is_no_sort_by_form():
    text = client.get("/contracts?per_page=100").text
    for key in (
        "department",
        "contract_type",
        "vendor",
        "end_date",
        "time_left",
        "status",
        "value",
    ):
        assert f"/contracts?sort={key}&amp;order=" in text
    assert text.count("⇅") == 6  # the six columns not currently sorted
    assert text.count("▲") == 1
    assert "Sort by" not in text
    assert '<form method="get"' not in text
    assert "<select" not in text
    assert "<script" not in text.lower()


def test_status_column_matches_the_end_date_rules(tmp_path):
    from datetime import timedelta

    today = date(2026, 6, 15)
    d = lambda n: (today + timedelta(days=n)).isoformat()  # noqa: E731
    p = tmp_path / "k.csv"
    p.write_text(
        "filename,counterparty,contract_type,services,start_date,end_date,"
        "auto_renew,notice_period_days,value,department,has_approval_page\n"
        f"a.pdf,A,lease,x,2020-01-01,{d(-1)},no,,1,Synthetic A,no\n"
        f"b.pdf,B,lease,x,2020-01-01,{d(0)},no,,1,Synthetic A,no\n"
        f"c.pdf,C,lease,x,2020-01-01,{d(30)},no,,1,Synthetic A,no\n"
        f"d.pdf,D,lease,x,2020-01-01,{d(31)},no,,1,Synthetic A,no\n",
        encoding="utf-8",
    )
    rows = list_contracts_for_table(p, today=today)
    assert {r["vendor"]: r["status"] for r in rows} == {
        "A": "Expired",
        "B": "Expiring",
        "C": "Expiring",
        "D": "Active",
    }
    by_status = list_contracts_for_table(p, sort="status", order="asc", today=today)
    assert [r["status"] for r in by_status] == [
        "Expired",
        "Expiring",
        "Expiring",
        "Active",
    ]
    desc = list_contracts_for_table(p, sort="status", order="desc", today=today)
    assert [r["status"] for r in desc] == ["Active", "Expiring", "Expiring", "Expired"]


def test_status_badges_appear_and_agree_with_the_tiles():
    text = client.get("/dashboard").text  # the counts are on the dashboard tab
    table = _contracts_table(
        client.get("/contracts?per_page=100").text
    )  # the badges on the table tab
    for status, tile in (
        ("Active", "active"),
        ("Expiring", "expiring"),
        ("Expired", "expired"),
    ):
        shown = table.count(f'status-badge status-{tile}"')
        tile_count = int(
            re.search(
                rf'stat-number">(\d+)<(?:(?!stat-number).)*?{status}', text, re.S
            ).group(1)
        )
        assert shown == tile_count


def test_status_sort_link_via_page():
    text = client.get("/contracts?sort=status&order=asc").text
    assert text.count('aria-sort="ascending"') == 1
    assert "/contracts?sort=status&amp;order=desc" in text
    badges = re.findall(r'status-badge status-(\w+)"', _contracts_table(text))
    ranks = {"expired": 0, "expiring": 1, "active": 2}
    assert [ranks[b] for b in badges] == sorted(ranks[b] for b in badges)
