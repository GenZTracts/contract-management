"""Server-side chart geometry. Charts are inline SVG, so no JavaScript is needed."""

import math
from decimal import Decimal

# Categorical colors, assigned in this fixed order (checked for colorblind
# separation). A department always keeps the same color: colors follow the
# department's alphabetical position, not its size.
PIE_COLORS = [
    "#257de0",
    "#f47230",
    "#00b894",
    "#f2a600",
    "#ee7fac",
    "#008a17",
    "#6a4ce2",
    "#ec4647",
]
OTHER_COLOR = "#8c8c8c"
OTHER = "Other departments"
# Slice labels need dark text on yellow; white everywhere else.
DARK_TEXT_ON = {"#f2a600"}

# SVG geometry: a 200 x 200 viewBox with the pie centered.
CENTER = 100.0
RADIUS = 96.0
# Percent labels sit this far out from the center, and only on slices big
# enough to hold them. Smaller slices are still listed in the legend.
LABEL_RADIUS = RADIUS * 0.62
MIN_LABEL_PERCENT = 6.0


def _point(angle: float, radius: float) -> tuple[float, float]:
    # Angle 0 is 12 o'clock; angles grow clockwise.
    return (
        round(CENTER + radius * math.sin(angle), 2),
        round(CENTER - radius * math.cos(angle), 2),
    )


def department_spending(contracts: list[dict]) -> list[dict]:
    """Total contract value per department, as pie slices, largest first.

    Each slice has: department, total, percent, color, text_color, path
    (SVG path data, or None for a single slice that is the whole circle),
    and label_x / label_y (None when the slice is too small for a label).
    """
    totals: dict[str, Decimal] = {}
    for c in contracts:
        totals[c["department"]] = totals.get(c["department"], Decimal(0)) + c["value"]
    grand_total = sum(totals.values(), Decimal(0))
    if not totals or grand_total <= 0:
        return []

    # More departments than colors: keep the largest, fold the rest into Other.
    if len(totals) > len(PIE_COLORS):
        by_size = sorted(totals, key=lambda n: (-totals[n], n.casefold()))
        keep = by_size[: len(PIE_COLORS) - 1]
        other = sum((totals[n] for n in by_size[len(keep) :]), Decimal(0))
        totals = {n: totals[n] for n in keep}
        totals[OTHER] = other

    named = sorted((n for n in totals if n != OTHER), key=str.casefold)
    color_of = {name: PIE_COLORS[i] for i, name in enumerate(named)}
    color_of[OTHER] = OTHER_COLOR

    slices = []
    start = 0.0
    # Largest first, clockwise from 12 o'clock; Other always last.
    for name in sorted(totals, key=lambda n: (n == OTHER, -totals[n], n.casefold())):
        share = float(totals[name] / grand_total)
        end = start + share * math.tau
        x1, y1 = _point(start, RADIUS)
        x2, y2 = _point(end, RADIUS)
        large_arc = 1 if share > 0.5 else 0
        path = (
            None
            if share >= 0.9999
            else f"M {CENTER} {CENTER} L {x1} {y1} "
            f"A {RADIUS} {RADIUS} 0 {large_arc} 1 {x2} {y2} Z"
        )
        percent = share * 100
        label_x = label_y = None
        if percent >= MIN_LABEL_PERCENT:
            label_x, label_y = _point((start + end) / 2, LABEL_RADIUS)
        color = color_of[name]
        slices.append(
            {
                "department": name,
                "total": totals[name],
                "percent": percent,
                "color": color,
                "text_color": "#0b0b0b" if color in DARK_TEXT_ON else "#ffffff",
                "path": path,
                "label_x": label_x,
                "label_y": label_y,
            }
        )
        start = end
    return slices


# --- Total spending per year (line chart) -------------------------------------

# Sized for one of the four narrow columns under the summary boxes.
TREND_WIDTH = 320
TREND_HEIGHT = 240
TREND_LEFT = 50  # room for y-axis labels
TREND_RIGHT = 26  # half a year label, so the last year is not cut off
TREND_TOP = 26  # room for the last point's label
TREND_BOTTOM = 32  # room for x-axis labels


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
