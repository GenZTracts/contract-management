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


# --- Bar, column and histogram helpers (drawn with HTML + CSS) ---------------


def with_percent(rows: list[dict], key: str) -> list[dict]:
    """Add `pct` (0-100) to each row, relative to the largest `key` value."""
    top = max((r[key] for r in rows), default=0)
    return [{**r, "pct": float(r[key] / top * 100) if top else 0.0} for r in rows]


# --- Scatterplot (SVG): value vs. days until the contract ends ----------------

SC_W, SC_H = 560, 320
SC_LEFT, SC_RIGHT, SC_TOP, SC_BOTTOM = 62, 18, 16, 46
SC_PLOT_W = SC_W - SC_LEFT - SC_RIGHT
SC_PLOT_H = SC_H - SC_TOP - SC_BOTTOM
# Value axis is logarithmic because contract values span $18K to $2.4M.
SC_Y_MIN, SC_Y_MAX = 10_000, 3_000_000
SC_Y_TICKS = ((10_000, "$10K"), (100_000, "$100K"), (1_000_000, "$1M"))
STATUS_COLORS = {"Active": "#2e7d4f", "Expiring": "#c9a227", "Expired": "#b5543c"}
STATUS_SHAPES = {"Active": "circle", "Expiring": "diamond", "Expired": "square"}


def _y(value: float) -> float:
    lo, hi = math.log10(SC_Y_MIN), math.log10(SC_Y_MAX)
    v = min(max(float(value), SC_Y_MIN), SC_Y_MAX)
    return SC_TOP + (1 - (math.log10(v) - lo) / (hi - lo)) * SC_PLOT_H


def scatter_chart(points: list[dict]) -> dict | None:
    """Geometry for the scatterplot, or None if there are no contracts."""
    if not points:
        return None
    lo = min(0, min(p["days"] for p in points)) - 30
    hi = max(0, max(p["days"] for p in points)) + 30

    def x(days: float) -> float:
        return SC_LEFT + (days - lo) / (hi - lo) * SC_PLOT_W

    dots = []
    for p in points:
        cx, cy, kind = x(p["days"]), _y(p["value"]), STATUS_SHAPES[p["status"]]
        r = 6
        dots.append(
            {
                "kind": kind,
                "cx": round(cx, 1),
                "cy": round(cy, 1),
                "r": r,
                "diamond": f"{cx:.1f},{cy - r - 1:.1f} {cx + r + 1:.1f},{cy:.1f} "
                f"{cx:.1f},{cy + r + 1:.1f} {cx - r - 1:.1f},{cy:.1f}",
                "square_x": round(cx - r + 0.5, 1),
                "square_y": round(cy - r + 0.5, 1),
                "side": 2 * r - 1,
                "color": STATUS_COLORS[p["status"]],
                "title": f"{p['vendor']} ({p['department']}): ${p['value']:,.0f}, "
                + (
                    f"ends in {p['days']} days"
                    if p["days"] >= 0
                    else f"ended {-p['days']} days ago"
                ),
            }
        )
    xticks = []
    year = math.ceil(lo / 365)
    while year * 365 <= hi:
        label = "Today" if year == 0 else f"{year:+d} yr"
        xticks.append({"x": round(x(year * 365), 1), "label": label})
        year += 1
    yticks = [{"y": round(_y(v), 1), "label": label} for v, label in SC_Y_TICKS]
    return {
        "width": SC_W,
        "height": SC_H,
        "left": SC_LEFT,
        "right": SC_W - SC_RIGHT,
        "top": SC_TOP,
        "bottom": SC_H - SC_BOTTOM,
        "dots": dots,
        "xticks": xticks,
        "yticks": yticks,
        "today_x": round(x(0), 1),
        "legend": [
            {"status": s, "kind": STATUS_SHAPES[s], "color": STATUS_COLORS[s]}
            for s in ("Active", "Expiring", "Expired")
        ],
    }
