"""Schemas for journals, their audiences and their cadence."""

from datetime import datetime
from typing import Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, model_validator

from evertold.models import Cadence


class AudienceOut(BaseModel):
    id: str
    journal_id: str
    name: str
    member_ids: list[str]
    is_default: bool
    shared_entry_count: int


class JournalAudienceOut(BaseModel):
    """An audience as the Journaler's own visibility picker sees it.

    Deliberately leaner than `AudienceOut`: the elder picking who reads a story needs the
    group's name, not its membership roster. Withholding `member_ids` keeps this
    non-privileged route from becoming a way to enumerate people.
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str


class JournalReaderOut(BaseModel):
    """A person the Journaler may share a single entry with."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    display_name: str


class AudienceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class AudiencePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    # Replace-all when present; omitted means "leave membership alone".
    member_ids: list[str] | None = None


class DefaultAudienceUpdate(BaseModel):
    # Explicit null clears the default, which is a real (if discouraged) state.
    audience_id: str | None = None


class JournalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    journaler_person_id: str
    title: str
    # Whose journal this is. A Viewer has no person directory, so the name travels with the
    # journal rather than requiring a Steward-only lookup they would be refused.
    journaler_display_name: str
    default_audience_id: str | None
    cadence: Cadence
    cadence_n: int | None
    timezone: str
    created_at: datetime


class CadenceUpdate(BaseModel):
    cadence: Cadence
    cadence_n: int | None = None
    timezone: str = "UTC"

    @model_validator(mode="after")
    def _check_cadence(self) -> Self:
        """`every_n_days` is meaningless without a positive count, and a cadence in an
        unknown timezone would silently never fire — reject both as 422 rather than store a
        journal that never surfaces a question."""
        if self.cadence is Cadence.every_n_days and (self.cadence_n is None or self.cadence_n < 1):
            raise ValueError("Choose how many days between questions (at least 1).")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError("That isn't a timezone we recognise.") from error
        return self
