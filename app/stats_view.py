"""Numbers and SVG geometry for the statistics page.

Pure Python: no database and no web code. The page draws its charts as inline
SVG from these values, so no JavaScript or outside chart library is needed.
"""

import math
from datetime import date, timedelta
from decimal import Decimal

METRICS = ("count", "spend")
PALETTE_SIZE = 8  # department colors cycle through this many CSS tokens

# Pie chart
PIE_SIZE = 300
PIE_R = 130
# Bar chart
BAR_W, BAR_LABEL_W, BAR_H, BAR_GAP, BAR_PAD = 640, 190, 30, 14, 40
# Line chart
LINE_W, LINE_H = 760, 380
LINE_L, LINE_R, LINE_T, LINE_B = 74, 24, 20, 52


def clean_metric(metric) -> str:
    return metric if metric in METRICS else "count"


def money_short(value) -> str:
    v = float(value)
    if v >= 1_000_000:
        return f"${v / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    if v >= 1_000:
        return f"${v / 1_000:.0f}k"
    return f"${v:.0f}"


def nice_ticks(max_value, whole_numbers=False) -> list:
    """Round tick values from 0 up to at least max_value."""
    top = float(max_value)
    if top <= 0:
        return [0, 1]
    raw = top / 4
    magnitude = 10 ** math.floor(math.log10(raw))
    step = next(m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw)
    if whole_numbers:
        step = max(1, math.ceil(step))
    return [i * step for i in range(math.ceil(top / step) + 1)]


def department_stats(rows: list[dict]) -> list[dict]:
    """One entry per department: count, total value and each share of the whole."""
    totals: dict[str, dict] = {}
    for r in rows:
        d = totals.setdefault(r["department"], {"count": 0, "spend": Decimal(0)})
        d["count"] += 1
        d["spend"] += Decimal(r["value"])
    names = sorted(totals, key=str.casefold)
    all_count = sum(t["count"] for t in totals.values())
    all_spend = sum(t["spend"] for t in totals.values())
    out = []
    for i, name in enumerate(names):
        t = totals[name]
        out.append(
            {
                "name": name,
                "index": i % PALETTE_SIZE,
                "count": t["count"],
                "spend": t["spend"],
                "count_pct": 100 * t["count"] / all_count if all_count else 0.0,
                "spend_pct": float(100 * t["spend"] / all_spend) if all_spend else 0.0,
            }
        )
    return out


# ---------- Pie ----------


def _point(angle: float, radius: float) -> tuple[float, float]:
    c = PIE_SIZE / 2
    return c + radius * math.cos(angle), c + radius * math.sin(angle)


def pie_slices(depts: list[dict], metric: str) -> dict:
    pct_key = "count_pct" if metric == "count" else "spend_pct"
    drawn = [d for d in depts if d[pct_key] > 0]
    if not drawn:
        return {"slices": [], "full": None}
    if len(drawn) == 1:
        return {"slices": [], "full": drawn[0]}
    angle = -math.pi / 2  # start at 12 o'clock
    slices = []
    for d in drawn:
        sweep = 2 * math.pi * d[pct_key] / 100
        a1, a2 = angle, angle + sweep
        x1, y1 = _point(a1, PIE_R)
        x2, y2 = _point(a2, PIE_R)
        c = PIE_SIZE / 2
        large = 1 if sweep > math.pi else 0
        path = f"M {c:.1f} {c:.1f} L {x1:.2f} {y1:.2f} A {PIE_R} {PIE_R} 0 {large} 1 {x2:.2f} {y2:.2f} Z"
        lx, ly = _point((a1 + a2) / 2, PIE_R * 0.65)
        slices.append(
            {
                "name": d["name"],
                "index": d["index"],
                "pct": d[pct_key],
                "path": path,
                "label_x": round(lx, 1),
                "label_y": round(ly, 1),
                "show_label": d[pct_key] >= 6,  # small slices rely on the legend
            }
        )
        angle = a2
    return {"slices": slices, "full": None}


# ---------- Bars ----------


def bar_chart(depts: list[dict]) -> dict:
    ticks = nice_ticks(max((d["count"] for d in depts), default=0), whole_numbers=True)
    top = ticks[-1]
    plot_w = BAR_W - BAR_LABEL_W - 50
    bars = []
    for i, d in enumerate(depts):
        y = BAR_PAD + i * (BAR_H + BAR_GAP)
        width = plot_w * d["count"] / top if top else 0
        bars.append(
            {
                "name": d["name"],
                "index": d["index"],
                "count": d["count"],
                "y": y,
                "width": round(width, 1),
                "value_x": round(BAR_LABEL_W + width + 8, 1),
            }
        )
    return {
        "width": BAR_W,
        "height": BAR_PAD + len(depts) * (BAR_H + BAR_GAP) + 10,
        "label_x": BAR_LABEL_W - 12,
        "bar_h": BAR_H,
        "bars": bars,
        "grid": [
            {"x": round(BAR_LABEL_W + plot_w * t / top, 1), "label": str(int(t))}
            for t in ticks
        ]
        if top
        else [],
        "grid_top": BAR_PAD - 12,
        "grid_bottom": BAR_PAD + len(depts) * (BAR_H + BAR_GAP) - BAR_GAP + 6,
    }


