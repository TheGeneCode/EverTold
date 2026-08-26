"""Schemas for entries: creating one, patching one, and reading one back."""

from datetime import date, datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, model_validator

from evertold.models import EntryStatus, OccurredPrecision, Visibility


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
    conflict_of_entry_id: str | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    rev: int
