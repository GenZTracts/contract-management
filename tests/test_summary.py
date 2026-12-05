"""Tests for app/summary.py: active, due soon and expired counts."""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.summary import contract_state, contract_summary

TODAY = date(2026, 12, 5)


def ending(days_from_today: int, value: str = "100") -> dict:
    return {
        "end_date": TODAY + timedelta(days=days_from_today),
        "value": Decimal(value),
    }


def test_counts_each_group():
    summary = contract_summary([ending(-10), ending(-1), ending(5), ending(200)], TODAY)
    assert summary["active"] == 2
    assert summary["due_soon"] == 1
    assert summary["expired"] == 2


def test_ending_today_is_due_soon_only():
    summary = contract_summary([ending(0)], TODAY)
    assert (summary["active"], summary["due_soon"], summary["expired"]) == (0, 1, 0)


def test_due_soon_window_is_30_days_inclusive():
    assert contract_summary([ending(30)], TODAY)["due_soon"] == 1
    assert contract_summary([ending(31)], TODAY)["due_soon"] == 0


def test_due_soon_contracts_also_count_as_active():
    summary = contract_summary([ending(1)], TODAY)
    assert (summary["active"], summary["due_soon"]) == (1, 1)


def test_ended_yesterday_is_expired():
    summary = contract_summary([ending(-1)], TODAY)
    assert (summary["active"], summary["due_soon"], summary["expired"]) == (0, 0, 1)


def test_total_spending_adds_every_contract():
    summary = contract_summary([ending(-5, "100.50"), ending(50, "200.25")], TODAY)
    assert summary["total_spending"] == Decimal("300.75")


def test_no_contracts():
    summary = contract_summary([], TODAY)
    assert summary["active"] == summary["due_soon"] == summary["expired"] == 0
    assert summary["total_spending"] == Decimal(0)


@pytest.mark.parametrize(
    "days, state",
    [
        (-365, "expired"),
        (-1, "expired"),
        (0, "due_soon"),
        (1, "due_soon"),
        (30, "due_soon"),
        (31, "active"),
        (2000, "active"),
    ],
)
def test_contract_state_boundaries(days, state):
    assert contract_state(TODAY + timedelta(days=days), TODAY) == state


def test_states_agree_with_summary_counts():
    contracts = [ending(d) for d in (-40, -1, 0, 10, 30, 31, 400)]
    states = [contract_state(c["end_date"], TODAY) for c in contracts]
    summary = contract_summary(contracts, TODAY)
    assert states.count("expired") == summary["expired"]
    assert states.count("due_soon") == summary["due_soon"]
    # Summary "active" also includes due-soon contracts, except one ending today.
    assert states.count("active") == summary["active"] - (summary["due_soon"] - 1)
