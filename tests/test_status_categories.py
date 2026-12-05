import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import main
from db.queries import contract_status_counts, list_contracts_for_table

TODAY = date(2026, 6, 15)
HEADER = (
    "filename,counterparty,contract_type,services,start_date,end_date,"
    "auto_renew,notice_period_days,value,department,has_approval_page\n"
)


def d(n):
    return (TODAY + timedelta(days=n)).isoformat()


def make_csv(tmp_path):
    rows = [
        ("Gone", d(-5), "X"),
        ("Soon", d(10), "X"),
        ("Edge", d(30), "Y"),
        ("Later", d(31), "Y"),
        ("Far", d(900), "X"),
    ]
    lines = [
        f"{v}.pdf,{v},lease,x,2020-01-01,{e},no,,100,Dept {dep},no"
        for v, e, dep in rows
    ]
    p = tmp_path / "k.csv"
    p.write_text(HEADER + "\n".join(lines) + "\n", encoding="utf-8")
    return p


@pytest.fixture
def client(fake_db):
    uid = fake_db.add_user("a@example.test", "Synthetic Admin", role="Admin")
    c = TestClient(main.app, follow_redirects=False)
    c.cookies.set("session", fake_db.start_session(uid))
    return c


def table(html):
    start = html.index('<table class="bank-table"')
    return html[start : html.index("</table>", start)]


def badges(html):
    return re.findall(r'status-badge status-(\w+)"', table(html))


# --- query -------------------------------------------------------------------


def test_status_filter_keeps_only_that_category(tmp_path):
    p = make_csv(tmp_path)

    def got(s):
        rows = list_contracts_for_table(p, today=TODAY, status=s)
        return sorted(c["vendor"] for c in rows)

    assert got("expired") == ["Gone"]
    assert got("expiring") == ["Edge", "Soon"]  # day 0..30 inclusive
    assert got("active") == ["Far", "Later"]
    assert got(None) == got("") == sorted(["Gone", "Soon", "Edge", "Later", "Far"])


def test_status_filter_ignores_case_spaces_and_junk(tmp_path):
    p = make_csv(tmp_path)
    five = len(list_contracts_for_table(p, today=TODAY))
    assert len(list_contracts_for_table(p, today=TODAY, status=" EXPIRED ")) == 1
    for junk in ("nonsense", "'; DROP TABLE contracts;--", "all", "<script>"):
        assert len(list_contracts_for_table(p, today=TODAY, status=junk)) == five


def test_filter_and_sort_work_together(tmp_path):
    p = make_csv(tmp_path)
    rows = list_contracts_for_table(
        p, sort="vendor", order="desc", today=TODAY, status="expiring"
    )
    assert [r["vendor"] for r in rows] == ["Soon", "Edge"]


def test_category_sizes_match_the_counts(tmp_path):
    p = make_csv(tmp_path)
    counts = contract_status_counts(p, today=TODAY)
    for name in ("active", "expiring", "expired"):
        assert (
            len(list_contracts_for_table(p, today=TODAY, status=name)) == counts[name]
        )


# --- pages -------------------------------------------------------------------


@pytest.mark.parametrize("name", ["active", "expiring", "expired"])
def test_category_page_shows_only_that_status_and_matches_the_tile(client, name):
    html = client.get(f"/contracts?status={name}&per_page=100").text
    expected = contract_status_counts()[name]
    assert badges(html) == [name] * expected
    assert f"{name} contracts only" in html


def test_all_chips_show_counts_and_the_current_one_is_marked(client):
    counts = contract_status_counts()
    html = client.get("/contracts?status=expired").text
    nav = re.search(r'<nav class="status-filter".*?</nav>', html, re.S).group(0)
    labels = re.findall(
        r'>(All|Active|Expiring|Expired) <span class="chip-n">(\d+)<', nav
    )
    assert labels == [
        ("All", str(sum(counts.values()))),
        ("Active", str(counts["active"])),
        ("Expiring", str(counts["expiring"])),
        ("Expired", str(counts["expired"])),
    ]
    assert nav.count("chip-on") == 1 and nav.count('aria-current="true"') == 1
    assert re.search(r"chip-expired chip-on", nav)
    assert "chip-all chip-on" in client.get("/contracts").text


def test_sorting_keeps_you_inside_the_category(client):
    html = client.get("/contracts?status=expired").text
    assert "/contracts?sort=value&amp;order=asc&amp;status=expired" in html
    sorted_page = client.get("/contracts?status=expired&sort=value&order=desc").text
    assert badges(sorted_page) == ["expired"] * contract_status_counts()["expired"]
    # and the chips keep the current sort
    assert "/contracts?sort=value&amp;order=desc&amp;status=active" in sorted_page
    # with no category chosen the sort links stay clean
    assert "&amp;status=" not in table(client.get("/contracts").text)


def test_dashboard_tiles_link_to_their_category(client):
    html = client.get("/dashboard").text
    for name in ("active", "expiring", "expired"):
        assert f'href="/contracts?status={name}"' in html
    assert html.count('<a class="stat-tile') == 3 and "</a>" in html


def test_table_badges_and_detail_badge_link_to_the_category(client):
    html = client.get("/contracts?per_page=100").text
    assert re.search(
        r'<a class="badge-link" href="/contracts\?status=(active|expiring|expired)"',
        table(html),
    )
    assert table(html).count('class="badge-link"') == 20
    detail = client.get("/contracts/c01_equipment_lease_pinegrove").text
    assert 'class="badge-link" href="/contracts?status=' in detail


def test_unknown_or_hostile_status_is_ignored_and_never_echoed(client):
    for q in (
        "nonsense",
        "%3Cscript%3Ealert(1)%3C%2Fscript%3E",
        "expired%27%20OR%201%3D1",
    ):
        r = client.get(f"/contracts?status={q}&per_page=100")
        assert r.status_code == 200
        assert len(badges(r.text)) == 20 and "contracts only" not in r.text
        assert "<script>alert" not in r.text


def test_empty_category_message(client, monkeypatch):
    monkeypatch.setattr(main, "list_contracts_for_table", lambda **kw: [])
    html = client.get("/contracts?status=expired").text
    assert "No expired contracts." in html and "Show all contracts" in html
    assert "No contracts found" in client.get("/contracts").text


def test_categories_respect_department_limits(fake_db):
    uid = fake_db.add_user(
        "e@example.test", role="Employee", department="Synthetic Cardiology"
    )
    c = TestClient(main.app, follow_redirects=False)
    c.cookies.set("session", fake_db.start_session(uid))
    mine = list_contracts_for_table(departments=["Synthetic Cardiology"])
    for name in ("active", "expiring", "expired"):
        html = c.get(f"/contracts?status={name}&per_page=100").text
        want = [m for m in mine if m["status"].lower() == name]
        assert len(badges(html)) == len(want) if want else "No" in html
        for other in ("Radiology", "Pharmacy", "Laboratory", "Emergency"):
            assert f"Synthetic {other}" not in html
    chips = re.findall(r'chip-n">(\d+)<', c.get("/contracts").text)
    assert chips[0] == str(len(mine))
