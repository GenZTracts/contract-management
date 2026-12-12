"""Server-side bar chart numbers. No JavaScript is involved."""

from decimal import Decimal

# Categorical colours for the bar swatches, in a fixed order. Cycles if there are more
# rows than colours.
PALETTE = [
    "#257de0",
    "#f47230",
    "#00b894",
    "#f2a600",
    "#ee7fac",
    "#008a17",
    "#6a4ce2",
    "#ec4647",
]
# --- Horizontal bars (spending per contract type or per supervisor) -----------


def bar_rows(rows: list[dict]) -> list[dict]:
    """Turn [{'label', 'total'}] (largest first) into bars with percents.

    `percent` is the share of the grand total; `width` is scaled so the largest
    bar fills the track, which makes small differences easier to see.
    """
    grand = sum((r["total"] for r in rows), Decimal(0))
    if grand <= 0:
        return []
    biggest = max(r["total"] for r in rows)
    return [
        {
            "label": r["label"],
            "total": r["total"],
            "percent": float(r["total"] / grand * 100),
            "width": float(r["total"] / biggest * 100),
            "color": PALETTE[i % len(PALETTE)],
        }
        for i, r in enumerate(rows)
    ]
