"""Server-side SVG pie chart geometry. No JavaScript is involved."""

import math
from decimal import Decimal

# Distinct, readable on white. Cycles if there are more departments than colors.
PALETTE = [
    "#0b2545",
    "#13808a",
    "#c9a227",
    "#6f8fb0",
    "#b5543c",
    "#7a9e7e",
    "#8a6fa8",
    "#9aa5b1",
]
CX = CY = 100
R = 90


def _point(angle: float) -> tuple[float, float]:
    return CX + R * math.cos(angle), CY + R * math.sin(angle)


def pie_slices(rows: list[dict]) -> list[dict]:
    """Turn [{'department', 'total'}] into slices with SVG paths and percentages.

    Returns [] if the grand total is zero. A single department becomes a full
    circle, because an arc cannot start and end on the same point.
    """
    grand = sum((r["total"] for r in rows), Decimal(0))
    if grand <= 0:
        return []
    slices = []
    angle = -math.pi / 2  # start at 12 o'clock
    for i, r in enumerate(rows):
        fraction = float(r["total"] / grand)
        item = {
            "department": r["department"],
            "total": r["total"],
            "percent": fraction * 100,
            "color": PALETTE[i % len(PALETTE)],
            "path": None,
            "full": fraction >= 0.9999,
        }
        if not item["full"] and fraction > 0:
            end = angle + fraction * 2 * math.pi
            x1, y1 = _point(angle)
            x2, y2 = _point(end)
            large = 1 if fraction > 0.5 else 0
            item["path"] = (
                f"M {CX} {CY} L {x1:.2f} {y1:.2f} "
                f"A {R} {R} 0 {large} 1 {x2:.2f} {y2:.2f} Z"
            )
            angle = end
        slices.append(item)
    return slices
