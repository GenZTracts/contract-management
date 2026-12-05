"""Numbers for the contracts dashboard. Pure functions, no database access."""

from decimal import Decimal

from app.contract_status import ACTIVE, COMING_DUE, EXPIRED

STATUS_ORDER = (EXPIRED, COMING_DUE, ACTIVE)
STATUS_TONE = {EXPIRED: "expired", COMING_DUE: "due", ACTIVE: "active"}
UPCOMING_LIMIT = 5

# Categorical slots in a fixed order, checked for color-blind separation with the
# data-viz palette validator. Status red/yellow/green are reserved for status, so
# they are not used here. Anything past the fifth category folds into "Other".
PIE_COLORS = ("#f47230", "#257de0", "#ee7fac", "#6a4ce2", "#00b894")
OTHER_COLOR = "#8c9893"
OTHER_NAME = "Other"

# The pie is an SVG circle drawn as a stroke, so a full turn is 50 units
# (circumference of a circle with r = 50 / 2π ≈ 7.9577). GAP is the white
# separator between slices.
PIE_UNITS = 50.0
PIE_GAP = 0.25


def money(value: Decimal) -> str:
    return f"${value:,.0f}"


def pie_slices(totals: dict[str, Decimal], counts: dict[str, int]) -> list[dict]:
    """Largest slice first, starting at 12 o'clock. Folds the tail into Other."""
    ranked = sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))
    if len(ranked) > len(PIE_COLORS):
        head = ranked[: len(PIE_COLORS)]
        tail = ranked[len(PIE_COLORS) :]
        other_total = sum((v for _, v in tail), Decimal(0))
        other_count = sum(counts[name] for name, _ in tail)
        counts = {**counts, OTHER_NAME: other_count}
        ranked = [*head, (OTHER_NAME, other_total)]
    grand_total = sum((v for _, v in ranked), Decimal(0))
    if not grand_total:
        return []
    slices = []
    used = 0.0
    for index, (name, total) in enumerate(ranked):
        length = float(total / grand_total) * PIE_UNITS
        gap = PIE_GAP if len(ranked) > 1 else 0.0
        slices.append(
            {
                "name": name,
                "value": money(total),
                "count": counts[name],
                "percent": f"{float(total / grand_total) * 100:.0f}%",
                "color": OTHER_COLOR
                if name == OTHER_NAME
                else PIE_COLORS[index % len(PIE_COLORS)],
                "dash": f"{max(length - gap, 0):.3f} {PIE_UNITS:.3f}",
                "offset": f"{-used:.3f}",
            }
        )
        used += length
    return slices


def build_dashboard(contracts: list[dict]) -> dict:
    """Summarize contracts that already carry a 'status' and 'days_label'."""
    total_value = sum((c["value"] for c in contracts), Decimal(0))

    status_counts = {s: 0 for s in STATUS_ORDER}
    status_values = {s: Decimal(0) for s in STATUS_ORDER}
    for c in contracts:
        status_counts[c["status"]] += 1
        status_values[c["status"]] += c["value"]
    total = len(contracts)
    segments = [
        {
            "status": s,
            "tone": STATUS_TONE[s],
            "count": status_counts[s],
            "width": round(status_counts[s] / total * 100, 1) if total else 0.0,
        }
        for s in STATUS_ORDER
    ]

    dept_totals: dict[str, Decimal] = {}
    dept_counts: dict[str, int] = {}
    type_totals: dict[str, Decimal] = {}
    type_counts: dict[str, int] = {}
    for c in contracts:
        dept_totals[c["department"]] = (
            dept_totals.get(c["department"], Decimal(0)) + c["value"]
        )
        dept_counts[c["department"]] = dept_counts.get(c["department"], 0) + 1
        type_totals[c["contract_type"]] = (
            type_totals.get(c["contract_type"], Decimal(0)) + c["value"]
        )
        type_counts[c["contract_type"]] = type_counts.get(c["contract_type"], 0) + 1

    upcoming = sorted(
        (c for c in contracts if c["status"] != EXPIRED), key=lambda c: c["end_date"]
    )[:UPCOMING_LIMIT]

    return {
        "total": total,
        "total_value": money(total_value),
        "status_counts": status_counts,
        "status_values": {s: money(v) for s, v in status_values.items()},
        "segments": segments,
        "pie_department": pie_slices(dept_totals, dept_counts),
        "pie_type": pie_slices(type_totals, type_counts),
        "upcoming": [
            {
                "vendor": c["vendor"],
                "end_date": c["end_date"].isoformat(),
                "days_label": c["days_label"],
                "tone": STATUS_TONE[c["status"]],
            }
            for c in upcoming
        ],
    }
