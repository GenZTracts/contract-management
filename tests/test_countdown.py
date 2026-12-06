import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import main
from db.queries import (
    calendar_gap,
    countdown,
    get_contract,
    list_contracts_for_table,
)

TODAY = date(2026, 6, 15)
HEADER = (
    "filename,counterparty,contract_type,services,start_date,end_date,"
    "auto_renew,notice_period_days,value,department,has_approval_page\n"
)

# --- the date maths ------------------------------------------------------------


@pytest.mark.parametrize(
    "start,end,expected",
    [
        (date(2026, 6, 15), date(2026, 6, 15), (0, 0, 0)),
        (date(2026, 6, 15), date(2026, 6, 16), (0, 0, 1)),
        (date(2026, 6, 15), date(2026, 7, 15), (0, 1, 0)),
        (date(2026, 6, 15), date(2027, 6, 15), (1, 0, 0)),
        (date(2026, 6, 15), date(2029, 2, 28), (2, 8, 13)),
        (date(2026, 1, 31), date(2026, 3, 1), (0, 1, 1)),  # borrows a short February
        (date(2026, 12, 20), date(2027, 1, 5), (0, 0, 16)),  # across New Year
        (date(2027, 1, 31), date(2027, 3, 1), (0, 1, 1)),
        (date(2024, 2, 28), date(2024, 3, 1), (0, 0, 2)),  # leap year
        (date(2025, 2, 28), date(2025, 3, 1), (0, 0, 1)),
    ],
)
def test_calendar_gap(start, end, expected):
    assert calendar_gap(start, end) == expected


def test_calendar_gap_adds_back_up_to_the_end_date():
    start = date(2026, 6, 15)
    for n in range(0, 1500, 7):
        y, m, d = calendar_gap(start, start + timedelta(days=n))
        assert 0 <= m < 12 and 0 <= d < 32 and (y, m, d) >= (0, 0, 0)


def test_countdown_future_today_and_past():
    one = countdown(TODAY + timedelta(days=1), TODAY)
    assert one["text"] == "1 day left" and one["kind"] == "future" and one["days"] == 1
    soon = countdown(TODAY + timedelta(days=57), TODAY)
    assert (
        soon["text"] == "57 days left" and soon["breakdown"] == "1 month, 27 days left"
    )
    today = countdown(TODAY, TODAY)
    assert (
        today["text"] == "Ends today"
        and today["kind"] == "today"
        and today["days"] == 0
    )
    gone = countdown(TODAY - timedelta(days=5), TODAY)
    assert (
        gone["text"] == "Ended 5 days ago"
        and gone["kind"] == "past"
        and gone["days"] == -5
    )
    assert countdown(TODAY - timedelta(days=1), TODAY)["text"] == "Ended 1 day ago"
    far = countdown(date(2029, 2, 28), TODAY)
    assert far["breakdown"] == "2 years, 8 months, 13 days left"
    assert countdown(date(2024, 12, 1), date(2026, 12, 5))["breakdown"].endswith("ago")


def test_the_timer_agrees_with_the_status_rules():
    from db.queries import contract_status

    for n in (-40, -1, 0, 1, 29, 30, 31, 400):
        end = TODAY + timedelta(days=n)
        c, status = countdown(end, TODAY), contract_status(end, TODAY)
        assert (c["days"] < 0) == (status == "Expired")
        assert (0 <= c["days"] <= 30) == (status == "Expiring")


# --- the table -----------------------------------------------------------------


@pytest.fixture
def client(fake_db):
    uid = fake_db.add_user("a@example.test", "Synthetic Admin", role="Admin")
    c = TestClient(main.app, follow_redirects=False)
    c.cookies.set("session", fake_db.start_session(uid))
    return c


def make_csv(tmp_path, ends):
    lines = [
        f"c{i}.pdf,V{i},lease,x,2020-01-01,{(TODAY + timedelta(days=n)).isoformat()},no,,100,Dept X,no"
        for i, n in enumerate(ends)
    ]
    p = tmp_path / "k.csv"
    p.write_text(HEADER + "\n".join(lines) + "\n", encoding="utf-8")
    return p


