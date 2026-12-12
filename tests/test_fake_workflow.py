"""Tests for app/workflow.py (real) and app/fake_workflow.py (temporary samples)."""

import pytest

from app import workflow as wf
from app.fake_workflow import add_samples


def test_steps_before_the_current_one_are_done():
    t = wf.track(wf.PRE_CONTRACT, 2)
    assert [s["state"] for s in t["steps"][:4]] == ["done", "done", "current", "waiting"]
    assert t["headline"] == "In progress: Review (Department VP)"


def test_parallel_review_lists_who_is_still_pending():
    t = wf.track(wf.PRE_CONTRACT, 3, {"Biomed": wf.APPROVED, "Facilities": wf.APPROVED})
    assert t["headline"] == "Waiting on IT, Budget / finance"


def test_a_decline_stops_the_contract_and_notifies_the_requestor():
    t = wf.track(wf.CONTRACT, 2, declined_by="Contracts admin review")
    assert t["declined"] and t["steps"][2]["state"] == "declined"
    assert t["headline"] == "Declined by Contracts admin review"
    assert t["outcome"] == "The requestor was notified."


def test_a_step_outside_the_workflow_is_rejected():
    with pytest.raises(ValueError):
        wf.track(wf.CONTRACT, 99)


def test_samples_follow_the_department_filter():
    pending = {"count": 0, "rows": []}
    assert add_samples(pending, [])["count"] == 5
    only = add_samples(pending, ["Synthetic Radiology"])
    assert only["count"] == 1 and only["rows"][0]["sample"]


def test_priority_follows_the_deadline():
    from datetime import date, timedelta

    from app.home_summary import deadline_info

    today = date(2026, 12, 10)
    assert deadline_info(today + timedelta(days=30), today)["priority"] == "High"
    assert deadline_info(today - timedelta(days=3), today)["days_text"] == "3 days overdue"
    assert deadline_info(today + timedelta(days=120), today)["priority"] == "Medium"
    assert deadline_info(today + timedelta(days=400), today)["priority"] == "Low"
    assert deadline_info(None, today)["deadline"] == "Not set"


def test_pending_list_is_sorted_high_to_low():
    rows = add_samples({"count": 0, "rows": []}, [])["rows"]
    ranks = [r["rank"] for r in rows]
    assert ranks == sorted(ranks) and rows[0]["priority"] == "High"


def test_compliance_tiles_and_their_colours():
    from app.compliance import build_compliance
    from app.fake_workflow import COMPLIANCE_FIGURES

    contracts = [{"loaded_by": "A"}, {"loaded_by": None}, {"loaded_by": ""}]
    tiles = {t["label"]: t for t in build_compliance(contracts, COMPLIANCE_FIGURES)}
    assert len(tiles) == 6
    assert tiles["Required BAA compliance"]["value"] == "96%"
    assert tiles["Required BAA compliance"]["tone"] == "good"
    assert tiles["Missing required BAAs"]["tone"] == "bad"
    assert tiles["Security reviews pending"]["tone"] == "warn"
    # The one tile counted from real data.
    owners = tiles["Contracts without owners"]
    assert owners["value"] == "2" and not owners["sample"]
    zero = build_compliance([{"loaded_by": "A"}], {"missing_baas": 0})
    assert [t["tone"] for t in zero] == ["good", "good"]


def test_steps_after_a_decline_are_cancelled():
    t = wf.track(wf.PRE_CONTRACT, 2, declined_by="Department VP")
    states = [s["state"] for s in t["steps"]]
    assert states == ["done", "done", "declined"] + ["cancelled"] * 3
    parallel = t["steps"][3]["members"]
    assert {m["state"] for m in parallel} == {"cancelled"}
    # nothing is cancelled when there is no decline
    ok = wf.track(wf.PRE_CONTRACT, 2)
    assert "cancelled" not in [s["state"] for s in ok["steps"]]


def test_status_is_one_or_two_words():
    assert wf.track(wf.PRE_CONTRACT, 2)["status"] == "In progress"
    assert wf.track(wf.PRE_CONTRACT, 3, {"Biomed": wf.APPROVED})["status"] == "In progress"
    assert wf.track(wf.PRE_CONTRACT, 2, declined_by="Department VP")["status"] == "Declined"
