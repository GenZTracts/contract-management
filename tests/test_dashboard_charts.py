from datetime import date
from decimal import Decimal

from app.dashboard import (
    auto_renew_summary,
    compact_money,
    department_status,
    expiry_timeline,
    vendor_bars,
)

TODAY = date(2026, 12, 4)


def _c(vendor, status, value, department="Synthetic A", end=None, **extra):
    return {
        "vendor": vendor,
        "status": status,
        "value": Decimal(value),
        "department": department,
        "end_date": end or date(2027, 1, 1),
        "auto_renew": False,
        "notice": None,
        **extra,
    }


def test_timeline_has_12_months_starting_this_month_and_skips_expired():
    contracts = [
        _c("a", "Coming Due", 100, end=date(2026, 12, 31)),
        _c("b", "Active", 300, end=date(2027, 2, 10)),
        _c("c", "Active", 50, end=date(2027, 2, 20)),
        _c("old", "Expired", 999, end=date(2026, 11, 30)),
        _c("far", "Active", 5, end=date(2028, 6, 1)),
    ]
    months = expiry_timeline(contracts, TODAY)
    assert len(months) == 12
    assert (months[0]["label"], months[0]["year"]) == ("Dec", 2026)
    assert (months[-1]["label"], months[-1]["year"]) == ("Nov", 2027)
    assert months[0]["count"] == 1 and months[2]["count"] == 2
    assert months[2]["value"] == "$350"
    assert sum(m["count"] for m in months) == 3  # old and far are not counted


def test_timeline_heights_are_relative_to_the_biggest_month():
    contracts = [
        _c("a", "Active", 100, end=date(2027, 1, 5)),
        _c("b", "Active", 100, end=date(2027, 2, 5)),
        _c("c", "Active", 100, end=date(2027, 2, 6)),
    ]
    months = expiry_timeline(contracts, TODAY)
    assert months[2]["count_height"] == 100.0 and months[1]["count_height"] == 50.0
    assert months[3]["count_height"] == 0.0


def test_timeline_shows_year_on_first_month_and_each_january():
    months = expiry_timeline([], TODAY)
    shown = [(m["label"], m["year"]) for m in months if m["show_year"]]
    assert shown == [("Dec", 2026), ("Jan", 2027)]


def test_compact_money():
    assert compact_money(Decimal(0)) == ""
    assert compact_money(Decimal(950)) == "$950"
    assert compact_money(Decimal(415000)) == "$415K"
    assert compact_money(Decimal(1250000)) == "$1.2M"
    assert compact_money(Decimal(1260000)) == "$1.3M"
    assert compact_money(Decimal(2000000)) == "$2M"


def test_vendor_bars_group_by_vendor_rank_and_limit():
    contracts = [_c(f"V{i}", "Active", 100 + i) for i in range(10)]
    contracts.append(_c("V9", "Active", 1000))
    bars = vendor_bars(contracts)
    assert len(bars) == 8
    assert bars[0]["name"] == "V9" and bars[0]["count"] == 2
    assert bars[0]["width"] == 100.0


def test_department_status_stacks_share_one_scale():
    contracts = [
        _c("a", "Expired", 1, department="Big"),
        _c("b", "Active", 1, department="Big"),
        _c("c", "Active", 1, department="Big"),
        _c("d", "Active", 1, department="Small"),
    ]
    rows = department_status(contracts)
    assert [r["name"] for r in rows] == ["Big", "Small"]
    big, small = rows
    assert big["total"] == 3
    assert [s["status"] for s in big["segments"]] == ["Expired", "Active"]
    assert round(sum(s["width"] for s in big["segments"])) == 100
    assert small["segments"][0]["width"] == 33.3


def test_auto_renew_summary():
    contracts = [
        _c("a", "Active", 1, auto_renew=True, notice={"label": "x", "tone": "due"}),
        _c("b", "Active", 1, auto_renew=True),
        _c("c", "Active", 1),
        _c("d", "Active", 1),
    ]
    assert auto_renew_summary(contracts) == {
        "count": 2,
        "total": 4,
        "percent": 50,
        "notice_alerts": 1,
    }
    assert auto_renew_summary([])["percent"] == 0
