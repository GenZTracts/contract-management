import calendar
import logging
import os
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
from math import ceil, cos, floor, log10, pi, sin
from pathlib import Path
from urllib.parse import quote, urlencode

import pyodbc
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import access, auth, contracts, password_reset, site_links, uploads  # noqa: F401
from app.auth import current_user
from app.dashboard import build_dashboard as build_role_dashboard
from app.compliance import build_compliance
from app import contracts as contract_pages
from app.fake_workflow import COMPLIANCE_FIGURES, add_samples  # TEMPORARY
from app.home_summary import build_summary
from app.stats_view import build_stats
from app.templating import render
from db.queries import (
    ACTIONS,
    can,
    decision_blocked,
    get_contract,
    get_contracts,
    get_first_department,
)

APP_DIR = Path(__file__).parent

app = FastAPI(title="Hospital Contract Management")
app.mount("/static", StaticFiles(directory=APP_DIR / "static"), name="static")
app.include_router(auth.router)
app.include_router(access.router)
app.include_router(password_reset.router)
app.include_router(contracts.router)
app.include_router(uploads.router)
log = logging.getLogger(__name__)


def pdf_folder() -> Path | None:
    """Where contract PDFs are kept: PDF_BASE_DIR, or the samples in development."""
    folder = os.environ.get("PDF_BASE_DIR")
    if folder:
        return Path(folder)
    if os.environ.get("APP_ENV") == "development":
        return APP_DIR.parent / "sample_contracts"
    return None


@app.get("/contracts/{contract_id}/pdf")
def contract_pdf(request: Request, contract_id: int):
    """The PDF of one contract, only for someone who may view that contract.

    "Not yours" and "does not exist" give the same answer.
    """
    contract = get_contract(current_user(request), contract_id)
    folder = pdf_folder()
    if not contract or not contract["pdf_path"] or not folder:
        raise HTTPException(status_code=404)
    folder = folder.resolve()
    path = (folder / contract["pdf_path"]).resolve()
    inside = path.is_relative_to(folder) and path.suffix.lower() == ".pdf"
    if not inside or not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=path.name,
        content_disposition_type="inline",
        headers={"Cache-Control": "no-store"},
    )


# --- Contract status, search and sorting ------------------------------------
# All of this works on the list get_contracts() returned for the user, so it can
# only ever narrow what that user is allowed to see.

COMING_DUE_DAYS = 30
COLUMNS = [
    ("vendor", "Vendor"),
    ("contract_type", "Contract type"),
    ("end_date", "End date"),
    ("state", "Status"),
    ("action", "Action"),
    ("value", "Value"),
    ("department", "Department"),
]
SEARCHED = ("title", "vendor", "contract_type", "department", "services")


def today() -> date:
    return date.today()


def _days(n: int) -> str:
    return f"{n} day{'s' if n != 1 else ''}"


def contract_status(start_date: date, end_date: date, as_of: date) -> dict:
    """Expired, Coming due (ends within 30 days) or Active, with the day counts."""
    days_left = (end_date - as_of).days
    if days_left < 0:
        return {
            "level": "expired",
            "label": "Expired",
            "headline": f"Expired {_days(-days_left)} ago",
            "detail": f"Was active {_days((end_date - start_date).days + 1)}",
            "days_left": days_left,
        }
    soon = days_left <= COMING_DUE_DAYS
    if start_date > as_of:
        detail = f"Starts in {_days((start_date - as_of).days)}"
    else:
        detail = f"Active for {_days((as_of - start_date).days + 1)} so far"
    return {
        "level": "soon" if soon else "ok",
        "label": "Coming due" if soon else "Active",
        "headline": "Expires today" if days_left == 0 else f"{_days(days_left)} left",
        "detail": detail,
        "days_left": days_left,
    }


def with_status(contracts: list[dict], as_of: date) -> list[dict]:
    """Adds "state"; it is None for a contract without dates."""
    return [
        {
            **c,
            "state": contract_status(c["start_date"], c["end_date"], as_of)
            if c["start_date"] and c["end_date"]
            else None,
        }
        for c in contracts
    ]


def search_contracts(contracts: list[dict], filters: dict) -> list[dict]:
    text = filters["q"].casefold()
    return [
        c
        for c in contracts
        if (not text or any(text in str(c[k] or "").casefold() for k in SEARCHED))
        and (not filters["department"] or c["department"] in filters["department"])
        and filters["contract_type"] in ("", c["contract_type"])
        and (
            not filters["status"]
            or (c["state"] and c["state"]["level"] == filters["status"])
        )
    ]