# ---------- Line (spend over time) ----------


def quarter_index(d: date) -> int:
    return d.year * 4 + (d.month - 1) // 3


def _quarter_start(q: int) -> date:
    return date(q // 4, (q % 4) * 3 + 1, 1)


def _quarter_end(q: int) -> date:
    return _quarter_start(q + 1) - timedelta(days=1)


def quarterly_spend(rows: list[dict]) -> tuple[list[int], dict[str, list[Decimal]]]:
    """Spread each contract's value over the days it runs, then total per quarter.

    A contract's quarterly amounts add up exactly to its value.
    """
    if not rows:
        return [], {}
    first = min(quarter_index(r["start_date"]) for r in rows)
    last = max(quarter_index(r["end_date"]) for r in rows)
    quarters = list(range(first, last + 1))
    spend = {r["department"]: [Decimal(0)] * len(quarters) for r in rows}
    for r in rows:
        total_days = (r["end_date"] - r["start_date"]).days + 1
        if total_days < 1:
            continue
        per_day = Decimal(r["value"]) / total_days
        for q in range(
            quarter_index(r["start_date"]), quarter_index(r["end_date"]) + 1
        ):
            lo = max(r["start_date"], _quarter_start(q))
            hi = min(r["end_date"], _quarter_end(q))
            days = (hi - lo).days + 1
            if days > 0:
                spend[r["department"]][q - first] += per_day * days
    return quarters, spend


def line_chart(rows: list[dict], depts: list[dict], today: date) -> dict | None:
    quarters, spend = quarterly_spend(rows)
    if not quarters:
        return None
    ticks = nice_ticks(max(max(v) for v in spend.values()))
    top = ticks[-1]
    plot_w = LINE_W - LINE_L - LINE_R
    plot_h = LINE_H - LINE_T - LINE_B
    n = len(quarters)

    def x(i: float) -> float:
        return LINE_L + (plot_w * i / (n - 1) if n > 1 else plot_w / 2)

    def y(v: float) -> float:
        return LINE_T + plot_h - (plot_h * v / top if top else 0)

    lines = []
    for d in depts:
        values = spend[d["name"]]
        lines.append(
            {
                "name": d["name"],
                "index": d["index"],
                "points": " ".join(
                    f"{x(i):.1f},{y(float(v)):.1f}" for i, v in enumerate(values)
                ),
            }
        )

    today_q = quarter_index(today)
    today_x = None
    if quarters[0] <= today_q <= quarters[-1]:
        span = (_quarter_end(today_q) - _quarter_start(today_q)).days + 1
        frac = (today - _quarter_start(today_q)).days / span
        today_x = round(x(today_q - quarters[0] + frac), 1)

    return {
        "width": LINE_W,
        "height": LINE_H,
        "left": LINE_L,
        "right": LINE_W - LINE_R,
        "top": LINE_T,
        "bottom": LINE_T + plot_h,
        "lines": lines,
        "y_grid": [{"y": round(y(t), 1), "label": money_short(t)} for t in ticks],
        "x_labels": [
            {"x": round(x(i), 1), "label": str(q // 4)}
            for i, q in enumerate(quarters)
            if q % 4 == 0
        ],
        "today_x": today_x,
        "first_label": f"{quarters[0] // 4} Q{quarters[0] % 4 + 1}",
        "last_label": f"{quarters[-1] // 4} Q{quarters[-1] % 4 + 1}",
    }


# ---------- Whole page ----------


def build_stats(rows: list[dict], today: date, metric=None) -> dict:
    metric = clean_metric(metric)
    depts = department_stats(rows)
    return {
        "metric": metric,
        "total_count": sum(d["count"] for d in depts),
        "total_spend": sum((d["spend"] for d in depts), Decimal(0)),
        "departments": depts,
        "pie": pie_slices(depts, metric),
        "bars": bar_chart(depts),
        "line": line_chart(rows, depts, today),
        "toggle": [
            {
                "label": "Number of contracts",
                "url": "/stats?metric=count",
                "active": metric == "count",
            },
            {
                "label": "Total value",
                "url": "/stats?metric=spend",
                "active": metric == "spend",
            },
        ],
    }
