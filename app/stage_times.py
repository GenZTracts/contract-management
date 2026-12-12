"""Average days a contract spends at each approval stage, for the Dashboard graph.

The stages are the ones on the pizza tracker (app/workflow.py).
"""

from app import workflow as wf


def build_stage_times(days: dict[str, list[float]]) -> list[dict]:
    """One group per workflow, one bar per tracker step, in tracker order.

    `days` maps a workflow name to the average days for each of its steps. Bars are
    scaled to the longest stage in either workflow, so the two can be compared.
    """
    longest = max((d for values in days.values() for d in values), default=0)
    groups = []
    for flow in wf.WORKFLOWS:
        values = days.get(flow["name"], [])
        if len(values) != len(flow["steps"]):
            continue  # a stage list that no longer matches the tracker is not drawn
        bars = []
        for step, value in zip(flow["steps"], values):
            members = step.get("members", ())
            bars.append(
                {
                    "label": step["label"],
                    "who": ", ".join(members) or step.get("detail", ""),  # who does it, under the task name
                    "days": value,
                    "width": round(value / longest * 100, 1) if longest else 0,
                }
            )
        groups.append({"name": flow["name"], "total": round(sum(values), 1), "bars": bars})
    return groups
