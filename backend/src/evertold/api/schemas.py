"""Request and response schemas for the auth, journals, and entries APIs."""

from datetime import date, datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from evertold.auth.passwords import MIN_PASSWORD_LENGTH
from evertold.models import (
    Cadence,
    EntryStatus,
    OccurredPrecision,
    Visibility,
)


class AuthStatusOut(BaseModel):
    """What the SPA needs before it can decide which screen to show."""

    setup_complete: bool
    signed_in: bool


class BootstrapIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=1024)
    email: str | None = None

    @field_validator("email")
    @classmethod
    def _looks_like_an_address(cls, value: str | None) -> str | None:
        """A shape check, not validation.

        Email is optional and never required anywhere in v1, so `email-validator` is not
        worth a dependency; this only catches an obvious typo.
        """
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if "@" not in cleaned:
            raise ValueError("That doesn't look like an email address.")
        return cleaned


class LoginIn(BaseModel):
    # Bounded like BootstrapIn: no credential this long can ever match, so rejecting it at
    # validation caps what one rate-limited attempt can cost in argon2 work.
    display_name: str = Field(max_length=100)
    password: str = Field(max_length=1024)


class PersonOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    display_name: str
    is_steward: bool
    email: str | None


class EntryCreate(BaseModel):
    title: str | None = None
    body: str = ""
    visibility: Visibility = Visibility.standing
    occurred_precision: OccurredPrecision = OccurredPrecision.unknown
    occurred_start: date | None = None
    occurred_end: date | None = None
    era_label: str | None = None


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
    conflict_of_entry_id: str | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    rev: int


class JournalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    journaler_person_id: str
    title: str
    default_audience_id: str | None
    cadence: Cadence
    cadence_n: int | None
    timezone: str
    created_at: datetime
