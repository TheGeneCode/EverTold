"""Schemas for entries: creating one, patching one, and reading one back."""

from datetime import date, datetime
from typing import TYPE_CHECKING, Self

from pydantic import BaseModel, ConfigDict, model_validator

from evertold.api.schemas.attachments import AttachmentOut
from evertold.models import EntryStatus, OccurredPrecision, Visibility

if TYPE_CHECKING:
    # Type-only, matching `schemas/search.py`: schemas describe the wire, and importing a
    # domain service at runtime would invert that layering (every router imports schemas,
    # not the other way round).
    from evertold.journals.service import EntryPage, ShareTargets
    from evertold.models import Entry


class EntryCreate(BaseModel):
    title: str | None = None
    body: str = ""
    # `None` means "the writer did not choose", not "no visibility". `create_entry` then derives
    # the audience from the question being answered; see journals/answer_audience.py. Kept
    # optional rather than defaulted so an old client that never sends the key behaves the same
    # as a new one that omits it.
    visibility: Visibility | None = None
    occurred_precision: OccurredPrecision = OccurredPrecision.unknown
    occurred_start: date | None = None
    occurred_end: date | None = None
    era_label: str | None = None
    # Set when this entry answers a drawn question; the server flips that prompt to
    # `answered` in the same transaction as the entry create (D7).
    answered_prompt_id: str | None = None


class EntryPatch(BaseModel):
    """A partial edit. The router sends `model_dump(exclude_unset=True)`.

    Fields are optional so "not sent" and "explicitly cleared" stay different things — a
    client editing only the body must never blank the title.
    """

    title: str | None = None
    body: str | None = None
    occurred_precision: OccurredPrecision | None = None
    occurred_start: date | None = None
    occurred_end: date | None = None
    era_label: str | None = None

    # `body` and `occurred_precision` are NOT NULL columns. They still have to be typed
    # optional (that is how "omitted" is expressed), so an explicit null would otherwise
    # sail through validation and blow up as an IntegrityError 500 at flush time.
    _NON_NULLABLE = ("body", "occurred_precision")

    @model_validator(mode="after")
    def _reject_explicit_nulls(self) -> Self:
        cleared = [
            name
            for name in self._NON_NULLABLE
            if name in self.model_fields_set and getattr(self, name) is None
        ]
        if cleared:
            raise ValueError(f"These fields cannot be cleared: {', '.join(cleared)}.")
        return self


class VisibilityUpdate(BaseModel):
    visibility: Visibility
    audience_ids: list[str] = []
    person_ids: list[str] = []

    @model_validator(mode="after")
    def _targets_require_custom(self) -> Self:
        if self.visibility is not Visibility.custom and (self.audience_ids or self.person_ids):
            raise ValueError("Audiences and people can only be named when visibility is 'custom'.")
        return self


class EntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    journal_id: str
    title: str | None
    body: str
    status: EntryStatus
    visibility: Visibility
    occurred_precision: OccurredPrecision
    occurred_start: date | None
    occurred_end: date | None
    era_label: str | None
    answered_prompt_id: str | None
    # The finished question this entry answers, denormalised for readers who hold no prompt
    # rows (every Viewer). Null when the entry answers nothing. See models/entry.py.
    answered_prompt_text: str | None
    # Shared-question link; see models/entry.py. Safe for every reader: an opaque id that names
    # no entry, journal, or person.
    telling_group_id: str | None = None
    conflict_of_entry_id: str | None
    # The files on this memory, metadata only — the bytes are fetched lazily from
    # `GET /api/attachments/{id}/blob` and are never mirrored (docs/ARCHITECTURE.md
    # §Attachments).
    #
    # Attachments have no pull arm of their own. `models/entry.py::Entry.attachments` filters
    # `deleted_at IS NULL`, so a removed file simply stops appearing in this array; the
    # client's `bulkPut` of the entry replaces the array wholesale, and that disappearance IS
    # the tombstone. It also means an attachment inherits the entry's withdrawal semantics
    # exactly: when `visible_entry_filter` stops matching an entry for a Viewer, `pull` sends
    # an entry tombstone and the attachments go with it, with no second rule to keep in step.
    #
    # Every attachment write calls `sync/revision.py::touch(entry)`, which is what moves the
    # entry's `rev` past a client's cursor and delivers this array. Without that touch a photo
    # would exist on the server and on nobody's phone, silently.
    #
    # Defaults to `[]` rather than being required: `EntryOut.model_validate` is called on ORM
    # rows in several places, and a hand-built `EntryOut` in a test or a future code path must
    # not become a required-argument error.
    attachments: list[AttachmentOut] = []
    # Who a `custom` entry is shared with, for the journal's writer only. `None` means "not
    # disclosed to you", distinct from `[]`, which means "shared with nobody". `EntryOut` also
    # reaches every Viewer through sync pull, and a Viewer must never learn who else can read
    # a memory. So the default is `None`, and only `api/entry_out.py` fills these, via
    # `for_reader`. Any path that calls `model_validate` directly fails closed.
    audience_ids: list[str] | None = None
    person_ids: list[str] | None = None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    rev: int

    @classmethod
    def for_reader(cls, entry: "Entry", *, shares: "ShareTargets | None") -> "EntryOut":
        """Serialise for a caller; `shares` is passed only when the caller writes the journal."""
        out = cls.model_validate(entry)
        if shares is None:
            return out
        return out.model_copy(
            update={
                "audience_ids": list(shares.audience_ids),
                "person_ids": list(shares.person_ids),
            }
        )


class EntryPageOut(BaseModel):
    """One page of entries plus the two facts a caller needs to ask for the next one.

    An envelope rather than a bare array, matching `SyncPullOut`: a full page and a final page
    are indistinguishable in a list, so "is there more" has to be said out loud.
    """

    items: list[EntryOut]
    has_more: bool
    #: The `offset` that fetches the next page; null when this page is the last one.
    next_offset: int | None

    @classmethod
    def from_page(cls, page: "EntryPage", items: list[EntryOut]) -> "EntryPageOut":
        """`items` are serialized by the caller (`api/entry_out.py`), because share targets
        depend on who is asking."""
        return cls(
            items=items,
            has_more=page.has_more,
            next_offset=page.next_offset,
        )
