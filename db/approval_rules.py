"""Who approves an account request, and in what order.

Manager, then VP, then Biomed, IT, Facilities and Budget/Finance in any order.
All must approve. One decline ends the request. Manager and VP only see requests
for their own departments. Written once, here.
"""

FIRST_STEPS = ("Manager", "VP")
FINAL_STEPS = ("Biomed", "IT", "Facilities", "Finance")
STEPS = FIRST_STEPS + FINAL_STEPS

# The role stored in the users table -> the step that role decides.
STEP_FOR_ROLE = {
    "Department Head": "Manager",
    "VP": "VP",
    "Biomed": "Biomed",
    "IT": "IT",
    "Facilities": "Facilities",
    "Finance": "Finance",
}


def open_steps(approved) -> tuple[str, ...]:
    """The steps that may be decided now. Empty means everyone has approved."""
    for step in FIRST_STEPS:
        if step not in approved:
            return (step,)
    return tuple(s for s in FINAL_STEPS if s not in approved)


def approved_steps(request: dict) -> set[str]:
    return {a["step"] for a in request["approvals"] if a["decision"] == "Approved"}


def reviewer_step(user: dict, request: dict) -> str | None:
    """The step this user can decide on this pending request, or None."""
    step = STEP_FOR_ROLE.get(user["role"])
    if request["status"] != "Pending" or step not in open_steps(
        approved_steps(request)
    ):
        return None
    if step in FIRST_STEPS and request["department_name"] not in (
        user.get("department_names") or []
    ):
        return None
    return step
