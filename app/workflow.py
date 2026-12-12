"""The two workflows a new contract goes through, from the workflow diagrams.

1. Pre-contract approval: the request is approved before any contract work starts.
   Supervisor / user -> Department manager -> Department VP -> Biomed, IT, Facilities
   and Budget / finance in parallel -> Initiate contract workflow -> Notify requestor.
   A decline at any review ends the request and notifies the requestor.
2. Contract workflow: intake form and documents, Finance schedule pricing and
   Contracts admin review in parallel, then DocuSign: vendor signature, CEO
   signature, Gifford CEO signature, pull the executed contract into the app, and
   load it into approved contracts. A decline notifies the requestor.

Pure functions, no database access. track() turns "where a contract is" into the list
of steps the Home page draws.
"""

# State of one step.
DONE, CURRENT, WAITING, DECLINED = "done", "current", "waiting", "declined"
# Steps after a decline will not happen, so they are shown greyed out.
CANCELLED = "cancelled"
# State of one reviewer inside a parallel step.
APPROVED, PENDING = "approved", "pending"

PRE_CONTRACT = {
    "name": "Pre-contract approval",
    "number": 1,
    "steps": (
        {"label": "Request initiated", "detail": "Supervisor / user"},
        {"label": "Review", "detail": "Department manager"},
        {"label": "Review", "detail": "Department VP"},
        {
            "label": "Review",
            "detail": "In parallel",
            "members": ("Biomed", "IT", "Facilities", "Budget / finance"),
        },
        {"label": "Initiate contract workflow"},
        {"label": "Notify requestor"},
    ),
}

CONTRACT = {
    "name": "Contract workflow",
    "number": 2,
    "steps": (
        {"label": "Fill contract intake form", "detail": "Supervisor / user"},
        {"label": "Upload supporting documents", "detail": "Supervisor / user"},
        {
            "label": "Review",
            "detail": "In parallel",
            "members": ("Finance schedule pricing", "Contracts admin review"),
        },
        {"label": "Initiate DocuSign"},
        {"label": "Initiate vendor signature"},
        {
            "label": "Initiate CEO signature",
            "detail": "After the vendor signature is complete",
        },
        {
            "label": "Signature",
            "detail": "Gifford CEO",
        },
        {"label": "Pull executed contract", "detail": "Into the Gifford Contract App"},
        {"label": "Load into approved contracts"},
    ),
}
WORKFLOWS = (PRE_CONTRACT, CONTRACT)


def track(
    workflow: dict,
    at: int,
    decisions: dict | None = None,
    declined_by: str | None = None,
) -> dict:
    """Where a contract stands in one workflow.

    `at` is the index of the step it is on now: earlier steps are done, later ones
    are waiting. For a parallel step, `decisions` maps each reviewer to APPROVED,
    PENDING or DECLINED (a reviewer not listed is pending). `declined_by` names the
    step or reviewer that declined; the contract stops there and the requestor is
    told.
    """
    steps = workflow["steps"]
    if not 0 <= at < len(steps):
        raise ValueError(f"step {at} is not in {workflow['name']}")
    decisions = decisions or {}

    shown = []
    for i, step in enumerate(steps):
        if i < at:
            state = DONE
        elif i == at:
            state = DECLINED if declined_by else CURRENT
        else:
            state = CANCELLED if declined_by else WAITING
        members = []
        for name in step.get("members", ()):
            if i < at:
                result = APPROVED
            elif i == at:
                result = DECLINED if name == declined_by else decisions.get(name, PENDING)
            else:
                result = CANCELLED if declined_by else PENDING
            members.append({"label": name, "state": result})
        shown.append(
            {
                "label": step["label"],
                "detail": step.get("detail", ""),
                "state": state,
                "members": members,
            }
        )

    current = shown[at]
    if declined_by:
        headline = f"Declined by {declined_by}"
        tone = DECLINED
    elif current["members"]:
        waiting = [m["label"] for m in current["members"] if m["state"] == PENDING]
        headline = "Waiting on " + ", ".join(waiting or [m["label"] for m in current["members"]])
        tone = "review"
    else:
        who = f" ({current['detail']})" if current["detail"] else ""
        headline = f"In progress: {current['label']}{who}"
        tone = "review"
    return {
        "workflow": workflow["name"],
        "stage": f"{workflow['number']} of {len(WORKFLOWS)}",
        "steps": shown,
        "headline": headline,
        "status": "Declined" if declined_by else "In progress",
        "tone": tone,
        "declined": bool(declined_by),
        "outcome": "The requestor was notified." if declined_by else "",
    }
