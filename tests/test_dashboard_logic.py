"""The dashboard's numbers and charts, from a given list of contracts."""

import math
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app import charts
from tests.fake_auth_db import CORE_GROUPS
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
    permissions, everywhere = CORE_GROUPS.get(role, ((), False))
    return {
        "user_id": 1,
        "role": role,
        "department_name": None,
        "permissions": sorted(permissions),
        "all_departments": everywhere,
        # A VP is the role with several departments; the others have one.
        "department_ids": [1, 2] if role == "VP" else [1],
        **extra,
    }


# --- status cutoffs ----------------------------------------------------------------


@pytest.mark.parametrize(
    "days, status",
    [
        (-365, "Expired"),
        (-1, "Expired"),
        (0, "Coming due"),
        (30, "Coming due"),
        (31, "Active"),
        (900, "Active"),
    ],
)
def test_contract_status_cutoffs(days, status):
    assert contract_status(TODAY + timedelta(days=days), TODAY) == status


def test_status_counts_never_overlap():
    rows = [{"status": s} for s in ["Active", "Active", "Coming due", "Expired"]]
    assert status_counts(rows) == {"active": 2, "coming_due": 1, "expired": 1}


# --- one layout per scope ------------------------------------------------------------------


def test_there_is_one_layout_per_scope():
    assert set(VIEWS) == {"one", "several", "all"}


def test_a_person_who_cannot_view_contracts_has_no_dashboard():
    assert build_dashboard(user("Employee"), [contract("A")], today=TODAY) is None
    assert build_dashboard(user("User Admin"), [contract("A")], today=TODAY) is None


def test_layouts_differ_as_planned():
    one, several, everyone = VIEWS["one"], VIEWS["several"], VIEWS["all"]
    assert [k for k, _ in one["breakdowns"]] == ["contract_type", "loaded_by"] and not one["filter"]
    # Their departments' totals are the value-by-department bars, so no extra chart.
    assert several["breakdowns"] == () and several["filter"]
    assert everyone["breakdowns"] == () and everyone["filter"]


def test_the_layout_follows_scope_never_the_role_name():
    assert build_dashboard(user("Supervisor"), [], today=TODAY)["view"] is VIEWS["one"]
    assert build_dashboard(user("Manager"), [], today=TODAY)["view"] is VIEWS["one"]
    assert build_dashboard(user("VP"), [], today=TODAY)["view"] is VIEWS["several"]
    assert build_dashboard(user("VP", department_ids=[2]), [], today=TODAY)["view"] is VIEWS["one"]
    assert build_dashboard(user("Supervisor", all_departments=True), [], today=TODAY)["view"] is VIEWS["all"]
    assert build_dashboard(user("Contract Admin", all_departments=False, department_ids=[1]), [], today=TODAY)["view"] is VIEWS["one"]
    assert build_dashboard(user("Brand New Role", permissions=["view"]), [], today=TODAY)["view"] is VIEWS["one"]


def test_statistics_come_only_from_the_contracts_handed_in():
    rows = [
        contract("A", days=-5, value="100"),
        contract("B", days=10, value="200"),
        contract("C", days=500, value="300"),
        contract("D", days=700, value="400"),
    ]
    page = build_dashboard(user("Contract Admin"), rows, today=TODAY)
    assert page["counts"] == {"active": 2, "coming_due": 1, "expired": 1}
    assert page["total_value"] == Decimal("1000")
    page = build_dashboard(user("Contract Admin"), rows[:2], today=TODAY)
    assert page["total_value"] == Decimal("300")


def test_empty_contract_list_gives_zeroes_not_errors():
    page = build_dashboard(user("Supervisor"), [], today=TODAY)
    assert page["counts"] == {"active": 0, "coming_due": 0, "expired": 0}
    assert page["total_value"] == 0 and page["contract_count"] == 0
    assert all(b["bars"] == [] for b in page["breakdowns"]) and page["in_force_pct"] == 0


# --- the breakdown charts of a single-department person ---------------------------------


@pytest.mark.parametrize("role", ["Supervisor", "Manager"])
def test_one_department_gets_both_charts(role):
    rows = [
        contract("A", contract_type="supplies", loaded_by="Sam", value="300"),
        contract("B", contract_type="lease", loaded_by="Pat", value="100"),
        contract("C", contract_type="supplies", loaded_by="Pat", value="100"),
    ]
    by = {b["key"]: b["bars"] for b in build_dashboard(user(role), rows, today=TODAY)["breakdowns"]}
    assert [(b["label"], b["total"]) for b in by["contract_type"]] == [
        ("supplies", Decimal("400")),
        ("lease", Decimal("100")),
    ]
    assert [round(b["percent"]) for b in by["contract_type"]] == [80, 20]
    assert by["contract_type"][0]["width"] == 100
    assert [(b["label"], b["total"]) for b in by["loaded_by"]] == [("Sam", Decimal("300")), ("Pat", Decimal("200"))]


@pytest.mark.parametrize("role", ["VP", "Contract Admin"])
def test_several_or_all_departments_get_no_second_department_chart(role):
    assert build_dashboard(user(role), [contract("A")], today=TODAY)["breakdowns"] == []


