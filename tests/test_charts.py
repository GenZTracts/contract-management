import csv
from collections import Counter
from datetime import date
from decimal import Decimal
from math import isclose, pi
from pathlib import Path

from app import charts, main

CSV_PATH = (
    Path(__file__).resolve().parent.parent / "sample_contracts" / "answer_key.csv"
)
AS_OF = date(2026, 12, 4)


def load_sample():
    rows = []
    with open(CSV_PATH, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            start, end = (
                date.fromisoformat(r["start_date"]),
                date.fromisoformat(r["end_date"]),
            )
            rows.append(
                {
                    "counterparty": r["counterparty"],
                    "contract_type": r["contract_type"],
                    "department": r["department"],
                    "start_date": start,
                    "end_date": end,
                    "value": Decimal(r["value"]),
                    "status": main.contract_status(start, end, AS_OF),
                }
            )
    return rows


def test_helpers_round_numbers_and_money():
    assert charts.money_compact(7_044_000) == "$7M"
    assert charts.money_compact(7_044_000, strip_zero=False) == "$7.0M"
    assert charts.money_compact(2_400_000) == "$2.4M"
    assert charts.money_compact(415_000) == "$415K"
    assert charts.money_compact(900) == "$900"
    assert charts.nice_axis(8) == (8, [0, 2, 4, 6, 8])
    assert charts.nice_axis(0) == (1, [0, 1])
    assert charts.linear_ticks(-280, 1800, 10)[:3] == [-250, 0, 250]


def test_pie_slices_cover_the_whole_circle():
    items = [{"value": 3}, {"value": 1}, {"value": 0}]
    slices = charts.pie_slices(items, 90, 90, 80, 0)
    assert [s["share"] for s in slices] == [75.0, 25.0, 0.0]
    assert slices[2]["path"] is None  # zero draws nothing
    assert slices[0]["path"].startswith("M 90.00 90.00")  # a pie slice, not a ring


def test_one_hundred_percent_slice_is_a_full_circle_not_empty():
    (only,) = charts.pie_slices([{"value": 5}], 90, 90, 80, 50)
    assert only["share"] == 100.0
    assert only["path"].count("A") == 4  # outer and inner circle, two arcs each


def test_arc_geometry_points_clockwise_from_twelve_oclock():
    # A quarter turn ends at 3 o'clock: right of centre, same height.
    path = charts.arc_path(100, 100, 50, 0, 0, pi / 2)
    assert "L 100.00 50.00" in path and "150.00 100.00" in path


def test_status_donut_matches_real_sample_counts():
    d = charts.status_donut(load_sample())
    assert {s["label"]: s["value"] for s in d["slices"]} == {
        "Active": 13,
        "Coming due": 1,
        "Expired": 6,
    }
    assert d["total"] == 20
    assert isclose(sum(s["share"] for s in d["slices"]), 100, abs_tol=0.2)


def test_type_pie_uses_fixed_slots_and_totals_to_csv_sum():
    contracts = load_sample()
    pie = charts.type_pie(contracts)
    assert {s["label"]: s["slot"] for s in pie["slices"]} == {
        "Consulting": 1,
        "Equipment Lease": 2,
        "Maintenance": 3,
        "Software License": 4,
        "Staffing Agency": 5,
        "Supplies": 6,
    }
    assert pie["total"] == float(sum(c["value"] for c in contracts))
    assert [s["label"] for s in pie["slices"]][0] == "Supplies"  # largest first


def test_unknown_contract_types_fold_into_other():
    contracts = load_sample()
    contracts[0] = {**contracts[0], "contract_type": "brand new type"}
    labels = [s["label"] for s in charts.type_pie(contracts)["slices"]]
    assert labels[-1] == "Other" and "Equipment Lease" in labels


def test_ending_columns_count_contracts_per_year():
    e = charts.ending_columns(load_sample())
    assert {c["year"]: c["count"] for c in e["columns"]} == {
        2026: 7,
        2027: 8,
        2028: 3,
        2029: 1,
        2030: 0,
        2031: 1,
    }
    assert sum(c["count"] for c in e["columns"]) == 20
    assert [c["path"] is None for c in e["columns"]][4] is True  # 2030 draws no bar


def test_columns_stay_inside_the_plot():
    e = charts.ending_columns(load_sample())
    assert e["ticks"][-1]["y"] > 0 and e["baseline"] < e["height"]
    assert e["ticks"][0]["label"] == "0"


def test_in_force_series_counts_by_quarter_end():
    contracts = load_sample()
    series = charts.in_force_series(contracts)
    assert series[0]["date"] == date(2023, 3, 31)
    assert series[-1]["date"] == date(2031, 9, 30)
    for point in series:  # recount independently
        live = [
            c for c in contracts if c["start_date"] <= point["date"] <= c["end_date"]
        ]
        assert point["count"] == len(live)
        assert point["value"] == float(sum(c["value"] for c in live))
    assert series[0]["count"] == 1  # only Northcrest has started by March 2023


def test_time_series_geometry_and_now_marker():
    series = charts.in_force_series(load_sample())
    ts = charts.time_series(series, "count", AS_OF, "contracts in force")
    assert len(ts["dots"]) == len(series)
    assert ts["line"].startswith("M ") and ts["area"].endswith("Z")
    assert ts["now"]["label"].startswith("Now: ")
    xs = [d["x"] for d in ts["dots"]]
    assert xs == sorted(xs) and ts["left"] <= xs[0] and xs[-1] <= ts["plot_right"]
    assert all(ts["dots"][0]["y"] <= ts["baseline"] for _ in [0])
    money = charts.time_series(series, "value", AS_OF, "in force")
    assert money["ticks"][0]["label"] == "$0"


def test_scatter_puts_expired_left_of_today_and_active_right():
    sc = charts.scatter(load_sample())
    assert len(sc["points"]) == 20
    shapes = {p["level"]: p["shape"] for p in sc["points"]}
    assert shapes == {"ok": "circle", "soon": "diamond", "expired": "square"}
    for p in sc["points"]:
        assert (p["x"] < sc["today_x"]) == (p["level"] == "expired")
        assert sc["top"] <= p["y"] <= sc["baseline"]
    assert [t["label"] for t in sc["y_ticks"]] == ["$10K", "$100K", "$1M", "$10M"]


def test_bigger_value_sits_higher_on_the_log_axis():
    sc = charts.scatter(load_sample())
    by_title = {p["title"].split(" (")[0]: p for p in sc["points"]}
    assert by_title["Kestrel Hollow LLC"]["y"] < by_title["Ironvale Systems Corp."]["y"]


def test_heatmap_is_value_by_type_and_department():
    contracts = load_sample()
    hm = charts.heatmap(contracts)
    assert len(hm["rows"]) == 6 and len(hm["departments"]) == 5
    cells = [c for r in hm["rows"] for c in r["cells"]]
    assert sum(c["count"] for c in cells) == 20
    assert sum(c["value"] for c in cells) == float(sum(c["value"] for c in contracts))
    empty = [c for c in cells if c["count"] == 0]
    assert all(c["step"] == 0 and c["label"] == "" for c in empty)
    full = [c for c in cells if c["count"]]
    assert {c["step"] for c in full} <= {1, 2, 3, 4}
    assert max(full, key=lambda c: c["value"])["step"] == 4
    assert min(full, key=lambda c: c["value"])["step"] == 1


def test_top_counterparties_ranked_and_scaled():
    top = charts.top_counterparties(load_sample())
    assert [t["counterparty"] for t in top][0] == "Kestrel Hollow LLC"
    assert top[0]["width"] == 100.0
    assert [t["value"] for t in top] == sorted((t["value"] for t in top), reverse=True)
    assert len(top) == 5


def test_headline_numbers_match_the_sample():
    k = charts.headline_numbers(load_sample())
    assert (k["count"], k["departments"], k["coming_due"], k["expired"]) == (
        20,
        5,
        1,
        6,
    )
    assert k["total_value"] == 7_044_000 and k["total_compact"] == "$7.0M"
    expired_value = 72000 + 148500 + 148800 + 36750 + 92000 + 81600
    assert k["in_force_pct"] == round((7_044_000 - expired_value) / 7_044_000 * 100)


def test_build_dashboard_has_every_chart_and_handles_no_data():
    dash = charts.build_dashboard(load_sample(), AS_OF)
    assert set(dash) == {
        "kpis",
        "status",
        "types",
        "ending",
        "top",
        "line",
        "area",
        "scatter",
        "heatmap",
    }
    assert charts.build_dashboard([], AS_OF) is None


def test_status_levels_counted_the_same_everywhere():
    contracts = load_sample()
    by_level = Counter(c["status"]["level"] for c in contracts)
    dash = charts.build_dashboard(contracts, AS_OF)
    assert dash["kpis"]["expired"] == by_level["expired"]
    assert (
        sum(1 for p in dash["scatter"]["points"] if p["level"] == "ok")
        == by_level["ok"]
    )