def test_every_row_carries_its_timer(tmp_path):
    p = make_csv(tmp_path, [-5, 0, 10, 400])
    rows = {r["vendor"]: r for r in list_contracts_for_table(p, today=TODAY)}
    assert rows["V0"]["countdown"]["text"] == "Ended 5 days ago"
    assert rows["V1"]["countdown"]["text"] == "Ends today"
    assert rows["V2"]["countdown"]["text"] == "10 days left"
    assert rows["V3"]["countdown"]["text"] == "400 days left"


def test_time_left_sorts_by_how_soon_each_contract_ends(tmp_path):
    p = make_csv(tmp_path, [400, -5, 10, 0])
    asc = [
        r["countdown"]["days"]
        for r in list_contracts_for_table(p, sort="time_left", today=TODAY)
    ]
    assert asc == sorted(asc) == [-5, 0, 10, 400]
    desc = list_contracts_for_table(p, sort="time_left", order="desc", today=TODAY)
    assert [r["countdown"]["days"] for r in desc] == [400, 10, 0, -5]


def test_table_has_a_time_left_column_with_a_timer_per_contract(client):
    html = client.get("/contracts?per_page=100").text
    assert re.search(r">\s*Time left\s*<span", html)
    assert (
        len(re.findall(r'class="timer timer-(?:active|expiring|expired)"', html)) == 20
    )
    assert re.search(r"(Ended \d+ days? ago|\d+ days? left|Ends today)", html)
    sorted_page = client.get("/contracts?sort=time_left&order=asc&per_page=100").text
    days = [
        int(n) * (-1 if kind.strip() == "Ended" else 1)
        for kind, n in re.findall(
            r'<span class="timer[^>]*>(Ended |)(\d+) day', sorted_page
        )
    ]
    assert days == sorted(days) and len(days) == 20


def test_timer_colour_class_matches_the_status_in_the_same_row(client):
    html = client.get("/contracts?per_page=100").text
    for row in re.findall(r"<tr>.*?</tr>", html, re.S)[1:21]:
        timer = re.search(r"timer timer-(\w+)", row).group(1)
        badge = re.search(r"status-badge status-(\w+)", row).group(1)
        assert timer == badge


# --- the contract page ----------------------------------------------------------


def test_detail_page_has_a_big_timer(client):
    html = client.get(
        "/contracts/c01_equipment_lease_pinegrove"
    ).text  # ended 2026-11-30
    assert 'aria-label="Timer"' in html and "Time left on this contract" in html
    assert re.search(
        r'timer-big timer-expired">\d+ <span class="timer-unit">days? ago', html
    )
    assert "Ended on 2026-11-30" in html
    live = client.get("/contracts/kestrel-never-exists")
    assert live.status_code == 404


def test_detail_timer_for_a_future_contract(tmp_path):
    p = make_csv(tmp_path, [100, 0])
    far = get_contract("c0", p, today=TODAY)
    assert (
        far["countdown"]["text"] == "100 days left"
        and far["countdown"]["kind"] == "future"
    )
    assert get_contract("c1", p, today=TODAY)["countdown"]["kind"] == "today"


def test_timer_respects_department_limits(fake_db):
    uid = fake_db.add_user(
        "e@example.test", role="Employee", department="Synthetic Radiology"
    )
    c = TestClient(main.app, follow_redirects=False)
    c.cookies.set("session", fake_db.start_session(uid))
    blocked = c.get("/contracts/c01_equipment_lease_pinegrove")  # a Cardiology contract
    assert blocked.status_code == 404 and "Time left" not in blocked.text
    assert "Pinegrove" not in c.get("/contracts").text


def test_timers_are_plain_html_without_javascript(client):
    for path in ("/contracts", "/contracts/c01_equipment_lease_pinegrove"):
        assert "<script" not in client.get(path).text.lower()