def sort_contracts(contracts: list[dict], key: str, direction: str) -> list[dict]:
    """Sort by a column. Contracts with no value for it always come last."""
    field = "end_date" if key in ("state", "action") else key

    def value(c):
        v = c[field]
        return v.casefold() if isinstance(v, str) else v

    have = [c for c in contracts if c[field] is not None]
    missing = [c for c in contracts if c[field] is None]
    return sorted(have, key=value, reverse=direction == "desc") + missing


def value_by_department(contracts: list[dict]) -> list[dict]:
    """Per department: total value, count, and the value split by status."""
    depts: dict[str, list] = defaultdict(list)
    for c in contracts:
        depts[c["department"]].append(c)
    totals = {n: sum(float(c["value"]) for c in rows) for n, rows in depts.items()}
    biggest = max(totals.values(), default=0) or 1
    result = []
    for name in sorted(depts, key=lambda n: -totals[n]):
        segments = []
        for level, label in STATUS_ORDER:
            rows = [c for c in depts[name] if c["state"]["level"] == level]
            if rows:
                value = sum(float(c["value"]) for c in rows)
                segments.append(
                    {
                        "level": level,
                        "label": label,
                        "count": len(rows),
                        "value": value,
                        "width": round(value / biggest * 100, 1),
                    }
                )
        result.append(
            {
                "department": name,
                "total": totals[name],
                "count": len(depts[name]),
                "segments": segments,
            }
        )
    return result


# --- Dashboard chart geometry ------------------------------------------------
# Numbers only; home.html draws them as plain SVG (no JavaScript).

STATUS_ORDER = [("ok", "Active"), ("soon", "Coming due"), ("expired", "Expired")]
STATUS_SHAPES = {"ok": "circle", "soon": "diamond", "expired": "square"}