def test_share_of_value_still_in_force():
    rows = [contract("A", days=-5, value="100"), contract("B", days=500, value="300")]
    assert build_dashboard(user("Manager"), rows, today=TODAY)["in_force_pct"] == 75


# --- department filter -----------------------------------------------------------------------


def two_departments():
    return [
        contract("A", "Synthetic Cardiology", value="100"),
        contract("B", "Synthetic Radiology", value="300"),
    ]


def three_departments():
    return two_departments() + [contract("C", "Synthetic Pharmacy", value="600")]


def test_several_departments_can_be_chosen_at_once():
    page = build_dashboard(
        user("Contract Admin"),
        three_departments(),
        departments=["Synthetic Radiology", "Synthetic Pharmacy"],
        today=TODAY,
    )
    assert page["selected_departments"] == ["Synthetic Pharmacy", "Synthetic Radiology"]
    assert page["contract_count"] == 2 and page["total_value"] == Decimal("900")
    assert page["scope"] == "Synthetic Pharmacy, Synthetic Radiology"


@pytest.mark.parametrize(
    "asked",
    [[], ["Synthetic Nowhere"], ["Synthetic Cardiology", "Synthetic Radiology", "Synthetic Pharmacy"]],
)
def test_ticking_nothing_or_everything_means_no_filter(asked):
    page = build_dashboard(user("Contract Admin"), three_departments(), departments=asked, today=TODAY)
    assert page["selected_departments"] == [] and page["contract_count"] == 3


def test_filter_narrows_everything_to_one_department():
    page = build_dashboard(
        user("Contract Admin"),
        two_departments(),
        departments=["Synthetic Radiology"],
        today=TODAY,
    )
    assert page["contract_count"] == 1
    assert page["total_value"] == Decimal("300")
    assert page["scope"] == "Synthetic Radiology"


def test_filter_cannot_pick_a_department_the_user_cannot_see():
    visible = [contract("A", "Synthetic Cardiology")]
    page = build_dashboard(
        user("VP"),
        visible,
        departments=["Synthetic Pharmacy"],
        today=TODAY,
        vp_departments=["Synthetic Cardiology"],
    )
    assert page["selected_departments"] == []
    assert page["contract_count"] == 1  # the filter was ignored; they see their own
    assert "Synthetic Pharmacy" not in page["department_choices"]


def test_vp_can_filter_to_one_of_their_departments_even_if_it_has_no_contracts():
    visible = [contract("A", "Synthetic Cardiology")]
    page = build_dashboard(
        user("VP"),
        visible,
        today=TODAY,
        vp_departments=["Synthetic Cardiology", "Synthetic Radiology"],
    )
    assert page["department_choices"] == ["Synthetic Cardiology", "Synthetic Radiology"]


@pytest.mark.parametrize("role", ["Supervisor", "Manager"])
def test_supervisor_and_manager_have_no_department_filter(role):
    page = build_dashboard(
        user(role), two_departments(), departments=["Synthetic Radiology"], today=TODAY
    )
    assert page["department_choices"] == [] and page["selected_departments"] == []
    assert page["contract_count"] == 2


# --- scope line ----------------------------------------------------------------------------------


def test_scope_text_per_scope():
    assert scope_text(user("Supervisor", department_name="Synthetic Cardiology"), []) == (
        "All contracts in Synthetic Cardiology"
    )
    assert scope_text(user("Manager", department_name="Synthetic Cardiology"), []) == (
        "All contracts in Synthetic Cardiology"
    )
    assert scope_text(user("Manager", department_ids=[]), []) == "No department assigned"
    assert scope_text(user("VP"), ["A", "B"]) == "Departments: A, B"
    assert scope_text(user("VP"), []) == "No departments assigned"
    assert scope_text(user("Supervisor", all_departments=True), []) == "All departments"
    assert scope_text(user("Contract Admin"), []) == "All departments"


# --- bar_rows ----------------------------------------------------------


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


# --- statistics only: never an individual contract -------------------------------------


def test_page_data_never_includes_individual_contracts():
    rows = [contract("SECRET VENDOR", loaded_by="SECRET LOADER", value="5")]
    for role in ("Supervisor", "Manager", "VP", "Contract Admin"):
        page = build_dashboard(user(role), rows, today=TODAY)
        assert "contracts" not in page and "columns" not in page
        assert "SECRET VENDOR" not in repr(page)


def test_contract_count_matches_what_the_statistics_cover():
    rows = [contract("A"), contract("B"), contract("C", "Synthetic Radiology")]
    assert build_dashboard(user("Contract Admin"), rows, today=TODAY)["contract_count"] == 3
    page = build_dashboard(
        user("Contract Admin"), rows, departments=["Synthetic Radiology"], today=TODAY
    )
    assert page["contract_count"] == 1


@pytest.mark.parametrize("role", ["Legal", "Finance"])
def test_legal_and_finance_get_the_all_contracts_view(role):
    page = build_dashboard(user(role), [contract("A"), contract("B", "Synthetic Radiology")], today=TODAY)
    assert page["view"] is VIEWS["all"]
    assert page["scope"] == "All departments" and page["department_choices"]


def test_user_admin_has_no_dashboard():
    assert build_dashboard(user("User Admin"), [contract("A")], today=TODAY) is None
