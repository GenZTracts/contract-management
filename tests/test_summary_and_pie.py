from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app import main
from app.charts import pie_slices
from db.queries import contract_status_counts, spend_by_department

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def _signed_in_admin(fake_db):
    uid = fake_db.add_user("admin@example.test", "Synthetic Admin", role="Admin")
    client.cookies.set("session", fake_db.start_session(uid))
    yield
    client.cookies.clear()


HEADER = (
    "filename,counterparty,contract_type,services,start_date,end_date,"
    "auto_renew,notice_period_days,value,department,has_approval_page\n"
)
TODAY = date(2026, 6, 15)


def _csv(tmp_path, rows):
    p = tmp_path / "k.csv"
    lines = [
        f"f{i}.pdf,V{i},lease,x,2020-01-01,{end},no,,{value},{dept},no"
        for i, (end, value, dept) in enumerate(rows)
    ]
    p.write_text(HEADER + "\n".join(lines) + "\n", encoding="utf-8")
    return p


def test_status_boundaries(tmp_path):
    d = lambda n: (TODAY + timedelta(days=n)).isoformat()  # noqa: E731
    p = _csv(
        tmp_path,
        [
            (d(-1), 1, "A"),  # yesterday -> expired
            (d(0), 1, "A"),  # today -> expiring
            (d(30), 1, "A"),  # today + 30 -> expiring
            (d(31), 1, "A"),  # today + 31 -> active
            (d(400), 1, "A"),  # active
        ],
    )
    counts = contract_status_counts(p, today=TODAY)
    assert counts == {"active": 2, "expiring": 2, "expired": 1}
    assert sum(counts.values()) == 5


def test_status_counts_empty_when_file_missing(tmp_path):
    counts = contract_status_counts(tmp_path / "nope.csv", today=TODAY)
    assert counts == {"active": 0, "expiring": 0, "expired": 0}


def test_spend_by_department_totals_and_order(tmp_path):
    p = _csv(
        tmp_path,
        [
            ("2027-01-01", "100.50", "Small"),
            ("2027-01-01", "900", "Big"),
            ("2027-01-01", "50", "Small"),
        ],
    )
    assert spend_by_department(p) == [
        {"department": "Big", "total": Decimal("900")},
        {"department": "Small", "total": Decimal("150.50")},
    ]


def test_real_data_spend_matches_csv_total():
    from db.queries import list_contracts_for_table

    assert sum(r["total"] for r in spend_by_department()) == sum(
        c["value"] for c in list_contracts_for_table()
    )


def test_pie_percentages_sum_to_100():
    rows = [
        {"department": "A", "total": Decimal(1)},
        {"department": "B", "total": Decimal(2)},
        {"department": "C", "total": Decimal(7)},
    ]
    slices = pie_slices(rows)
    assert abs(sum(s["percent"] for s in slices) - 100) < 1e-9
    assert [s["percent"] for s in slices] == [10, 20, 70]
    assert all(s["path"] and not s["full"] for s in slices)
    assert slices[2]["path"].count(" 1 1 ") == 1  # 70% uses the large-arc flag


def test_pie_single_department_is_full_circle_and_empty_is_empty():
    one = pie_slices([{"department": "A", "total": Decimal(5)}])
    assert one[0]["full"] and one[0]["path"] is None
    assert pie_slices([]) == []
    assert pie_slices([{"department": "A", "total": Decimal(0)}]) == []


def test_page_shows_the_three_counts_and_the_pie(monkeypatch):
    monkeypatch.setattr(
        main,
        "contract_status_counts",
        lambda **kw: {"active": 11, "expiring": 3, "expired": 6},
    )
    text = client.get("/contracts").text
    for number, label in (
        ("11", "Active contracts"),
        ("3", "Expiring within 30 days"),
        ("6", "Expired contracts"),
    ):
        assert f'stat-number">{number}<' in text
        assert label in text
    assert text.index("Active contracts") < text.index('<table class="bank-table"')
    assert "<svg" in text and "<path" in text
    assert "Synthetic Radiology" in text and "$4,020,800.00" in text
    assert "<script" not in text.lower()


def test_page_pie_empty_message(monkeypatch):
    monkeypatch.setattr(main, "spend_by_department", lambda **kw: [])
    text = client.get("/contracts").text
    assert "No spend data." in text
    assert "Pie chart of contract value" not in text
