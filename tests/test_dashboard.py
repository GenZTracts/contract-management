from datetime import date
from decimal import Decimal

from app.dashboard import OTHER_NAME, PIE_COLORS, build_dashboard, money, pie_slices


def _c(
    vendor,
    status,
    value,
    department="Synthetic A",
    ctype="consulting",
    end=None,
    auto_renew=False,
    notice=None,
):
    return {
        "auto_renew": auto_renew,
        "notice": notice,
        "vendor": vendor,
        "status": status,
        "value": Decimal(value),
        "department": department,
        "contract_type": ctype,
        "end_date": end or date(2027, 1, 1),
        "days_label": "x",
    }


def test_money_format():
    assert money(Decimal("1250000")) == "$1,250,000"


def test_totals_and_status_counts():
    d = build_dashboard(
        [_c("a", "Expired", 100), _c("b", "Active", 300), _c("c", "Active", 50)]
    )
    assert d["total"] == 3
    assert d["total_value"] == "$450"
    assert d["status_counts"] == {"Expired": 1, "Coming Due": 0, "Active": 2}
    assert d["status_values"]["Active"] == "$350"


def test_segment_widths_sum_to_about_100():
    d = build_dashboard([_c("a", "Expired", 1), _c("b", "Active", 1)])
    assert sum(s["width"] for s in d["segments"]) == 100.0


def test_pie_slices_ranked_with_percent_value_and_count():
    slices = pie_slices(
        {"Small": Decimal(200), "Big": Decimal(600)}, {"Small": 2, "Big": 1}
    )
    assert [s["name"] for s in slices] == ["Big", "Small"]
    assert slices[0]["percent"] == "75%" and slices[1]["percent"] == "25%"
    assert slices[0]["value"] == "$600" and slices[1]["count"] == 2


def test_pie_slices_fill_a_full_turn_and_do_not_overlap():
    slices = pie_slices(
        {"A": Decimal(1), "B": Decimal(1), "C": Decimal(2)}, {"A": 1, "B": 1, "C": 1}
    )
    offsets = [-float(s["offset"]) for s in slices]
    lengths = [float(s["dash"].split()[0]) for s in slices]
    assert offsets[0] == 0
    for i in range(1, len(slices)):
        assert offsets[i] >= offsets[i - 1] + lengths[i - 1]
    assert abs(offsets[-1] + lengths[-1] - 50.0) < 0.5


def test_single_slice_is_a_full_circle_with_no_gap():
    (only,) = pie_slices({"A": Decimal(5)}, {"A": 1})
    assert only["dash"].startswith("50.000") and only["percent"] == "100%"


def test_pie_colors_follow_fixed_order_and_extra_categories_fold_into_other():
    totals = {f"C{i}": Decimal(100 - i) for i in range(7)}
    counts = {name: 1 for name in totals}
    slices = pie_slices(totals, counts)
    assert len(slices) == len(PIE_COLORS) + 1
    assert [s["color"] for s in slices[:-1]] == list(PIE_COLORS)
    assert slices[-1]["name"] == OTHER_NAME and slices[-1]["count"] == 2


def test_pie_with_no_value_is_empty():
    assert pie_slices({}, {}) == []
    assert pie_slices({"A": Decimal(0)}, {"A": 1}) == []


def test_build_dashboard_has_both_pies():
    d = build_dashboard(
        [
            _c("a", "Active", 100, department="X", ctype="lease"),
            _c("b", "Active", 300, department="Y", ctype="lease"),
        ]
    )
    assert [s["name"] for s in d["pie_department"]] == ["Y", "X"]
    assert [s["name"] for s in d["pie_type"]] == ["lease"]


def test_upcoming_excludes_expired_sorted_and_limited():
    contracts = [_c("old", "Expired", 1, end=date(2026, 1, 1))] + [
        _c(f"v{i}", "Active", 1, end=date(2027, 1, i + 1)) for i in range(7)
    ]
    d = build_dashboard(contracts)
    names = [u["vendor"] for u in d["upcoming"]]
    assert "old" not in names
    assert names == ["v0", "v1", "v2", "v3", "v4"]


def test_empty_list_does_not_crash():
    d = build_dashboard([])
    assert d["total"] == 0 and d["pie_department"] == [] and d["upcoming"] == []
