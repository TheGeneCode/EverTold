"""Schemas for Life Facts: the personalization record behind template prompts."""

from datetime import datetime
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from evertold.models import LifeFactKind, LifeFactStatus, Relation


def _strip_required_name(value: str) -> str:
    """A fact's name, stripped, must still have words in it.

    Runs *after* `min_length` (Pydantic v2 `mode="after"` default), so `""` is caught by the
    length bound and `"   "` here — the same ordering `PromptComposeIn._strip_text` relies on.
    """
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("A detail needs a name.")
    return cleaned


class LifeFactOut(BaseModel):
    """A life fact as a Journaler or Steward sees it, including who suggested it."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    journal_id: str
    kind: LifeFactKind
    role: str | None
    relation: Relation | None
    name: str
    birth_year: int | None
    death_year: int | None
    start_year: int | None
    end_year: int | None
    details: dict[str, Any]
    status: LifeFactStatus
    suggested_by_person_id: str | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    rev: int


class LifeFactCreate(BaseModel):
    """A fact the Journaler (or Steward, on their behalf) records through the guided form.

    Years are bounded to the plausible window `agemath.is_plausible_birth_year` uses, so an
    obvious typo is a 422 before it ever reaches the service's own sanity checks.
    """

    kind: LifeFactKind
    name: str = Field(min_length=1, max_length=120)
    role: str | None = None
    relation: Relation | None = None
    birth_year: int | None = Field(default=None, ge=1800, le=3000)
    death_year: int | None = Field(default=None, ge=1800, le=3000)
    start_year: int | None = Field(default=None, ge=1800, le=3000)
    end_year: int | None = Field(default=None, ge=1800, le=3000)
    details: dict[str, Any] = Field(default_factory=dict)

    _strip_name = field_validator("name")(_strip_required_name)


class LifeFactPatch(BaseModel):
    """A partial edit. The router sends `model_dump(exclude_unset=True)`.

    Every field is optional so "not sent" and "explicitly set" stay different things; an
    all-empty body is rejected rather than burning a rev on a no-op (mirrors `EntryPatch`).
    """

    kind: LifeFactKind | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120)
    role: str | None = None
    relation: Relation | None = None
    birth_year: int | None = Field(default=None, ge=1800, le=3000)
    death_year: int | None = Field(default=None, ge=1800, le=3000)
    start_year: int | None = Field(default=None, ge=1800, le=3000)
    end_year: int | None = Field(default=None, ge=1800, le=3000)
    details: dict[str, Any] | None = None

    @field_validator("name")
    @classmethod
    def _strip_optional_name(cls, value: str | None) -> str | None:
        return None if value is None else _strip_required_name(value)

    @model_validator(mode="after")
    def _reject_empty(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("There is nothing to change here.")
        return self


class LifeFactSuggestIn(BaseModel):
    """A Viewer proposing a fact somebody has to confirm.

    Deliberately the narrowest input surface here — no `details` blob, no `start`/`end`/`death`
    years — because an unconfirmed guess should carry only what a confirmer can quickly check.
    """

    kind: LifeFactKind
    name: str = Field(min_length=1, max_length=120)
    relation: Relation | None = None
    role: str | None = None
    birth_year: int | None = Field(default=None, ge=1800, le=3000)

    _strip_name = field_validator("name")(_strip_required_name)
