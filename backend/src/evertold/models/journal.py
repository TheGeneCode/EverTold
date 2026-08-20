"""Journal domain: Journal, Grant, Audience, AudienceMember."""

from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from evertold.models.base import Base, UTCDateTime, enum_type, new_id, utcnow

if TYPE_CHECKING:
    from evertold.models.people import Person


class Cadence(StrEnum):
    off = "off"
    daily = "daily"
    every_n_days = "every_n_days"
    weekly = "weekly"


class GrantRole(StrEnum):
    viewer = "viewer"
    steward = "steward"


class Journal(Base):
    __tablename__ = "journal"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    journaler_person_id: Mapped[str] = mapped_column(
        ForeignKey("person.id"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String, nullable=False)
    # Deliberately NOT a ForeignKey: journal -> audience -> journal is a cycle, which
    # breaks metadata.create_all's table sort, and SQLite cannot ALTER TABLE ADD
    # CONSTRAINT afterwards (so use_alter is unavailable). The service layer validates
    # that this id names an audience belonging to this journal.
    default_audience_id: Mapped[str | None] = mapped_column(String(36))
    cadence: Mapped[Cadence] = mapped_column(
        enum_type(Cadence),
        nullable=False,
        default=Cadence.off,
    )
    cadence_n: Mapped[int | None] = mapped_column()
    timezone: Mapped[str] = mapped_column(String, nullable=False, default="UTC")
    # Retired because the person who writes it was removed (`people/service.py::remove_person`).
    # A listing state, never an access gate: `GET /api/journals` drops a retired journal, which
    # prunes it from the client mirror (`sync/mirror.ts::putJournals` replaces rather than
    # merges) and so out of the feed — but `journals/visibility.py::visible_entry_filter` is
    # untouched, because that predicate is the one place entry visibility is decided and it is
    # pinned by `tests/test_visibility_property.py`. Entries, shares and export are unaffected:
    # a family must always be able to walk away with the whole archive.
    retired_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    # Real FK, so no primaryjoin needed. Read-only: people are administered through
    # `people/service.py`, never through a journal.
    journaler: Mapped["Person"] = relationship("Person", viewonly=True, lazy="selectin")

    @property
    def journaler_display_name(self) -> str:
        """Whose journal this is, in the words a Viewer's feed says out loud.

        A Viewer holds no person directory — `/api/people` is Steward-only — so the name has
        to arrive with the journal or the feed cannot render a single line.
        """
        return self.journaler.display_name


class Grant(Base):
    __tablename__ = "grant"

    journal_id: Mapped[str] = mapped_column(ForeignKey("journal.id"), primary_key=True)
    person_id: Mapped[str] = mapped_column(ForeignKey("person.id"), primary_key=True)
    role: Mapped[GrantRole] = mapped_column(enum_type(GrantRole), nullable=False)


class Audience(Base):
    __tablename__ = "audience"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    journal_id: Mapped[str] = mapped_column(ForeignKey("journal.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)


class AudienceMember(Base):
    __tablename__ = "audience_member"

    audience_id: Mapped[str] = mapped_column(ForeignKey("audience.id"), primary_key=True)
    person_id: Mapped[str] = mapped_column(ForeignKey("person.id"), primary_key=True)
