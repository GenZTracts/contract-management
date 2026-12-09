"""The dashboard's numbers and charts, from a given list of contracts."""

import math
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app import charts
from app.dashboard import (
    VIEWS,
    build_dashboard,
    contract_status,
    scope_text,
    status_counts,
)

TODAY = date(2026, 12, 5)


def contract(
    vendor,
    department="Synthetic Cardiology",
    *,
    days=400,
    value="100",
    contract_type="supplies",
    loaded_by="Sam",
    start=None,
):
    end = TODAY + timedelta(days=days)
    return {
        "contract_id": 1,
        "vendor": vendor,
        "department": department,
        "contract_type": contract_type,
        "loaded_by": loaded_by,
        "value": Decimal(value),
        "start_date": start or date(2025, 6, 1),
        "end_date": end,
    }


def user(role, **extra):
    return {"user_id": 1, "role": role, "department_name": None, **extra}


# --- status cutoffs ----------------------------------------------------------------


@pytest.mark.parametrize(
    "days, status",
    [
        (-365, "Expired"),
        (-1, "Expired"),
        (0, "Expiring"),
        (30, "Expiring"),
        (31, "Active"),
        (900, "Active"),
    ],
)
def test_contract_status_cutoffs(days, status):
    assert contract_status(TODAY + timedelta(days=days), TODAY) == status


def test_status_counts_never_overlap():
    rows = [{"status": s} for s in ["Active", "Active", "Expiring", "Expired"]]
    assert status_counts(rows) == {"active": 2, "expiring": 1, "expired": 1}


# --- one view per role ------------------------------------------------------------------


def test_every_role_has_its_own_view():
    assert set(VIEWS) == {"Supervisor", "Manager", "Vice President", "Superadmin"}


def test_unknown_role_has_no_dashboard():
    assert build_dashboard(user("Employee"), [contract("A")], today=TODAY) is None


def test_views_differ_as_planned():
    sup, mgr, vp, root = (
        VIEWS[r] for r in ("Supervisor", "Manager", "Vice President", "Superadmin")
    )
    assert (sup["breakdown"], sup["breakdown_kind"], sup["trend"], sup["filter"]) == (
        "contract_type",
        "bars",
        True,
        False,
    )
    assert (mgr["breakdown"], mgr["breakdown_kind"], mgr["trend"], mgr["filter"]) == (
        "loaded_by",
        "bars",
        True,
        False,
    )
    assert (vp["breakdown"], vp["breakdown_kind"], vp["trend"], vp["filter"]) == (
        "department",
        "pie",
        False,
        True,
    )
    assert (
        root["breakdown"],
        root["breakdown_kind"],
        root["trend"],
        root["filter"],
    ) == ("department", "pie", False, True)


def test_loaded_by_column_is_hidden_from_supervisors_only():
    def keys(role):
        return [k for k, _, _ in VIEWS[role]["columns"]]

    assert "loaded_by" not in keys("Supervisor")
    for role in ("Manager", "Vice President", "Superadmin"):
        assert "loaded_by" in keys(role)


def test_statistics_come_only_from_the_contracts_handed_in():
    rows = [
        contract("A", days=-5, value="100"),
        contract("B", days=10, value="200"),
        contract("C", days=500, value="300"),
        contract("D", days=700, value="400"),
    ]
    page = build_dashboard(user("Superadmin"), rows, today=TODAY)
    assert page["counts"] == {"active": 2, "expiring": 1, "expired": 1}
    assert page["total_value"] == Decimal("1000")
    page = build_dashboard(user("Superadmin"), rows[:2], today=TODAY)
    assert page["total_value"] == Decimal("300")


def test_empty_contract_list_gives_zeroes_not_errors():
    page = build_dashboard(user("Supervisor"), [], today=TODAY)
    assert page["counts"] == {"active": 0, "expiring": 0, "expired": 0}
    assert page["total_value"] == 0 and page["contracts"] == []
    assert page["breakdown"] == {"bars": []} and page["trend"] is None


# --- the breakdown chart per role ---------------------------------------------------------