# Each contract type keeps one fixed color slot (color follows the entity, never its
# rank). The slot colors live in app.css as .slot-1 ... .slot-7.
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
    counts = Counter(c["state"]["level"] for c in contracts)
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

    days = [c["state"]["days_left"] for c in contracts]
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
        status = c["state"]
        points.append(
            {
                "x": round(x_at(d), 2),
                "y": round(y_at(v), 2),
                "level": status["level"],
                "shape": STATUS_SHAPES[status["level"]],
                "title": (
                    f"{c['vendor']} ({c['department']}): {status['label']}, "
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
            "vendor": c["vendor"],
            "department": c["department"],
            "value": float(c["value"]),
            "width": round(float(c["value"]) / biggest * 100, 1),
            "level": c["state"]["level"],
            "label": c["state"]["label"],
        }
        for c in ranked
    ]


def headline_numbers(contracts: list[dict]) -> dict:
    total = sum(float(c["value"]) for c in contracts)
    live = sum(float(c["value"]) for c in contracts if c["state"]["level"] != "expired")
    levels = Counter(c["state"]["level"] for c in contracts)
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


# --- Pages: Home, Contracts and Dashboard tabs ------------------------------

PAGE_SIZE = 10  # contracts per page on the Contracts list unless the person picks another
PAGE_SIZES = ["10", "25", "50", "all"]

TABS = [("home", "Home", "/"), ("contracts", "Contracts", "/contracts")]
TABS.append(("dashboard", "Dashboard", "/dashboard"))
TABS.append(("stats", "Statistics", "/stats"))


def show_tab(request: Request, tab: str):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)

    def link(path: str, **params) -> str:
        # doseq: a list such as department=[A, B] becomes ?department=A&department=B
        query = urlencode(params, doseq=True, quote_via=quote)
        return f"{path}?{query}" if query else path

    allowed_actions = [a for a in ACTIONS if can(user, a)]
    context = {
        "tab": tab,
        "tabs": [
            (key, label, link(path)) for key, label, path in TABS if allowed_actions
        ],
        "link": link,
        "db_ok": True,
        "user": user,
        "allowed": allowed_actions,
        "contracts": [],
    }
    status_code = 200
    try:
        get_first_department()  # so an unreachable database is reported
        if context["allowed"]:
            context["contracts"] = with_status(get_contracts(user), today())
    except (pyodbc.Error, RuntimeError):
        log.exception("Could not load the page")
        context.update(db_ok=False, allowed=[])
        status_code = 503
    contracts = context["contracts"]
    context["total"] = len(contracts)
    # Charts and status counts need dates and a value.
    complete = [c for c in contracts if c["state"] and c["value"] is not None]
    context["counts"] = Counter(c["state"]["level"] for c in complete)

    if tab == "home":
        # Aditi's department filter: repeat ?department=Name. Names that do not exist are
        # ignored, and every box ticked means no filter.
        names = sorted({c["department"] for c in contracts})
        # "Select all" only ticks the boxes: the page keeps showing the filter that was last
        # applied (sent back as ?applied=) and leaves the menu open.
        select_all = request.query_params.get("select_all") == "1"
        asked = request.query_params.getlist("applied" if select_all else "department")
        chosen = [n for n in names if n in asked]
        if len(chosen) == len(names):
            chosen = []
        shown = [c for c in contracts if not chosen or c["department"] in chosen]
        context["summary"] = build_summary(shown, today())
        context["summary"]["pending"] = add_samples(  # TEMPORARY
            context["summary"]["pending"], chosen, today()
        )
        context["compliance"] = build_compliance(shown, COMPLIANCE_FIGURES)  # TEMPORARY figures
        context["home_departments"] = names
        context["selected_departments"] = chosen
        context["select_all"] = select_all
        context["expand_all"] = request.query_params.get("expand") == "all"

    if tab == "contracts":
        asked = request.query_params
        context["message"] = contract_pages.DECISION_NOTES.get(asked.get("done", ""), "")
        context["problem"] = contract_pages.DECISION_ERRORS.get(asked.get("problem", ""), "")
        for c in context["contracts"]:
            # The approve / reject buttons show only when the rules allow this person.
            c["can_decide"] = (
                decision_blocked(user, c["status"], c["uploaded_by"], c["department"])
                is None
            )
        filters = {
            "q": asked.get("q", "").strip()[:100],
            # One or more departments: ?department=A&department=B
            "department": [
                d.strip()[:100] for d in asked.getlist("department") if d.strip()
            ][:20],
            "contract_type": asked.get("contract_type", "").strip()[:100],
            "status": asked.get("status", "").strip()[:100],
        }
        sort = asked.get("sort")
        sort = sort if sort in dict(COLUMNS) else "end_date"
        direction = "desc" if asked.get("dir") == "desc" else "asc"
        matched = sort_contracts(search_contracts(contracts, filters), sort, direction)
        per_page = asked.get("per_page", "")
        per_page = per_page if per_page in PAGE_SIZES else str(PAGE_SIZE)
        size = max(len(matched), 1) if per_page == "all" else int(per_page)
        pages = max(1, -(-len(matched) // size))
        try:
            page = int(asked.get("page", "1"))
        except ValueError:
            page = 1
        page = min(max(page, 1), pages)
        context.update(
            page=page,
            pages=pages,
            per_page=per_page,
            page_sizes=PAGE_SIZES,
            matched_count=len(matched),
            first_shown=(page - 1) * size + 1 if matched else 0,
            last_shown=min(page * size, len(matched)),
            columns=COLUMNS,
            filters=filters,
            active_filters={k: v for k, v in filters.items() if v},
            sort=sort,
            dir=direction,
            departments=sorted({c["department"] for c in contracts}),
            types=sorted({c["contract_type"] for c in contracts if c["contract_type"]}),
            status_choices=STATUS_ORDER,
            contracts=matched[(page - 1) * size : page * size],
        )
    if tab == "stats":
        # rakesh's statistics count approved contracts only (a Draft has not been agreed yet).
        rows = [
            {**c, "value": Decimal(str(c["value"]))}
            for c in complete
            if c["status"] != "Draft" and c["start_date"] and c["end_date"]
        ]
        context["stats"] = build_stats(
            rows, today(), request.query_params.get("metric")
        )
        context["today"] = today()

    if tab == "dashboard":
        usable = [c for c in complete if c["value"] > 0 and c["vendor"]]
        context["dash"] = build_dashboard(usable, today())
        context["chart"] = value_by_department(usable)
        # Myra's role-based view: it gets only the contracts this person may see.
        shown = [
            {
                **c,
                "value": Decimal(str(c["value"])),
                "loaded_by": c["loaded_by"] or "Unknown",
                "contract_type": c["contract_type"] or "Not set",
            }
            for c in complete
            if c["value"] is not None
        ]
        context["role_dashboard"] = build_role_dashboard(
            user,
            shown,
            department=request.query_params.get("department", "").strip()[:100],
            vp_departments=user.get("department_names") or [],
            today=today(),
        )

    response = render(
        request, "home.html", context, user=context["user"], status_code=status_code
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def home(request: Request):
    return show_tab(request, "home")


@app.get("/contracts")
def contracts_tab(request: Request):
    return show_tab(request, "contracts")


@app.get("/stats")
def stats_tab(request: Request):
    return show_tab(request, "stats")


@app.get("/dashboard")
def dashboard_tab(request: Request):
    return show_tab(request, "dashboard")
