from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app import main
from app.charts import scatter_chart, with_percent
from app.templating import short_money
from db.queries import (
    expirations_by_month,
    notice_alerts,
    scatter_points,
    spend_by_contract_type,
    top_vendors_by_spend,
    value_histogram,
)

client = TestClient(main.app, follow_redirects=False)
TODAY = date(2026, 6, 15)
HEADER = (
    "filename,counterparty,contract_type,services,start_date,end_date,"
    "auto_renew,notice_period_days,value,department,has_approval_page\n"
)


@pytest.fixture(autouse=True)
def _signed_in_admin(fake_db):
    uid = fake_db.add_user("admin@example.test", "Synthetic Admin", role="Admin")
    client.cookies.set("session", fake_db.start_session(uid))
    yield
    client.cookies.clear()


def make_csv(tmp_path, rows):
    """rows: (vendor, type, end, value, dept, auto_renew, notice)"""
    lines = [
        f"f{i}.pdf,{v},{t},x,2020-01-01,{end},{ar},{notice},{val},{dept},no"
        for i, (v, t, end, val, dept, ar, notice) in enumerate(rows)
    ]
    p = tmp_path / "k.csv"
    p.write_text(HEADER + "\n".join(lines) + "\n", encoding="utf-8")
    return p


def d(n):
    return (TODAY + timedelta(days=n)).isoformat()


# --- queries -----------------------------------------------------------------


def test_spend_by_type_and_vendor_totals_and_order(tmp_path):
    p = make_csv(
        tmp_path,
        [
            ("A", "lease", d(100), 100, "X", "no", ""),
            ("A", "supplies", d(100), 50, "X", "no", ""),
            ("B", "lease", d(100), 400, "X", "no", ""),
            ("C", "lease", d(100), 1, "X", "no", ""),
        ],
    )
    assert [(r["label"], r["total"]) for r in spend_by_contract_type(p)] == [
        ("lease", Decimal(501)),
        ("supplies", Decimal(50)),
    ]
    top = top_vendors_by_spend(p, limit=2)
    assert [(r["label"], r["total"]) for r in top] == [
        ("B", Decimal(400)),
        ("A", Decimal(150)),
    ]


def test_expirations_by_month_window(tmp_path):
    p = make_csv(
        tmp_path,
        [
            ("past", "t", d(-1), 1, "X", "no", ""),  # already ended: not counted
            ("today", "t", d(0), 10, "X", "no", ""),  # this month
            ("july", "t", "2026-07-20", 20, "X", "no", ""),
            ("july2", "t", "2026-07-02", 5, "X", "no", ""),
            ("last", "t", "2027-05-31", 7, "X", "no", ""),  # month 12 (May 2027)
            ("beyond", "t", "2027-06-01", 9, "X", "no", ""),  # outside 12 months
        ],
    )
    months = expirations_by_month(p, today=TODAY)
    assert len(months) == 12
    assert months[0]["label"] == "Jun 2026" and months[-1]["label"] == "May 2027"
    counts = {m["label"]: m["count"] for m in months}
    assert counts["Jun 2026"] == 1 and counts["Jul 2026"] == 2
    assert counts["May 2027"] == 1 and counts["Aug 2026"] == 0
    assert sum(counts.values()) == 4
    assert {m["label"]: m["value"] for m in months}["Jul 2026"] == Decimal(25)


def test_expirations_by_month_rolls_over_the_year():
    months = expirations_by_month(today=date(2026, 11, 20))
    assert [m["label"] for m in months[:3]] == ["Nov 2026", "Dec 2026", "Jan 2027"]


def test_histogram_ranges_and_edges(tmp_path):
    values = [
        49_999,
        50_000,
        99_999,
        100_000,
        249_999,
        250_000,
        499_999,
        500_000,
        999_999,
        1_000_000,
    ]
    p = make_csv(
        tmp_path, [(f"V{i}", "t", d(5), v, "X", "no", "") for i, v in enumerate(values)]
    )
    hist = value_histogram(p)
    assert [h["label"] for h in hist] == [
        "Under $50K",
        "$50K to $100K",
        "$100K to $250K",
        "$250K to $500K",
        "$500K to $1M",
        "$1M+",
    ]
    assert [h["count"] for h in hist] == [1, 2, 2, 2, 2, 1]
    assert sum(h["count"] for h in hist) == len(values)


def test_scatter_points_days_and_status(tmp_path):
    p = make_csv(
        tmp_path,
        [
            ("A", "t", d(-10), 100, "X", "no", ""),
            ("B", "t", d(500), 200, "X", "no", ""),
        ],
    )
    pts = {x["vendor"]: x for x in scatter_points(p, today=TODAY)}
    assert pts["A"]["days"] == -10 and pts["A"]["status"] == "Expired"
    assert pts["B"]["days"] == 500 and pts["B"]["status"] == "Active"