def test_supervisor_breakdown_is_by_contract_type():
    rows = [
        contract("A", contract_type="supplies", value="300"),
        contract("B", contract_type="lease", value="100"),
        contract("C", contract_type="supplies", value="100"),
    ]
    bars = build_dashboard(user("Supervisor"), rows, today=TODAY)["breakdown"]["bars"]
    assert [(b["label"], b["total"]) for b in bars] == [
        ("supplies", Decimal("400")),
        ("lease", Decimal("100")),
    ]
    assert [round(b["percent"]) for b in bars] == [80, 20]
    assert bars[0]["width"] == 100


def test_manager_breakdown_is_by_who_loaded_the_contract():
    rows = [
        contract("A", loaded_by="Sam", value="100"),
        contract("B", loaded_by="Pat", value="300"),
    ]
    bars = build_dashboard(user("Manager"), rows, today=TODAY)["breakdown"]["bars"]
    assert [b["label"] for b in bars] == ["Pat", "Sam"]


@pytest.mark.parametrize("role", ["Vice President", "Superadmin"])
def test_vp_and_superadmin_breakdown_is_a_department_pie(role):
    rows = [
        contract("A", "Synthetic Cardiology", value="300"),
        contract("B", "Synthetic Radiology", value="100"),
    ]
    slices = build_dashboard(user(role), rows, today=TODAY)["breakdown"]["slices"]
    assert [(s["department"], round(s["percent"])) for s in slices] == [
        ("Synthetic Cardiology", 75),
        ("Synthetic Radiology", 25),
    ]


def test_trend_only_for_supervisor_and_manager():
    rows = [contract("A")]
    assert build_dashboard(user("Supervisor"), rows, today=TODAY)["trend"] is not None
    assert build_dashboard(user("Manager"), rows, today=TODAY)["trend"] is not None
    assert build_dashboard(user("Vice President"), rows, today=TODAY)["trend"] is None
    assert build_dashboard(user("Superadmin"), rows, today=TODAY)["trend"] is None


# --- department filter -----------------------------------------------------------------------


def two_departments():
    return [
        contract("A", "Synthetic Cardiology", value="100"),
        contract("B", "Synthetic Radiology", value="300"),
    ]


def test_filter_narrows_everything_to_one_department():
    page = build_dashboard(
        user("Superadmin"),
        two_departments(),
        department="Synthetic Radiology",
        today=TODAY,
    )
    assert [c["vendor"] for c in page["contracts"]] == ["B"]
    assert page["total_value"] == Decimal("300")
    assert [s["department"] for s in page["breakdown"]["slices"]] == [
        "Synthetic Radiology"
    ]
    assert "Synthetic Radiology only" in page["scope"]


def test_filter_cannot_pick_a_department_the_user_cannot_see():
    visible = [contract("A", "Synthetic Cardiology")]
    page = build_dashboard(
        user("Vice President"),
        visible,
        department="Synthetic Pharmacy",
        today=TODAY,
        vp_departments=["Synthetic Cardiology"],
    )
    assert page["department"] == ""
    assert [c["vendor"] for c in page["contracts"]] == ["A"]
    assert "Synthetic Pharmacy" not in page["department_choices"]


def test_vp_can_filter_to_one_of_their_departments_even_if_it_has_no_contracts():
    visible = [contract("A", "Synthetic Cardiology")]
    page = build_dashboard(
        user("Vice President"),
        visible,
        today=TODAY,
        vp_departments=["Synthetic Cardiology", "Synthetic Radiology"],
    )
    assert page["department_choices"] == ["Synthetic Cardiology", "Synthetic Radiology"]


@pytest.mark.parametrize("role", ["Supervisor", "Manager"])
def test_supervisor_and_manager_have_no_department_filter(role):
    page = build_dashboard(
        user(role), two_departments(), department="Synthetic Radiology", today=TODAY
    )
    assert page["department_choices"] == [] and page["department"] == ""
    assert len(page["contracts"]) == 2


# --- sorting --------------------------------------------------------------------------------------


def vendors(page):
    return [c["vendor"] for c in page["contracts"]]


def test_default_sort_is_soonest_end_date_first_then_vendor():
    rows = [
        contract("Zed", days=100),
        contract("Amy", days=100),
        contract("Bob", days=5),
    ]
    page = build_dashboard(user("Superadmin"), rows, today=TODAY)
    assert vendors(page) == ["Bob", "Amy", "Zed"]


