"""Splitting a long list into pages. Pure Python, no database or HTML here.

When the table moves to SQL Server, the same page and size become OFFSET/FETCH in
db/queries.py, and `paginate` only needs the total count.
"""

PER_PAGE_OPTIONS = (5, 10, 25, 50, 100)
DEFAULT_PER_PAGE = 10


def clean_per_page(value) -> int:
    """Only the allowed sizes are accepted; anything else gives the default."""
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return DEFAULT_PER_PAGE
    return n if n in PER_PAGE_OPTIONS else DEFAULT_PER_PAGE


def clean_page(value) -> int:
    """A page number of 1 or more. Junk, zero and negatives give page 1."""
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return 1
    return max(n, 1)


def page_window(page: int, pages: int) -> list[int | None]:
    """Page numbers to show: first, last and the current page with its neighbours.

    None marks a gap (shown as "..."). Example: [1, None, 4, 5, 6, None, 20].
    """
    wanted = {1, pages, page - 1, page, page + 1}
    shown = sorted(n for n in wanted if 1 <= n <= pages)
    out: list[int | None] = []
    for n in shown:
        if out and out[-1] is not None and n - out[-1] > 1:
            out.append(None)
        out.append(n)
    return out


def paginate(items: list, page, per_page) -> dict:
    """Cut `items` into one page. A page past the end shows the last page."""
    per_page = clean_per_page(per_page)
    total = len(items)
    pages = max((total + per_page - 1) // per_page, 1)
    page = min(clean_page(page), pages)
    start = (page - 1) * per_page
    chunk = items[start : start + per_page]
    return {
        "items": chunk,
        "page": page,
        "pages": pages,
        "per_page": per_page,
        "total": total,
        "first": start + 1 if total else 0,
        "last": start + len(chunk),
        "has_prev": page > 1,
        "has_next": page < pages,
        "window": page_window(page, pages),
    }
