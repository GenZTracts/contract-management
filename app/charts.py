"""Geometry for the dashboard charts.

Pure functions: no database and no HTML. They turn the contract list into numbers
(angles, x/y positions, bar sizes) and the Jinja templates draw them as plain SVG.
That keeps the page free of JavaScript, as the project rules require.
"""

import calendar
from collections import Counter, defaultdict
from datetime import date, timedelta
from math import ceil, cos, floor, log10, pi, sin

STATUS_ORDER = [("ok", "Active"), ("soon", "Coming due"), ("expired", "Expired")]
STATUS_SHAPES = {"ok": "circle", "soon": "diamond", "expired": "square"}

# Each contract type keeps one fixed color slot (color follows the entity, never its
# rank). The slot colors live in contracts.css as .slot-1 ... .slot-7.
TYPE_SLOTS = {
    "consulting": 1,
    "equipment lease": 2,
    "maintenance": 3,
    "software license": 4,
    "staffing agency": 5,
    "supplies": 6,
}
OTHER_SLOT = 7


# --- Number helpers ----------------------------------------------------------


def money_compact(value: float, strip_zero: bool = True) -> str:
    """$7M, $2.4M, $415K, $900."""
    v = float(value)
    if v >= 1_000_000:
        text = f"{v / 1_000_000:.1f}"
        if strip_zero:
            text = text.rstrip("0").rstrip(".")
        return f"${text}M"
    if v >= 1_000:
        return f"${v / 1_000:.0f}K"
    return f"${v:.0f}"


