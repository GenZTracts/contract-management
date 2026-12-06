"""All SQL for the application lives in the db folder.

Department visibility rules will be written once, here, and nowhere else.
Every query is parameterized; never build SQL from user input.
"""

import calendar
import csv
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from db.connection import get_connection


def get_first_department() -> dict | None:
    """Read one row to prove the database connection works."""
    sql = "SELECT TOP (1) department_id, name FROM departments ORDER BY department_id"
    with get_connection() as conn:
        row = conn.cursor().execute(sql).fetchone()
    if row is None:
        return None
    return {"department_id": row.department_id, "name": row.name}


# --- Contracts table page ----------------------------------------------------
# Temporary stand-in: reads the synthetic answer key CSV. Replace the body with
# a parameterized SQL Server query (ORDER BY end_date ASC, counterparty ASC) and
# apply the department visibility rules here when the page moves to the database.

ANSWER_KEY_CSV = (
    Path(__file__).resolve().parent.parent / "sample_contracts" / "answer_key.csv"
)


# --- Department visibility (the one place this rule is written) ---------------
# Legal, Finance and Admin see every department. Everyone else sees only their
# own department, and sees nothing if they have none.

ALL_DEPARTMENT_ROLES = frozenset({"Legal", "Finance", "Admin"})


def visible_departments(user: dict) -> list[str] | None:
    """Department names this user may see. None means every department."""
    if user["role"] in ALL_DEPARTMENT_ROLES:
        return None
    name = user.get("department_name")
    return [name] if name else []


