"""Server-side SVG pie chart geometry. No JavaScript is involved."""

import math
from decimal import Decimal

# Categorical colours for the pie, in a fixed order. They are told apart by lightness
# and hue even with colour-blindness, and the legend always names each slice.
# Cycles if there are more departments than colours.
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


# --- Total spending per year (line chart) -------------------------------------

# Sized for a card about half the width of the page.
TREND_WIDTH = 560
TREND_HEIGHT = 250
TREND_LEFT = 56  # room for y-axis labels
TREND_RIGHT = 30  # half a year label, so the last year is not cut off
TREND_TOP = 30  # room for the last point's label
TREND_BOTTOM = 34  # room for x-axis labels


def money_short(amount: float) -> str:
    """$0, $250K, $1.5M: short labels for axis ticks."""
    if amount >= 1_000_000:
        return f"${amount / 1_000_000:,.1f}M".replace(".0M", "M")
    if amount >= 1_000:
        return f"${amount / 1_000:,.0f}K"
    return f"${amount:,.0f}"


def _nice_step(largest: float, ticks: int = 4) -> float:
    raw = largest / ticks
    magnitude = 10 ** math.floor(math.log10(raw))
    for multiple in (1, 2, 2.5, 5, 10):
        if multiple * magnitude >= raw:
            return multiple * magnitude
    return 10 * magnitude


def spending_by_year(contracts: list[dict]) -> dict | None:
    """Total contract value per start year, laid out as an SVG line chart.

    Each contract's whole value counts in the year it started. Years between the
    first and last with no new contracts are included at $0.
    Returns None when there are no contracts.
    """
    if not contracts:
        return None
    totals: dict[int, Decimal] = {}
    for c in contracts:
        year = c["start_date"].year
        totals[year] = totals.get(year, Decimal(0)) + c["value"]
    years = list(range(min(totals), max(totals) + 1))
    values = [totals.get(y, Decimal(0)) for y in years]

    largest = float(max(values))
    step = _nice_step(largest) if largest > 0 else 1.0
    y_max = step * max(1, math.ceil(largest / step))

    plot_w = TREND_WIDTH - TREND_LEFT - TREND_RIGHT
    plot_h = TREND_HEIGHT - TREND_TOP - TREND_BOTTOM
    base_y = TREND_TOP + plot_h

    def x_of(i: int) -> float:
        if len(years) == 1:
            return round(TREND_LEFT + plot_w / 2, 2)
        return round(TREND_LEFT + plot_w * i / (len(years) - 1), 2)

    def y_of(value: float) -> float:
        return round(base_y - plot_h * value / y_max, 2)

    points = [
        {"year": y, "total": v, "x": x_of(i), "y": y_of(float(v))}
        for i, (y, v) in enumerate(zip(years, values))
    ]
    ticks = []
    tick = 0.0
    while tick <= y_max + step / 2:
        ticks.append({"label": money_short(tick), "y": y_of(tick)})
        tick += step
    return {
        "width": TREND_WIDTH,
        "height": TREND_HEIGHT,
        "left": TREND_LEFT,
        "right": TREND_WIDTH - TREND_RIGHT,
        "base_y": base_y,
        "points": points,
        "polyline": " ".join(f"{p['x']},{p['y']}" for p in points),
        "ticks": ticks,
    }