def test_notice_alerts_rules(tmp_path):
    p = make_csv(
        tmp_path,
        [
            # cancel-by = end - notice
            ("missed", "t", d(20), 1, "X", "yes", 60),  # cancel-by d(-40): passed
            ("soon", "t", d(100), 1, "X", "yes", 90),  # d(10)
            ("edge", "t", d(180), 1, "X", "yes", 90),  # d(90): included
            ("far", "t", d(181), 1, "X", "yes", 90),  # d(91): not yet
            ("manual", "t", d(30), 1, "X", "no", ""),  # no auto-renew
            ("nonotice", "t", d(30), 1, "X", "yes", ""),  # unknown notice period
            ("ended", "t", d(-5), 1, "X", "yes", 30),  # already ended
        ],
    )
    alerts = notice_alerts(p, today=TODAY)
    assert [a["vendor"] for a in alerts] == ["missed", "soon", "edge"]
    assert [a["days_left"] for a in alerts] == [-40, 10, 90]
    assert alerts[0]["cancel_by"] == TODAY + timedelta(days=-40)


# --- visibility: every chart obeys the department limit ----------------------


def test_every_chart_query_respects_the_department_limit(tmp_path):
    p = make_csv(
        tmp_path,
        [
            ("Mine", "lease", d(40), 100, "Mine Dept", "yes", 30),
            ("Theirs", "supplies", d(40), 900, "Other Dept", "yes", 30),
        ],
    )
    mine = ["Mine Dept"]
    assert [r["label"] for r in spend_by_contract_type(p, mine)] == ["lease"]
    assert [r["label"] for r in top_vendors_by_spend(p, mine)] == ["Mine"]
    assert sum(m["count"] for m in expirations_by_month(p, mine, TODAY)) == 1
    assert sum(h["count"] for h in value_histogram(p, mine)) == 1
    assert [x["vendor"] for x in scatter_points(p, mine, TODAY)] == ["Mine"]
    assert [a["vendor"] for a in notice_alerts(p, mine, TODAY)] == ["Mine"]
    for fn in (spend_by_contract_type, top_vendors_by_spend, value_histogram):
        got = fn(p, [])
        assert all(r.get("total", r.get("count", 0)) == 0 for r in got)
    assert scatter_points(p, [], TODAY) == [] and notice_alerts(p, [], TODAY) == []


def test_employee_page_shows_no_other_department_in_any_chart(fake_db):
    uid = fake_db.add_user(
        "e@example.test", role="Employee", department="Synthetic Cardiology"
    )
    c = TestClient(main.app, follow_redirects=False)
    c.cookies.set("session", fake_db.start_session(uid, "emp-token"))
    text = c.get("/contracts").text + c.get("/dashboard").text  # both tabs
    assert text.count("Synthetic Cardiology") >= 1
    for other in ("Radiology", "Pharmacy", "Laboratory", "Emergency"):
        assert f"Synthetic {other}" not in text
    assert (
        "Kestrel Hollow" not in text
    )  # a Radiology vendor: not in top vendors, scatter or table


# --- geometry and formatting -------------------------------------------------


def test_with_percent_scales_to_the_largest():
    rows = with_percent(
        [{"total": Decimal(50)}, {"total": Decimal(200)}, {"total": Decimal(0)}],
        "total",
    )
    assert [r["pct"] for r in rows] == [25.0, 100.0, 0.0]
    assert with_percent([], "total") == []
    assert with_percent([{"count": 0}], "count")[0]["pct"] == 0.0


def test_scatter_marks_stay_inside_the_plot_and_use_distinct_shapes():
    pts = scatter_points(today=date(2026, 12, 5))
    sc = scatter_chart(pts)
    assert len(sc["dots"]) == len(pts) == 20
    for dot in sc["dots"]:
        assert sc["left"] <= dot["cx"] <= sc["right"]
        assert sc["top"] <= dot["cy"] <= sc["bottom"]
    assert {d["kind"] for d in sc["dots"]} == {"circle", "diamond", "square"}
    assert sc["left"] < sc["today_x"] < sc["right"]
    # a bigger contract is drawn higher up (smaller y)
    by_value = sorted(zip(pts, sc["dots"]), key=lambda pd: pd[0]["value"])
    assert by_value[0][1]["cy"] > by_value[-1][1]["cy"]
    assert scatter_chart([]) is None


def test_short_money():
    assert short_money(2_400_000) == "$2.4M"
    assert short_money(1_000_000) == "$1M"
    assert short_money(415_000) == "$415K"
    assert short_money(18_250) == "$18.2K" or short_money(18_250) == "$18.3K"
    assert short_money(950) == "$950"


# --- the page ----------------------------------------------------------------


def test_page_has_every_chart_and_no_javascript():
    text = client.get("/dashboard").text
    for title in (
        "Spend by contract type",
        "Top vendors by spend",
        "Contracts expiring by month",
        "Contract size distribution",
        "Value vs. time to expiry",
        "Auto-renew notice alerts",
        "Contract spend by department",
    ):
        assert title in text
    assert "<script" not in text.lower()
    assert text.count("<svg") >= 2  # pie + scatter (+ legend marks)
    assert "Kestrel Hollow LLC" in text and "$2.4M" in text
    assert (
        "Thistledown Co." in text
    )  # has a passed auto-renew deadline in the sample data


def test_page_empty_states(monkeypatch):
    for name in (
        "spend_by_contract_type",
        "top_vendors_by_spend",
        "expirations_by_month",
        "value_histogram",
        "notice_alerts",
    ):
        monkeypatch.setattr(main, name, lambda **kw: [])
    monkeypatch.setattr(main, "scatter_points", lambda **kw: [])
    text = client.get("/dashboard").text
    assert text.count("No data.") >= 3
    assert "No contracts end in the next 12 months." in text
    assert "No auto-renew deadlines need attention." in text
    assert client.get("/dashboard").status_code == 200