def _nice_step(span: float, target: int) -> float:
    if span <= 0:
        return 1
    raw = span / target
    magnitude = 10 ** floor(log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * magnitude + 1e-12:
            return m * magnitude
    return 10 * magnitude


def linear_ticks(lo: float, hi: float, target: int = 5) -> list[float]:
    """Round tick values that fall inside [lo, hi]."""
    step = _nice_step(hi - lo, target)
    tick = ceil(lo / step - 1e-9) * step
    ticks = []
    while tick <= hi + 1e-9:
        ticks.append(round(tick, 10))
        tick += step
    return ticks


def nice_axis(top: float, target: int = 4) -> tuple[float, list[float]]:
    """Axis maximum and ticks from 0, rounded up to a clean number."""
    if top <= 0:
        return 1, [0, 1]
    step = _nice_step(top, target)
    maximum = ceil(top / step - 1e-9) * step
    count = round(maximum / step)
    return maximum, [round(i * step, 10) for i in range(count + 1)]


# --- Pie / donut -------------------------------------------------------------


def _point(cx: float, cy: float, r: float, angle: float) -> tuple[float, float]:
    """A point on a circle; angle 0 is 12 o'clock, increasing clockwise."""
    return cx + r * sin(angle), cy - r * cos(angle)


def arc_path(
    cx: float, cy: float, r_out: float, r_in: float, a0: float, a1: float
) -> str:
    """SVG path for a pie slice (r_in = 0) or a donut segment. Angles in radians."""
    sweep = a1 - a0
    if sweep >= 2 * pi - 1e-9:  # a single slice that is the whole circle
        top, bottom = cy - r_out, cy + r_out
        d = (
            f"M {cx:.2f} {top:.2f} A {r_out} {r_out} 0 1 1 {cx:.2f} {bottom:.2f} "
            f"A {r_out} {r_out} 0 1 1 {cx:.2f} {top:.2f} Z"
        )
        if r_in:
            d += (
                f" M {cx:.2f} {cy - r_in:.2f} A {r_in} {r_in} 0 1 0 {cx:.2f} "
                f"{cy + r_in:.2f} A {r_in} {r_in} 0 1 0 {cx:.2f} {cy - r_in:.2f} Z"
            )
        return d
    large = 1 if sweep > pi else 0
    x0, y0 = _point(cx, cy, r_out, a0)
    x1, y1 = _point(cx, cy, r_out, a1)
    if not r_in:
        return (
            f"M {cx:.2f} {cy:.2f} L {x0:.2f} {y0:.2f} "
            f"A {r_out} {r_out} 0 {large} 1 {x1:.2f} {y1:.2f} Z"
        )
    xi1, yi1 = _point(cx, cy, r_in, a1)
    xi0, yi0 = _point(cx, cy, r_in, a0)
    return (
        f"M {x0:.2f} {y0:.2f} A {r_out} {r_out} 0 {large} 1 {x1:.2f} {y1:.2f} "
        f"L {xi1:.2f} {yi1:.2f} A {r_in} {r_in} 0 {large} 0 {xi0:.2f} {yi0:.2f} Z"
    )


def pie_slices(
    items: list[dict], cx: float, cy: float, r_out: float, r_in: float = 0
) -> list[dict]:
    """Add share (%) and an SVG path to each item, clockwise from 12 o'clock.

    An item whose value is 0 gets no path (and so draws nothing).
    """
    total = sum(i["value"] for i in items)
    angle = 0.0
    out = []
    for item in items:
        share = item["value"] / total if total else 0
        path = None
        if item["value"] > 0:
            path = arc_path(cx, cy, r_out, r_in, angle, angle + share * 2 * pi)
        angle += share * 2 * pi
        out.append({**item, "share": round(share * 100, 1), "path": path})
    return out


def status_donut(contracts: list[dict]) -> dict:
    counts = Counter(c["status"]["level"] for c in contracts)
    items = [
        {"level": level, "label": label, "value": counts[level]}
        for level, label in STATUS_ORDER
    ]
    return {"slices": pie_slices(items, 90, 90, 82, 52), "total": len(contracts)}


def type_pie(contracts: list[dict]) -> dict:
    """Contract value by type. Unknown types fold into one gray 'Other' slice."""
    values: dict[str, float] = defaultdict(float)
    counts: Counter = Counter()
    for c in contracts:
        values[c["contract_type"]] += float(c["value"])
        counts[c["contract_type"]] += 1
    items = [
        {
            "label": t.title(),
            "slot": TYPE_SLOTS[t],
            "value": v,
            "count": counts[t],
        }
        for t, v in sorted(values.items(), key=lambda kv: -kv[1])
        if t in TYPE_SLOTS
    ]
    other = [t for t in values if t not in TYPE_SLOTS]
    if other:
        items.append(
            {
                "label": "Other",
                "slot": OTHER_SLOT,
                "value": sum(values[t] for t in other),
                "count": sum(counts[t] for t in other),
            }
        )
    return {
        "slices": pie_slices(items, 90, 90, 82, 0),
        "total": sum(i["value"] for i in items),
    }


# --- Columns -----------------------------------------------------------------


def rounded_top(x: float, y: float, w: float, h: float, r: float = 4) -> str:
    """A bar with rounded top corners and a square base (4px by default)."""
    r = min(r, h, w / 2)
    return (
        f"M {x:.2f} {y + h:.2f} L {x:.2f} {y + r:.2f} Q {x:.2f} {y:.2f} {x + r:.2f} {y:.2f} "
        f"L {x + w - r:.2f} {y:.2f} Q {x + w:.2f} {y:.2f} {x + w:.2f} {y + r:.2f} "
        f"L {x + w:.2f} {y + h:.2f} Z"
    )


def ending_columns(contracts: list[dict]) -> dict:
    """How many contracts end in each calendar year (zero years included)."""
    width, height = 480, 310
    left, right, top, bottom = 38, 8, 22, 30
    per_year = Counter(c["end_date"].year for c in contracts)
    first, last = min(per_year), max(per_year)
    years = list(range(first, last + 1))
    y_max, tick_values = nice_axis(max(per_year.values()), 4)
    plot_w, plot_h = width - left - right, height - top - bottom
    baseline = top + plot_h
    slot = plot_w / len(years)
    bar_w = max(6, min(24, slot - 8))
    columns = []
    for i, year in enumerate(years):
        count = per_year.get(year, 0)
        bar_h = count / y_max * plot_h
        x = left + slot * i + (slot - bar_w) / 2
        columns.append(
            {
                "year": year,
                "count": count,
                "path": rounded_top(x, baseline - bar_h, bar_w, bar_h)
                if count
                else None,
                "cx": round(x + bar_w / 2, 2),
                "value_y": round(baseline - bar_h - 6, 2),
            }
        )
    return {
        "width": width,
        "height": height,
        "left": left,
        "plot_right": width - right,
        "baseline": baseline,
        "label_y": baseline + 18,
        "columns": columns,
        "ticks": [
            {"label": f"{t:g}", "y": round(baseline - t / y_max * plot_h, 2)}
            for t in tick_values
        ],
    }


# --- Time series (line and area) --------------------------------------------


def quarter_end(d: date) -> date:
    month = ((d.month - 1) // 3 + 1) * 3
    return date(d.year, month, calendar.monthrange(d.year, month)[1])


def quarter_ends(first: date, last: date) -> list[date]:
    ends = []
    q = quarter_end(first)
    stop = quarter_end(last)
    while q <= stop:
        ends.append(q)
        q = quarter_end(q + timedelta(days=1))
    return ends


def in_force_series(contracts: list[dict]) -> list[dict]:
    """At each quarter-end: contracts in force and their combined value."""
    points = []
    quarters = quarter_ends(
        min(c["start_date"] for c in contracts), max(c["end_date"] for c in contracts)
    )
    for q in quarters:
        live = [c for c in contracts if c["start_date"] <= q <= c["end_date"]]
        points.append(
            {
                "date": q,
                "count": len(live),
                "value": sum(float(c["value"]) for c in live),
            }
        )
    return points


def time_series(points: list[dict], key: str, as_of: date, noun: str) -> dict:
    """Line/area geometry for one measure ("count" or "value") over quarter-ends."""
    width, height = 560, 250
    left, right, top, bottom = 48, 16, 28, 30
    is_money = key == "value"
    fmt = money_compact if is_money else (lambda v: f"{v:g}")
    y_max, tick_values = nice_axis(max(p[key] for p in points), 4)
    plot_w, plot_h = width - left - right, height - top - bottom
    baseline = top + plot_h
    n = len(points)

    def x_at(i: int) -> float:
        return left + (plot_w / 2 if n == 1 else plot_w * i / (n - 1))

    def y_at(v: float) -> float:
        return baseline - v / y_max * plot_h

    coords = [(x_at(i), y_at(p[key])) for i, p in enumerate(points)]
    line = "M " + " L ".join(f"{x:.2f} {y:.2f}" for x, y in coords)
    area = f"{line} L {coords[-1][0]:.2f} {baseline:.2f} L {coords[0][0]:.2f} {baseline:.2f} Z"

    dots = []
    for (x, y), p in zip(coords, points):
        shown = fmt(p[key]) if is_money else f"{p[key]:g}"
        dots.append(
            {
                "x": round(x, 2),
                "y": round(y, 2),
                "title": f"{p['date'].strftime('%b %d, %Y')}: {shown} {noun}",
            }
        )

    now = None
    elapsed = [i for i, p in enumerate(points) if p["date"] <= as_of]
    if elapsed:
        i = elapsed[-1]
        now = {
            "x": dots[i]["x"],
            "y": dots[i]["y"],
            "label": f"Now: {fmt(points[i][key])}",
            "anchor": "end" if i > n * 0.6 else "start",
        }
    return {
        "width": width,
        "height": height,
        "left": left,
        "plot_right": width - right,
        "baseline": baseline,
        "line": line,
        "area": area,
        "ticks": [{"label": fmt(t), "y": round(y_at(t), 2)} for t in tick_values],
        "x_labels": [
            {"label": str(p["date"].year), "x": dots[i]["x"]}
            for i, p in enumerate(points)
            if p["date"].month == 3
        ],
        "dots": dots,
        "now": now,
        "label_y": baseline + 18,
    }


# --- Scatter -----------------------------------------------------------------


def scatter(contracts: list[dict]) -> dict:
    """Each contract as a dot: days until it ends (x) against its value (y, log)."""
    width, height = 560, 300
    left, right, top, bottom = 52, 16, 18, 44
    plot_w, plot_h = width - left - right, height - top - bottom
    baseline = top + plot_h

    days = [c["status"]["days_left"] for c in contracts]
    lo, hi = min(days + [0]), max(days + [0])
    pad = max((hi - lo) * 0.04, 1)
    x_lo, x_hi = lo - pad, hi + pad

    values = [float(c["value"]) for c in contracts]
    e_lo, e_hi = floor(log10(min(values))), ceil(log10(max(values)))
    if e_lo == e_hi:
        e_hi += 1

    def x_at(d: float) -> float:
        return left + (d - x_lo) / (x_hi - x_lo) * plot_w

    def y_at(v: float) -> float:
        return baseline - (log10(v) - e_lo) / (e_hi - e_lo) * plot_h

    points = []
    for c, d, v in zip(contracts, days, values):
        status = c["status"]
        points.append(
            {
                "x": round(x_at(d), 2),
                "y": round(y_at(v), 2),
                "level": status["level"],
                "shape": STATUS_SHAPES[status["level"]],
                "title": (
                    f"{c['counterparty']} ({c['department']}): {status['label']}, "
                    f"{status['headline']}, ${v:,.0f}"
                ),
            }
        )
    return {
        "width": width,
        "height": height,
        "left": left,
        "plot_right": width - right,
        "top": top,
        "baseline": baseline,
        "label_y": baseline + 18,
        "points": points,
        "x_ticks": [
            {"label": f"{t:g}", "x": round(x_at(t), 2)}
            for t in linear_ticks(x_lo, x_hi, 10)
        ],
        "y_ticks": [
            {"label": money_compact(10**e), "y": round(y_at(10**e), 2)}
            for e in range(e_lo, e_hi + 1)
        ],
        "today_x": round(x_at(0), 2),
    }


# --- Heatmap, rankings, headline numbers -------------------------------------


def heatmap(contracts: list[dict]) -> dict:
    """Contract value by type (rows) and department (columns).

    Cell color is a one-hue ramp on a log scale, because a few large contracts would
    otherwise make every other cell look empty.
    """
    types = sorted({c["contract_type"] for c in contracts})
    departments = sorted({c["department"] for c in contracts})
    values: dict[tuple[str, str], float] = defaultdict(float)
    counts: Counter = Counter()
    for c in contracts:
        key = (c["contract_type"], c["department"])
        values[key] += float(c["value"])
        counts[key] += 1
    lo = log10(min(v for v in values.values() if v > 0))
    hi = log10(max(values.values()))

    def step(v: float) -> int:
        if v <= 0:
            return 0
        if hi == lo:
            return 4
        return 1 + min(3, int((log10(v) - lo) / (hi - lo) * 4))

    rows = []
    for t in types:
        cells = []
        for d in departments:
            v, n = values.get((t, d), 0.0), counts.get((t, d), 0)
            cells.append(
                {
                    "department": d,
                    "count": n,
                    "value": v,
                    "label": money_compact(v) if v else "",
                    "step": step(v),
                    "title": f"{t.title()}, {d}: {n} contract{'' if n == 1 else 's'}, ${v:,.0f}",
                }
            )
        rows.append(
            {
                "type": t.title(),
                "cells": cells,
                "total": money_compact(sum(x["value"] for x in cells)),
            }
        )
    return {"departments": departments, "rows": rows}


def top_counterparties(contracts: list[dict], n: int = 5) -> list[dict]:
    ranked = sorted(contracts, key=lambda c: -float(c["value"]))[:n]
    biggest = float(ranked[0]["value"])
    return [
        {
            "counterparty": c["counterparty"],
            "department": c["department"],
            "value": float(c["value"]),
            "width": round(float(c["value"]) / biggest * 100, 1),
            "level": c["status"]["level"],
            "label": c["status"]["label"],
        }
        for c in ranked
    ]


def headline_numbers(contracts: list[dict]) -> dict:
    total = sum(float(c["value"]) for c in contracts)
    live = sum(
        float(c["value"]) for c in contracts if c["status"]["level"] != "expired"
    )
    levels = Counter(c["status"]["level"] for c in contracts)
    return {
        "count": len(contracts),
        "departments": len({c["department"] for c in contracts}),
        "total_value": total,
        "total_compact": money_compact(total, strip_zero=False),
        "in_force_pct": round(live / total * 100) if total else 0,
        "coming_due": levels["soon"],
        "expired": levels["expired"],
    }


def build_dashboard(contracts: list[dict], as_of: date) -> dict | None:
    """Everything the dashboard draws. Contracts must already carry a status."""
    if not contracts:
        return None
    series = in_force_series(contracts)
    return {
        "kpis": headline_numbers(contracts),
        "status": status_donut(contracts),
        "types": type_pie(contracts),
        "ending": ending_columns(contracts),
        "top": top_counterparties(contracts),
        "line": time_series(series, "count", as_of, "contracts in force"),
        "area": time_series(series, "value", as_of, "in force"),
        "scatter": scatter(contracts),
        "heatmap": heatmap(contracts),
    }
