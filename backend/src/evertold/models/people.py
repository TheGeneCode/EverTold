"""People domain: Person, DeviceSession, LinkToken."""

from datetime import datetime
from enum import StrEnum
from typing import Any

import sqlalchemy as sa
from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from evertold.models.base import Base, UTCDateTime, enum_type, new_id, utcnow


class Person(Base):
    __tablename__ = "person"
    # Named explicitly to match the migration's `create_index` call exactly — the model↔
    # migration drift check (`test_migrations.py::test_migration_matches_metadata`) compares
    # index names, not just column sets (see `models/misc.py::EmailJob` for the same pattern).
    __table_args__ = (sa.Index("ix_person_unsubscribe_token", "unsubscribe_token", unique=True),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    display_name: Mapped[str] = mapped_column(String, nullable=False)
    is_steward: Mapped[bool] = mapped_column(nullable=False, default=False)
    email: Mapped[str | None] = mapped_column(String)
    email_verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # The number the "Need help? Call ⟨Steward⟩" footer dials (UX-PRINCIPLES §14). Free
    # text, never parsed: families write "555-0134", "+44 7700 900123", or "Sam's mobile"
    # and any of those is a fine thing to show an 80-year-old.
    phone: Mapped[str | None] = mapped_column(String)
    # Argon2 hash. Only a Steward has one: everyone else authenticates by claim link and
    # never has a password (ARCHITECTURE.md §Auth flows).
    password_hash: Mapped[str | None] = mapped_column(String)
    # Per-kind email toggles. Default true, which is only meaningful once `email` is set —
    # with no address nothing sends whatever these say. See the migration's docstring.
    notify_nudges: Mapped[bool] = mapped_column(
        nullable=False, default=True, server_default=sa.true()
    )
    notify_digest: Mapped[bool] = mapped_column(
        nullable=False, default=True, server_default=sa.true()
    )
    notify_answers: Mapped[bool] = mapped_column(
        nullable=False, default=True, server_default=sa.true()
    )
    notify_asked: Mapped[bool] = mapped_column(
        nullable=False, default=True, server_default=sa.true()
    )
    # The long-lived, multi-use opt-out token, minted lazily by `mail.prefs` and then stable.
    # Stored in PLAINTEXT, unlike every other token in this app — see the note below.
    #
    # Plaintext is deliberate. A hash cannot be turned back into a token, so hashed storage
    # forces either one-shot links — broken the moment somebody clicks last week's digest —
    # or a row per message sent. And unlike a claim, invite or device token, this one mints no
    # session and grants no read: its entire power is to set one of the three booleans above
    # to False, which is strictly less than its owner can already do and cannot be reversed
    # through this route. It still rides in the URL fragment, so it never reaches a log.
    unsubscribe_token: Mapped[str | None] = mapped_column(String)
    # Which app this person opens first, when they hold more than one role: "admin",
    # "journal", "feed", or NULL for "work it out from what they hold". A plain String, not
    # an enum: this is a routing hint the family can change, not a domain state anything
    # branches on, and `landingRouteFor` re-validates it against what the person can actually
    # reach on every boot — a stored surface they have since lost access to falls back rather
    # than stranding them.
    default_surface: Mapped[str | None] = mapped_column(String)
    # Removed from the family by a Steward (FUTURE-IDEAS item 9). Deliberately NOT named
    # `deleted_at`: every other `deleted_at` in this schema means "in the 30-day trash, and
    # `jobs/purge.py` may hard-delete it". A removed person is never purged and `Person` is
    # not a `SyncMixin`, so the different name is the guard against a future purge job
    # treating a person like a trashed entry.
    #
    # Removal deletes nothing. `Grant`, `AudienceMember` and `EntryShare` rows all survive,
    # inert, exactly as `people/service.py::revoke_viewer` already preserves shares — which is
    # what lets `restore_person` give back the same journals and the same groups. Enforcement
    # is one chokepoint: `auth/deps.py::resolve_current_person` refuses a removed person, so
    # no route can hold a session for them.
    removed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)


class DeviceSession(Base):
    __tablename__ = "device_session"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    person_id: Mapped[str] = mapped_column(ForeignKey("person.id"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    label: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class LinkPurpose(StrEnum):
    claim = "claim"
    invite = "invite"


class LinkToken(Base):
    __tablename__ = "link_token"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    person_id: Mapped[str] = mapped_column(ForeignKey("person.id"), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    purpose: Mapped[LinkPurpose] = mapped_column(enum_type(LinkPurpose), nullable=False)
    grant_payload: Mapped[dict[str, Any]] = mapped_column(sa.JSON, nullable=False, default=dict)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_by: Mapped[str] = mapped_column(ForeignKey("person.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
