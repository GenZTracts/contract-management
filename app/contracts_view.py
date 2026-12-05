"""Sorting, filtering and link building for the contracts page.

Pure Python: no database and no web code. The sort column and direction come
from the URL, so they are only ever looked up in the allowlists below and never
reach SQL.
"""

from datetime import date
from urllib.parse import urlencode

EXPIRED = "Expired"
DUE = "Due for renewal"
ONGOING = "Ongoing"
STATUS_RANK = {EXPIRED: 0, DUE: 1, ONGOING: 2}
STATUS_ROW_CLASS = {
    EXPIRED: "table-danger",
    DUE: "table-warning",
    ONGOING: "table-success",
}
STATUS_BADGE_CLASS = {
    EXPIRED: "text-bg-danger",
    DUE: "text-bg-warning",
    ONGOING: "text-bg-success",
}

# URL value -> status. Order is the order of the tiles on the page.
FILTERS = {"expired": EXPIRED, "due": DUE, "ongoing": ONGOING}
TILE_NOTES = {
    EXPIRED: "End date has passed",
    DUE: "Ends within 30 days",
    ONGOING: "More than 30 days left",
}
TILE_BORDER = {
    EXPIRED: "border-danger",
    DUE: "border-warning",
    ONGOING: "border-success",
}

# (url key, column heading, sort key function)
COLUMNS = [
    ("vendor", "Vendor / Counterparty", lambda c: c["counterparty"].casefold()),
    ("type", "Contract Type", lambda c: c["contract_type"].casefold()),
    ("department", "Department", lambda c: c["department"].casefold()),
    ("end_date", "End date", lambda c: c["end_date"]),
    ("value", "Value", lambda c: c["value"]),
    ("status", "Status", lambda c: STATUS_RANK[c["status"]]),
]
SORT_KEYS = {key: fn for key, _, fn in COLUMNS}
DIRECTIONS = ("desc", "asc")


def default_order(contracts: list[dict]) -> list[dict]:
    """Closest to expiring first: expired (most recent first), due, then ongoing."""

    def key(c):
        ordinal = c["end_date"].toordinal()
        return (
            STATUS_RANK[c["status"]],
            -ordinal if c["status"] == EXPIRED else ordinal,
        )

    return sorted(contracts, key=key)


def clean_options(sort, direction, status_filter):
    """Keep only values we recognise. Anything else means 'not set'."""
    if sort not in SORT_KEYS or direction not in DIRECTIONS:
        sort = direction = None
    if status_filter not in FILTERS:
        status_filter = None
    return sort, direction, status_filter


def sort_contracts(contracts, sort, direction):
    ordered = default_order(contracts)
    if sort is None:
        return ordered
    # sorted() is stable, also with reverse=True, so ties keep the default order.
    return sorted(ordered, key=SORT_KEYS[sort], reverse=(direction == "desc"))


def _url(sort, direction, status_filter):
    params = {}
    if sort:
        params.update(sort=sort, dir=direction)
    if status_filter:
        params["filter"] = status_filter
    return "/contracts" + ("?" + urlencode(params) if params else "")


def _pill_text(contract, today: date) -> str:
    days = (contract["end_date"] - today).days
    if contract["status"] == EXPIRED:
        n = -days
        return f"Expired {n} day{'' if n == 1 else 's'} ago"
    if contract["status"] == DUE:
        return (
            "Due today" if days == 0 else f"Due in {days} day{'' if days == 1 else 's'}"
        )
    return "Ongoing"


def build_view(
    contracts, today: date, sort=None, direction=None, status_filter=None
) -> dict:
    sort, direction, status_filter = clean_options(sort, direction, status_filter)

    counts = {s: 0 for s in STATUS_RANK}
    for c in contracts:
        counts[c["status"]] += 1

    shown = contracts
    if status_filter:
        shown = [c for c in contracts if c["status"] == FILTERS[status_filter]]
    shown = sort_contracts(shown, sort, direction)

    tiles = []
    for url_value, status in FILTERS.items():
        active = status_filter == url_value
        tiles.append(
            {
                "label": status,
                "note": TILE_NOTES[status],
                "count": counts[status],
                "active": active,
                "border": TILE_BORDER[status],
                # Clicking the active tile clears the filter; sort is kept.
                "url": _url(sort, direction, None if active else url_value),
            }
        )

    headers = []
    for key, label, _ in COLUMNS:
        if sort != key:
            url, arrow = _url(key, "desc", status_filter), "⇅"
        elif direction == "desc":
            url, arrow = _url(key, "asc", status_filter), "▼"
        else:
            url, arrow = _url(None, None, status_filter), "▲"
        headers.append(
            {
                "key": key,
                "label": label,
                "url": url,
                "arrow": arrow,
                "sorted": sort == key,
                "align_end": key == "value",
            }
        )

    rows = [
        {
            **c,
            "row_class": STATUS_ROW_CLASS[c["status"]],
            "badge_class": STATUS_BADGE_CLASS[c["status"]],
            "pill": _pill_text(c, today),
        }
        for c in shown
    ]
    return {
        "rows": rows,
        "tiles": tiles,
        "headers": headers,
        "total": len(contracts),
        "shown": len(rows),
        "filtered": status_filter is not None,
        "clear_filter_url": _url(sort, direction, None),
    }
