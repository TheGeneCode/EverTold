"""Schemas for search results."""

from datetime import date, datetime
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel

from evertold.models import EntryStatus, OccurredPrecision

if TYPE_CHECKING:
    # Type-only: schemas describe the wire, and importing a domain service at runtime would
    # invert that layering (every router imports schemas, not the other way round).
    from evertold.search.service import SearchHit, SearchResults


class SearchSnippetOut(BaseModel):
    """A piece of text and where the search terms fall inside it.

    Offsets rather than markup, deliberately. The client renders a body a family member
    typed; handing it `<b>` would mean rendering that body through Svelte's `{@html}` — an
    injection hole in the least-validated field in the product. `marks` are half-open
    `[start, end)` character offsets into `text`, sorted and non-overlapping, so the client
    can slice and wrap in `<mark>` with no parsing at all.
    """

    text: str
    marks: list[tuple[int, int]]


class SearchHitOut(BaseModel):
    """One entry that matched, as a result card needs it.

    Carries the raw `occurred_*` quartet rather than a rendered date string: the fuzzy
    memory date is authored copy ("around 1972", "in her childhood") and all copy lives in
    `frontend/src/lib/strings.ts`. `memoryDateSummary` on the client renders it from these
    four fields, exactly as it does for feed cards and both reading views.

    Deliberately *not* `EntryOut` plus extras: `body` is absent, and `snippet` carries the
    window instead. A result list is not a reading view, and shipping every full body of a
    50-hit result set to render 50 two-line cards would be the wrong trade twice over.
    """

    entry_id: str
    journal_id: str
    title: str | None
    #: Offsets into `title`. Empty when the title did not match — or has no title at all.
    title_marks: list[tuple[int, int]]
    snippet: SearchSnippetOut
    #: Life-fact names that put this entry in the results ("found because you searched for
    #: a person"). Empty for an ordinary text match.
    matched_names: list[str]
    status: EntryStatus
    occurred_precision: OccurredPrecision
    occurred_start: date | None
    occurred_end: date | None
    era_label: str | None
    created_at: datetime

    @classmethod
    def from_hit(cls, hit: "SearchHit") -> "SearchHitOut":
        """Serialise explicitly. `hit.entry` is a live ORM `Entry`, and `model_validate` on
        it would put whatever columns get added later onto the wire by default."""
        entry = hit.entry
        return cls(
            entry_id=entry.id,
            journal_id=entry.journal_id,
            title=entry.title,
            title_marks=list(hit.title_marks),
            snippet=SearchSnippetOut(text=hit.snippet.text, marks=list(hit.snippet.marks)),
            matched_names=list(hit.matched_names),
            status=entry.status,
            occurred_precision=entry.occurred_precision,
            occurred_start=entry.occurred_start,
            occurred_end=entry.occurred_end,
            era_label=entry.era_label,
            created_at=entry.created_at,
        )


class SearchGroupOut(BaseModel):
    """Every hit from one journal, under that journal's identity.

    The journaler's display name rides along so a Viewer holding two grants reads "Mary's
    journal" and "Ruth's journal" rather than two ids — and so the client needs no second
    request while the results are already on screen.
    """

    journal_id: str
    journal_title: str
    journaler_display_name: str
    hits: list[SearchHitOut]


class SearchOut(BaseModel):
    """A whole result set, and where it came from.

    `source` is `"server"` here and `"device"` when the client falls back to its Dexie
    mirror. Both shapes are the same type on purpose: the UI renders one component and shows
    one status chip, rather than having a real path and a degraded path. It matters because
    the two are not equivalent — revoking a grant changes no entry's `rev`, so an incremental
    pull revisits nothing and a device keeps stale mirror rows until the next cursor-0
    re-mirror. Server results are current; device results may not be, and the chip says so.
    """

    #: What was actually searched: the query trimmed, with tag-shaped runs stripped. The screen
    #: names this rather than the raw typing, so it never reports back words the search ignored.
    query: str
    source: Literal["server", "device"]
    groups: list[SearchGroupOut]
    #: True when the cap was hit. The UI says "showing the first 50", never silently lies.
    truncated: bool

    @classmethod
    def from_results(cls, results: "SearchResults") -> "SearchOut":
        return cls(
            query=results.query,
            source="server",
            groups=[
                SearchGroupOut(
                    journal_id=group.journal_id,
                    journal_title=group.journal_title,
                    journaler_display_name=group.journaler_display_name,
                    hits=[SearchHitOut.from_hit(hit) for hit in group.hits],
                )
                for group in results.groups
            ],
            truncated=results.truncated,
        )
