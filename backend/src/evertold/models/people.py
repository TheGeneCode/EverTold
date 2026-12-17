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
    __table_args__ = (
        sa.Index("ix_person_unsubscribe_token_hash", "unsubscribe_token_hash", unique=True),
    )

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
    # The long-lived, multi-use opt-out token, stored **hashed** like every other token in
    # this app (`auth/tokens.py::hash_token`). The raw token is not random-per-person: it is
    # HMAC-SHA256(data-volume secret, person.id) — see `mail/secret.py` for why the key
    # lives off the database. That derivation is what lets `mail/prefs.py` re-emit the
    # *same* link in an email sent months later while the database only ever holds a hash;
    # a hashed random token could not be re-emitted at all, and rotating per message would
    # silently break every link in every older inbox.
    unsubscribe_token_hash: Mapped[str | None] = mapped_column(String)
    # Which app this person opens first, when they hold more than one role: "admin",
    # "journal", "feed", or NULL for "work it out from what they hold". A plain String, not
    # an enum: this is a routing hint the family can change, not a domain state anything
    # branches on, and `landingRouteFor` re-validates it against what the person can actually
    # reach on every boot — a stored surface they have since lost access to falls back rather
    # than stranding them.
    default_surface: Mapped[str | None] = mapped_column(String)
    # Removed from the family by a Steward (`plans/complete/18 - remove-people/`).
    # Deliberately NOT named `deleted_at`: every other `deleted_at` in this schema means "in
    # the 30-day trash, and `jobs/purge.py` may hard-delete it". A removed person is never
    # purged and `Person` is not a `SyncMixin`, so the different name is the guard against a
    # future purge job treating a person like a trashed entry.
    #
    # Removal deletes nothing. `Grant`, `AudienceMember` and `EntryShare` rows all survive,
    # inert, exactly as `people/service.py::revoke_viewer` already preserves shares — which is
    # what lets `restore_person` give back the same journals and the same groups. Enforcement
    # is one chokepoint: `auth/deps.py::resolve_current_person` refuses a removed person, so
    # no route can hold a session for them.
    removed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # The rev at which this person's reach (what they may read) last changed outside any synced
    # row: a grant given, a group joined or left, a default group swapped. `pull` restarts an
    # opted-in client whose cursor predates it. See `sync/reach.py`.
    resync_rev: Mapped[int] = mapped_column(
        sa.BigInteger, nullable=False, default=0, server_default="0"
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)


class RevokeReason(StrEnum):
    """Why a `DeviceSession` was revoked. Recorded because it is not recoverable later.

    `auth/sessions.py::adopt_or_create_session` reads it: a browser signing back in reuses
    the row it left behind, but only when that row was revoked by something the person
    themself did. `steward` and `person_removed` are the Steward's deliberate acts and are
    never resurrected — the device list has to keep saying what the Steward actually did
    (user decision, 2026-09-04; `BACKLOG.md` item 8).
    """

    signed_out = "signed_out"  # the person used Sign out
    steward = "steward"  # a Steward's "Sign this device out"
    password_reset = "password_reset"  # the reset sweep in api/auth.py::reset_password
    claim_replaced = "claim_replaced"  # a claim redemption replaced this browser's session
    person_removed = "person_removed"  # people/service.py::remove_person swept every session


class DeviceSession(Base):
    __tablename__ = "device_session"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    person_id: Mapped[str] = mapped_column(ForeignKey("person.id"), nullable=False, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    label: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # SHA-256 of the raw device-key cookie this browser carries — the same hashed-at-rest
    # discipline as `token_hash`, and never logged. NOT unique: two people signing in on one
    # family tablet each get their own row under the same key, and a Steward-revoked row keeps
    # its key while its successor takes the same one. Nullable because every row minted before
    # this column existed was never handed a key, and because a browser that refuses the
    # cookie still gets a session.
    #
    # This is NOT a credential. `auth/deps.py::resolve_current_person` never reads it; it only
    # names which row a *successful password login* should reuse.
    device_key_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    # Null while the session is live, and null on rows revoked before this column existed.
    revoked_reason: Mapped[RevokeReason | None] = mapped_column(enum_type(RevokeReason))


class LinkPurpose(StrEnum):
    claim = "claim"
    invite = "invite"
    password_reset = "password_reset"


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
