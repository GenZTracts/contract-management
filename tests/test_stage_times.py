"""The "average days at each approval stage" graph on the Dashboard."""

import re

import pytest

from app import workflow as wf
from app.fake_stage_times import SAMPLE_STAGE_DAYS
from app.stage_times import build_stage_times
from tests.test_home import (
    CONTRACT_ADMIN,
    MANAGER,
    db,  # noqa: F401 - fixtures
    detailed,  # noqa: F401
    open_page,
)


def graph(page: str) -> str:
    return page.split('id="stage-times"')[1].split("</section>")[0]


def test_there_is_a_bar_for_every_stage_on_the_pizza_tracker_in_order():
    groups = build_stage_times(SAMPLE_STAGE_DAYS)
    assert [g["name"] for g in groups] == [w["name"] for w in wf.WORKFLOWS]
    for group, flow in zip(groups, wf.WORKFLOWS):
        assert [b["label"] for b in group["bars"]] == [s["label"] for s in flow["steps"]]


def test_bars_are_scaled_to_the_longest_stage_of_either_workflow():
    groups = build_stage_times(SAMPLE_STAGE_DAYS)
    bars = [b for g in groups for b in g["bars"]]
    longest = max(b["days"] for b in bars)
    assert max(b["width"] for b in bars) == 100
    assert all(b["width"] == round(b["days"] / longest * 100, 1) for b in bars)
    assert groups[0]["total"] == sum(SAMPLE_STAGE_DAYS[wf.PRE_CONTRACT["name"]])


def test_missing_or_mismatched_figures_are_not_drawn():
    assert build_stage_times({}) == []
    assert build_stage_times({wf.CONTRACT["name"]: [1.0, 2.0]}) == []


@pytest.mark.parametrize("user", [CONTRACT_ADMIN, MANAGER])
def test_dashboard_shows_the_graph_labeled_as_sample_data(detailed, monkeypatch, user):  # noqa: F811
    card = graph(open_page(monkeypatch, user, "/dashboard"))
    assert "Average days at each approval stage" in card and "Sample data" in card
    assert card.count("<progress") == sum(len(w["steps"]) for w in wf.WORKFLOWS)
    assert "Department VP" in card and "Gifford CEO" in card and "Initiate DocuSign" in card
    assert "Biomed, IT, Facilities, Budget / finance" in card


def test_the_graph_has_no_drill_down(detailed, monkeypatch):  # noqa: F811
    card = graph(open_page(monkeypatch, CONTRACT_ADMIN, "/dashboard"))
    assert not re.search(r"<a\b|href=|<form|<button", card)


def test_the_graph_is_only_on_the_dashboard(detailed, monkeypatch):  # noqa: F811
    for path in ("/", "/contracts"):
        assert 'id="stage-times"' not in open_page(monkeypatch, CONTRACT_ADMIN, path)
