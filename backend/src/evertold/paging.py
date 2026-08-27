"""One paging mechanic, shared by every bounded REST list.

Extracted from `journals/service.py`'s entry list once a second and third list needed the same
off-by-one care. The mechanic that matters is `limit + 1`: a page must be able to say whether
more rows follow, and "the page came back full" is a guess, not an answer — a journal holding
exactly one page of memories and a journal holding forty look identical under that guess.

Deliberately *not* a query builder. Each caller composes its own filters, its own ordering, and
(critically) its own visibility predicate; this only owns the arithmetic that every one of them
would otherwise re-derive.
"""

from dataclasses import dataclass

#: How many rows a list returns when the caller does not ask for a size.
DEFAULT_PAGE_SIZE = 100

#: The largest page a caller may ask for. Routers reject anything above this with a 422 rather
#: than silently clamping — the boundary rule `api/search.py::MAX_QUERY_LEN` states for queries.
MAX_PAGE_SIZE = 500


@dataclass(frozen=True)
class Page[T]:
    """One page of rows, and whether more follow."""

    items: list[T]
    has_more: bool
    #: The `offset` that fetches the next page, or None when this page is the last one.
    next_offset: int | None


def clamp_page_args(limit: int, offset: int) -> tuple[int, int]:
    """Sane bounds for a *direct* caller (a test, a job) that skipped router validation."""
    return max(1, min(limit, MAX_PAGE_SIZE)), max(0, offset)


def paginate[T](rows: list[T], *, limit: int, offset: int) -> Page[T]:
    """Turn a `limit + 1` fetch into a page.

    `rows` MUST have been fetched with `.limit(limit + 1).offset(offset)` — the extra row is the
    entire evidence for `has_more`, and passing an exactly-`limit` fetch here reports the last
    page of a long list as final.
    """
    has_more = len(rows) > limit
    items = rows[:limit]
    return Page(
        items=items,
        has_more=has_more,
        next_offset=offset + len(items) if has_more else None,
    )