def test_sort_by_value_both_ways():
    rows = [
        contract("A", value="5"),
        contract("B", value="50"),
        contract("C", value="20"),
    ]
    asc = build_dashboard(user("Superadmin"), rows, sort="value", today=TODAY)
    desc = build_dashboard(
        user("Superadmin"), rows, sort="value", order="desc", today=TODAY
    )
    assert vendors(asc) == ["A", "C", "B"] and vendors(desc) == ["B", "C", "A"]


def test_sort_by_status_puts_expired_first():
    rows = [contract("A", days=900), contract("B", days=-3), contract("C", days=7)]
    page = build_dashboard(user("Superadmin"), rows, sort="status", today=TODAY)
    assert [c["status"] for c in page["contracts"]] == ["Expired", "Expiring", "Active"]


def test_sort_by_loaded_by_only_for_roles_that_show_it():
    rows = [contract("A", loaded_by="Zoe"), contract("B", loaded_by="Al")]
    page = build_dashboard(user("Manager"), rows, sort="loaded_by", today=TODAY)
    assert vendors(page) == ["B", "A"]
    page = build_dashboard(user("Supervisor"), rows, sort="loaded_by", today=TODAY)
    assert page["sort"] == "end_date"  # not a column in this view


@pytest.mark.parametrize(
    "sort, order", [("evil;DROP", "asc"), ("value", "sideways"), ("", "")]
)
def test_unknown_sort_values_fall_back_to_defaults(sort, order):
    page = build_dashboard(
        user("Superadmin"), [contract("A")], sort=sort, order=order, today=TODAY
    )
    assert page["order"] in ("asc", "desc")
    assert page["sort"] in [k for k, _, _ in VIEWS["Superadmin"]["columns"]]


# --- scope line ----------------------------------------------------------------------------------


def test_scope_text_per_role():
    assert scope_text(user("Supervisor"), []) == "Contracts you loaded"
    assert scope_text(user("Manager", department_name="Synthetic Cardiology"), []) == (
        "All contracts in Synthetic Cardiology"
    )
    assert scope_text(user("Manager"), []) == "No department assigned"
    assert scope_text(user("Vice President"), ["A", "B"]) == "Departments: A, B"
    assert scope_text(user("Vice President"), []) == "No departments assigned"
    assert scope_text(user("Superadmin"), []) == "All departments"


# --- bar_rows and the line chart ----------------------------------------------------------


def test_bar_rows_scale_to_the_largest():
    bars = charts.bar_rows(
        [
            {"label": "a", "total": Decimal("200")},
            {"label": "b", "total": Decimal("50")},
        ]
    )
    assert [b["width"] for b in bars] == [100, 25]
    assert math.isclose(sum(b["percent"] for b in bars), 100)


def test_bar_rows_empty_or_zero():
    assert charts.bar_rows([]) == []
    assert charts.bar_rows([{"label": "a", "total": Decimal(0)}]) == []


def started(year, value, month=6):
    return {"start_date": date(year, month, 1), "value": Decimal(value)}


def test_spending_by_year_adds_contracts_by_start_year_and_fills_gaps():
    trend = charts.spending_by_year(
        [started(2022, "10"), started(2022, "5", 12), started(2025, "40")]
    )
    assert [(p["year"], p["total"]) for p in trend["points"]] == [
        (2022, 15),
        (2023, 0),
        (2024, 0),
        (2025, 40),
    ]


def test_spending_by_year_geometry():
    trend = charts.spending_by_year([started(2023, "10"), started(2026, "40")])
    xs = [p["x"] for p in trend["points"]]
    assert xs[0] == trend["left"] and xs[-1] == trend["right"] and xs == sorted(xs)
    low, high = trend["points"][0], trend["points"][-1]
    assert high["y"] < low["y"] < trend["base_y"] + 1


def test_spending_by_year_axis_and_edge_cases():
    trend = charts.spending_by_year([started(2026, "4062900")])
    assert [t["label"] for t in trend["ticks"]] == ["$0", "$2M", "$4M", "$6M"]
    assert charts.spending_by_year([]) is None
    zero = charts.spending_by_year([started(2025, "0")])
    assert zero["points"][0]["y"] == zero["base_y"]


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
