"""Tests for app/charts.py: pie slice math. No SQL Server needed."""

import math
import re
from datetime import date
from decimal import Decimal

import pytest

from app import charts


def contract(department, value):
    return {"department": department, "value": Decimal(value)}


def started(year, value, month=6):
    return {"start_date": date(year, month, 1), "value": Decimal(value)}


def test_totals_and_percents_per_department():
    slices = charts.department_spending(
        [
            contract("Synthetic Cardiology", "300"),
            contract("Synthetic Radiology", "500"),
            contract("Synthetic Cardiology", "200"),
        ]
    )
    assert [(s["department"], s["total"]) for s in slices] == [
        ("Synthetic Cardiology", Decimal("500")),
        ("Synthetic Radiology", Decimal("500")),
    ]
    assert [s["percent"] for s in slices] == [50.0, 50.0]


def test_slices_are_largest_first():
    slices = charts.department_spending(
        [contract("A", "10"), contract("B", "70"), contract("C", "20")]
    )
    assert [s["department"] for s in slices] == ["B", "C", "A"]


def test_color_follows_department_name_not_size():
    one = charts.department_spending([contract("A", "10"), contract("B", "90")])
    two = charts.department_spending([contract("A", "90"), contract("B", "10")])
    color = {s["department"]: s["color"] for s in one}
    assert color == {s["department"]: s["color"] for s in two}
    assert color == {"A": charts.PIE_COLORS[0], "B": charts.PIE_COLORS[1]}


def test_dark_label_text_on_yellow_only():
    slices = charts.department_spending([contract(n, "1") for n in "ABCDE"])
    text = {s["color"]: s["text_color"] for s in slices}
    assert text["#f2a600"] == "#0b0b0b"
    assert all(v == "#ffffff" for k, v in text.items() if k != "#f2a600")


def test_slices_cover_the_whole_circle():
    slices = charts.department_spending(
        [contract("A", "1"), contract("B", "2"), contract("C", "3")]
    )
    numbers = [list(map(float, re.findall(r"-?\d+\.?\d*", s["path"]))) for s in slices]
    # Each slice starts where the previous one ended; the last ends at 12 o'clock.
    for prev, cur in zip(numbers, numbers[1:]):
        assert prev[-2:] == cur[2:4]
    assert numbers[0][2:4] == [100.0, 4.0]
    assert math.isclose(numbers[-1][-2], 100.0, abs_tol=0.01)
    assert math.isclose(numbers[-1][-1], 4.0, abs_tol=0.01)


def test_large_arc_flag_for_slices_over_half():
    big, small = charts.department_spending([contract("A", "3"), contract("B", "1")])
    assert " 0 1 1 " in big["path"]
    assert " 0 0 1 " in small["path"]


def test_single_department_is_a_full_circle():
    (only,) = charts.department_spending([contract("A", "5")])
    assert only["path"] is None
    assert only["percent"] == 100.0


def test_small_slices_get_no_label():
    slices = charts.department_spending([contract("A", "97"), contract("B", "3")])
    by_name = {s["department"]: s for s in slices}
    assert by_name["A"]["label_x"] is not None
    assert by_name["B"]["label_x"] is None


def test_no_contracts_or_zero_value_gives_no_slices():
    assert charts.department_spending([]) == []
    assert charts.department_spending([contract("A", "0")]) == []


def test_more_departments_than_colors_fold_into_other():
    names = [f"Dept {i:02d}" for i in range(10)]
    slices = charts.department_spending(
        [contract(n, str(100 - i)) for i, n in enumerate(names)]
    )
    assert len(slices) == len(charts.PIE_COLORS)
    assert slices[-1]["department"] == charts.OTHER
    assert slices[-1]["color"] == charts.OTHER_COLOR
    assert slices[-1]["total"] == Decimal(93 + 92 + 91)
    assert math.isclose(sum(s["percent"] for s in slices), 100.0)


# --- spending_by_year ----------------------------------------------------------


def test_spending_by_year_adds_contracts_by_start_year():
    trend = charts.spending_by_year(
        [started(2024, "100", 1), started(2024, "50", 12), started(2025, "300")]
    )
    assert [(p["year"], p["total"]) for p in trend["points"]] == [
        (2024, Decimal("150")),
        (2025, Decimal("300")),
    ]


def test_spending_by_year_fills_missing_years_with_zero():
    trend = charts.spending_by_year([started(2022, "10"), started(2025, "40")])
    assert [p["year"] for p in trend["points"]] == [2022, 2023, 2024, 2025]
    assert [p["total"] for p in trend["points"]][1:3] == [0, 0]


def test_spending_by_year_points_span_the_plot_left_to_right():
    trend = charts.spending_by_year([started(2023, "10"), started(2026, "40")])
    xs = [p["x"] for p in trend["points"]]
    assert xs[0] == trend["left"] and xs[-1] == trend["right"]
    assert xs == sorted(xs)


def test_spending_by_year_largest_value_is_highest_point():
    trend = charts.spending_by_year([started(2023, "10"), started(2024, "40")])
    low, high = trend["points"]
    assert high["y"] < low["y"]  # SVG y grows downward
    assert low["y"] < trend["base_y"]


def test_spending_by_year_axis_starts_at_zero_and_covers_the_max():
    trend = charts.spending_by_year([started(2026, "4062900")])
    labels = [t["label"] for t in trend["ticks"]]
    assert labels[0] == "$0"
    assert labels == ["$0", "$2M", "$4M", "$6M"]
    assert trend["points"][0]["y"] > trend["ticks"][-1]["y"]


def test_spending_by_year_single_year_is_centered():
    (point,) = charts.spending_by_year([started(2025, "100")])["points"]
    assert (
        point["x"] == (charts.TREND_LEFT + charts.TREND_WIDTH - charts.TREND_RIGHT) / 2
    )


def test_spending_by_year_no_contracts():
    assert charts.spending_by_year([]) is None


def test_spending_by_year_all_zero_values_do_not_crash():
    trend = charts.spending_by_year([started(2025, "0")])
    assert trend["points"][0]["y"] == trend["base_y"]


@pytest.mark.parametrize(
    "amount, label",
    [
        (0, "$0"),
        (500, "$500"),
        (250_000, "$250K"),
        (1_000_000, "$1M"),
        (2_500_000, "$2.5M"),
    ],
)
def test_money_short(amount, label):
    assert charts.money_short(amount) == label