def _read_contracts(
    csv_path: Path | None = None, departments: list[str] | None = None
) -> list[dict]:
    """Read the five table fields from the CSV, unsorted. Missing file -> [].

    `departments` limits the rows to those departments; None means no limit.
    """
    path = csv_path or ANSWER_KEY_CSV
    try:
        with open(path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    except FileNotFoundError:
        return []
    allowed = None if departments is None else set(departments)
    return [
        {
            "id": r["filename"].rsplit(".", 1)[0],
            "filename": r["filename"],
            "services": r["services"],
            "has_approval_page": r["has_approval_page"].strip().lower() == "yes",
            "department": r["department"],
            "contract_type": r["contract_type"],
            "vendor": r["counterparty"],
            "start_date": date.fromisoformat(r["start_date"]),
            "end_date": date.fromisoformat(r["end_date"]),
            "value": Decimal(r["value"]),
            "auto_renew": r["auto_renew"].strip().lower() == "yes",
            "notice_period_days": (
                int(r["notice_period_days"])
                if r["notice_period_days"].strip()
                else None
            ),
        }
        for r in rows
        if allowed is None or r["department"] in allowed
    ]


EXPIRING_WINDOW_DAYS = 30


def contract_status(end_date: date, today: date) -> str:
    """Status label for an end date. The one place these cutoffs are defined.

    Expired:  before today
    Expiring: today through today + 30 days
    Active:   more than 30 days after today
    """
    if end_date < today:
        return "Expired"
    if end_date <= today + timedelta(days=EXPIRING_WINDOW_DAYS):
        return "Expiring"
    return "Active"


STATUS_RANK = {"Expired": 0, "Expiring": 1, "Active": 2}
STATUS_FILTERS = ("active", "expiring", "expired")


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _add_months(d: date, months: int) -> date:
    """`d` plus whole months. The day is trimmed to fit short months (Jan 31 -> Feb 28)."""
    index = d.year * 12 + (d.month - 1) + months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def calendar_gap(start: date, end: date) -> tuple[int, int, int]:
    """Whole years, months and days from `start` to `end` (start <= end).

    Counts the most whole months that fit, then the days left over.
    """
    months = (end.year - start.year) * 12 + end.month - start.month
    if _add_months(start, months) > end:
        months -= 1
    days = (end - _add_months(start, months)).days
    years, months = divmod(months, 12)
    return years, months, days


def seconds_until_end(end_date: date, now: datetime) -> int:
    """Whole seconds from `now` until the end of the contract's last day.

    A contract runs through its whole end date, so the clock hits zero at the
    midnight that follows it. Never negative.
    """
    midnight_after = datetime.combine(end_date + timedelta(days=1), time.min)
    return max(int((midnight_after - now).total_seconds()), 0)


def countdown(end_date: date, today: date, now: datetime | None = None) -> dict:
    """The timer for one contract. Counted in days, as of `today`.

    text:      short form for the table ("57 days left", "Ended 5 days ago")
    breakdown: years, months and days, for the contract page
    seconds:   seconds left, for the live clock (None once the contract has ended)
    """
    if now is None:
        now = datetime.combine(today, datetime.now().time())
    days = (end_date - today).days
    seconds = seconds_until_end(end_date, now) if days >= 0 else None
    if days == 0:
        return {
            "days": 0,
            "kind": "today",
            "text": "Ends today",
            "breakdown": "Ends today",
            "seconds": seconds,
        }
    past = days < 0
    near, far = (end_date, today) if past else (today, end_date)
    y, m, d = calendar_gap(near, far)
    parts = [_plural(n, w) for n, w in ((y, "year"), (m, "month"), (d, "day")) if n]
    span = _plural(abs(days), "day")
    return {
        "days": days,
        "kind": "past" if past else "future",
        "text": f"Ended {span} ago" if past else f"{span} left",
        "breakdown": ", ".join(parts) + (" ago" if past else " left"),
        "seconds": seconds,
    }


def contract_status_counts(
    csv_path: Path | None = None,
    today: date | None = None,
    departments: list[str] | None = None,
) -> dict:
    """Count contracts by status. The three groups never overlap.

    expired:  end date before today
    expiring: end date from today through today + 30 days
    active:   end date more than 30 days after today
    """
    today = today or date.today()
    counts = {"active": 0, "expiring": 0, "expired": 0}
    for c in _read_contracts(csv_path, departments):
        counts[contract_status(c["end_date"], today).lower()] += 1
    return counts


def spend_by_department(
    csv_path: Path | None = None, departments: list[str] | None = None
) -> list[dict]:
    """Total contract value per department, largest first."""
    totals: dict[str, Decimal] = {}
    for c in _read_contracts(csv_path, departments):
        totals[c["department"]] = totals.get(c["department"], Decimal(0)) + c["value"]
    rows = [{"department": d, "total": t} for d, t in totals.items()]
    rows.sort(key=lambda r: (-r["total"], r["department"].lower()))
    return rows


# --- Dashboard charts ---------------------------------------------------------
# Each takes `departments` (see visible_departments) so every chart obeys the
# same visibility rule as the table. When these move to SQL Server they become
# GROUP BY / date queries here.


def _sum_by(contracts: list[dict], key: str) -> list[dict]:
    totals: dict[str, Decimal] = {}
    for c in contracts:
        totals[c[key]] = totals.get(c[key], Decimal(0)) + c["value"]
    rows = [{"label": k, "total": t} for k, t in totals.items()]
    rows.sort(key=lambda r: (-r["total"], r["label"].lower()))
    return rows


def spend_by_contract_type(
    csv_path: Path | None = None, departments: list[str] | None = None
) -> list[dict]:
    """Total value per contract type, largest first."""
    return _sum_by(_read_contracts(csv_path, departments), "contract_type")


def top_vendors_by_spend(
    csv_path: Path | None = None,
    departments: list[str] | None = None,
    limit: int = 5,
) -> list[dict]:
    """The `limit` vendors with the highest total contract value."""
    return _sum_by(_read_contracts(csv_path, departments), "vendor")[:limit]


def expirations_by_month(
    csv_path: Path | None = None,
    departments: list[str] | None = None,
    today: date | None = None,
    months: int = 12,
) -> list[dict]:
    """Contracts ending in each of the next `months` calendar months.

    Starts with the current month. Every month appears, even with 0 contracts.
    """
    today = today or date.today()
    slots = []
    y, m = today.year, today.month
    for _ in range(months):
        slots.append({"year": y, "month": m, "count": 0, "value": Decimal(0)})
        m += 1
        if m == 13:
            y, m = y + 1, 1
    index = {(s["year"], s["month"]): s for s in slots}
    for c in _read_contracts(csv_path, departments):
        slot = index.get((c["end_date"].year, c["end_date"].month))
        if slot and c["end_date"] >= today:
            slot["count"] += 1
            slot["value"] += c["value"]
    for s in slots:
        s["label"] = date(s["year"], s["month"], 1).strftime("%b %Y")
    return slots


# Upper edge (exclusive) of each size range, in dollars.
VALUE_BIN_EDGES = (50_000, 100_000, 250_000, 500_000, 1_000_000)


def _bin_label(i: int) -> str:
    def k(n):
        return f"${n // 1_000_000}M" if n >= 1_000_000 else f"${n // 1_000}K"

    if i == 0:
        return f"Under {k(VALUE_BIN_EDGES[0])}"
    if i == len(VALUE_BIN_EDGES):
        return f"{k(VALUE_BIN_EDGES[-1])}+"
    return f"{k(VALUE_BIN_EDGES[i - 1])} to {k(VALUE_BIN_EDGES[i])}"


def value_histogram(
    csv_path: Path | None = None, departments: list[str] | None = None
) -> list[dict]:
    """How many contracts fall in each size range. Every range appears."""
    counts = [0] * (len(VALUE_BIN_EDGES) + 1)
    for c in _read_contracts(csv_path, departments):
        i = sum(1 for edge in VALUE_BIN_EDGES if c["value"] >= edge)
        counts[i] += 1
    return [{"label": _bin_label(i), "count": n} for i, n in enumerate(counts)]


def scatter_points(
    csv_path: Path | None = None,
    departments: list[str] | None = None,
    today: date | None = None,
) -> list[dict]:
    """One point per contract: days until it ends (negative = already ended) vs value."""
    today = today or date.today()
    return [
        {
            "vendor": c["vendor"],
            "department": c["department"],
            "value": c["value"],
            "days": (c["end_date"] - today).days,
            "status": contract_status(c["end_date"], today),
        }
        for c in _read_contracts(csv_path, departments)
    ]


def notice_alerts(
    csv_path: Path | None = None,
    departments: list[str] | None = None,
    today: date | None = None,
    within_days: int = 90,
) -> list[dict]:
    """Auto-renewing contracts whose cancel-by date is near or already missed.

    cancel_by = end date minus the notice period. Only contracts that have not
    ended yet are listed. days_left is negative when the deadline has passed
    (the contract will renew unless it was cancelled in time). Soonest first.
    """
    today = today or date.today()
    horizon = today + timedelta(days=within_days)
    alerts = []
    for c in _read_contracts(csv_path, departments):
        if not c["auto_renew"] or c["notice_period_days"] is None:
            continue
        if c["end_date"] < today:
            continue
        cancel_by = c["end_date"] - timedelta(days=c["notice_period_days"])
        if cancel_by <= horizon:
            alerts.append(
                {
                    "vendor": c["vendor"],
                    "department": c["department"],
                    "value": c["value"],
                    "end_date": c["end_date"],
                    "cancel_by": cancel_by,
                    "days_left": (cancel_by - today).days,
                }
            )
    alerts.sort(key=lambda a: (a["cancel_by"], a["vendor"].lower()))
    return alerts


def get_contract(
    contract_id: str,
    csv_path: Path | None = None,
    departments: list[str] | None = None,
    today: date | None = None,
) -> dict | None:
    """Everything about one contract, or None if it does not exist.

    A contract outside the caller's `departments` is treated exactly like a
    missing one, so its existence is not revealed.
    """
    today = today or date.today()
    visible = _read_contracts(csv_path, departments)
    c = next((x for x in visible if x["id"] == contract_id), None)
    if c is None:
        return None
    term_days = max((c["end_date"] - c["start_date"]).days, 1)
    elapsed = (today - c["start_date"]).days
    dept_total = sum(x["value"] for x in visible if x["department"] == c["department"])
    grand_total = sum(x["value"] for x in visible)
    cancel_by = notice_left = None
    if c["auto_renew"] and c["notice_period_days"] is not None:
        cancel_by = c["end_date"] - timedelta(days=c["notice_period_days"])
        notice_left = (cancel_by - today).days
    return {
        **c,
        "status": contract_status(c["end_date"], today),
        "term_days": term_days,
        "term_months": round(term_days / 30.4375),
        "days_remaining": (c["end_date"] - today).days,
        "countdown": countdown(c["end_date"], today),
        "days_until_start": (c["start_date"] - today).days,
        "progress_pct": min(max(elapsed / term_days * 100, 0.0), 100.0),
        "annual_value": c["value"] / Decimal(term_days) * Decimal("365.25"),
        "dept_share_pct": float(c["value"] / dept_total * 100) if dept_total else 0.0,
        "total_share_pct": float(c["value"] / grand_total * 100)
        if grand_total
        else 0.0,
        "cancel_by": cancel_by,
        "notice_days_left": notice_left,
    }


SORT_COLUMNS = (
    "department",
    "contract_type",
    "vendor",
    "end_date",
    "time_left",
    "status",
    "value",
)
DEFAULT_SORT = "end_date"
DEFAULT_ORDER = "asc"


def list_contracts_for_table(
    csv_path: Path | None = None,
    sort: str = DEFAULT_SORT,
    order: str = DEFAULT_ORDER,
    departments: list[str] | None = None,
    today: date | None = None,
    status: str | None = None,
) -> list[dict]:
    """Return department, contract type, vendor, end date, status and value.

    `sort` must be one of SORT_COLUMNS and `order` "asc" or "desc"; anything else
    falls back to the defaults (end date, soonest first). Ties are ordered by
    vendor name, then end date. `status` ("active", "expiring" or "expired",
    any case) keeps only that category; anything else keeps all contracts.
    Returns an empty list if the file is missing.
    """
    if sort not in SORT_COLUMNS:
        sort = DEFAULT_SORT
    if order not in ("asc", "desc"):
        order = DEFAULT_ORDER
    contracts = _read_contracts(csv_path, departments)
    today = today or date.today()
    for c in contracts:
        c["status"] = contract_status(c["end_date"], today)
        c["countdown"] = countdown(c["end_date"], today)
    wanted = (status or "").strip().lower()
    if wanted in STATUS_FILTERS:
        contracts = [c for c in contracts if c["status"].lower() == wanted]

    def key(c):
        if sort == "status":  # Expired, then Expiring, then Active
            return STATUS_RANK[c["status"]]
        if sort == "time_left":  # least time left first, which is end date order
            return c["end_date"]
        v = c[sort]
        return v.lower() if isinstance(v, str) else v

    # Two passes keep the tie-break (vendor, end date) ascending in both directions.
    contracts.sort(key=lambda c: (c["vendor"].lower(), c["end_date"]))
    contracts.sort(key=key, reverse=(order == "desc"))
    return contracts
