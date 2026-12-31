"""Life facts, notifications, email jobs, and the sync-op idempotency ledger."""

from datetime import datetime
from enum import StrEnum
from typing import Any

import sqlalchemy as sa
from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from evertold.models.base import Base, SyncMixin, UTCDateTime, enum_type, new_id, utcnow


class LifeFactKind(StrEnum):
    person = "person"
    place = "place"
    event = "event"
    freeform = "freeform"


class Relation(StrEnum):
    sibling = "sibling"
    child = "child"
    spouse = "spouse"
    parent = "parent"
    friend = "friend"
    pet = "pet"
    other = "other"


class LifeFactStatus(StrEnum):
    """Whether a fact may personalize prompts yet.

    A Viewer can *suggest* ("I think Nan's sister was called Ruth") but only the Journaler or
    the Steward can confirm. Unconfirmed facts sync so they can be reviewed, but
    `prompts.facts.build_context` excludes them, so a well-meant guess never rewrites what an
    elder is asked.
    """

    confirmed = "confirmed"
    suggested = "suggested"


class LifeFact(SyncMixin, Base):
    __tablename__ = "life_fact"

    journal_id: Mapped[str] = mapped_column(ForeignKey("journal.id"), nullable=False, index=True)
    kind: Mapped[LifeFactKind] = mapped_column(enum_type(LifeFactKind), nullable=False)
    relation: Mapped[Relation | None] = mapped_column(enum_type(Relation), nullable=True)
    # Singleton slot key: "self" (the Journaler) or "hometown". Deliberately a plain
    # indexed String rather than an enum with a CHECK — the legal set is validated in
    # `facts/service.py`, and adding a future slot must not require a SQLite table rebuild.
    role: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    birth_year: Mapped[int | None] = mapped_column()
    death_year: Mapped[int | None] = mapped_column()
    start_year: Mapped[int | None] = mapped_column()
    end_year: Mapped[int | None] = mapped_column()
    details: Mapped[dict[str, Any]] = mapped_column(sa.JSON, nullable=False, default=dict)
    status: Mapped[LifeFactStatus] = mapped_column(
        enum_type(LifeFactStatus),
        nullable=False,
        default=LifeFactStatus.confirmed,
        server_default=LifeFactStatus.confirmed.value,
    )
    # Who proposed it, when it arrived as a suggestion. Kept after confirmation so the
    # Steward can see a fact came from a family member rather than the elder.
    suggested_by_person_id: Mapped[str | None] = mapped_column(ForeignKey("person.id"))


class Notification(Base):
    __tablename__ = "notification"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    person_id: Mapped[str] = mapped_column(ForeignKey("person.id"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(sa.JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class EmailJobStatus(StrEnum):
    """Where a queued message is in its life.

    There is no `sending` state: the app is a single container with one worker thread, and the
    claim is a conditional UPDATE that bumps `attempts` before the send. A crash mid-send leaves
    the row `pending` with an attempt spent, which is the behaviour wanted — it retries once
    fewer rather than forever.
    """

    pending = "pending"
    sent = "sent"
    dead = "dead"


class EmailJob(Base):
    __tablename__ = "email_job"
    # Named explicitly to match the migration's `create_index` calls exactly — the model↔
    # migration drift check (`test_migrations.py::test_migration_matches_metadata`) compares
    # index names, not just column sets.
    __table_args__ = (
        sa.Index("ix_email_job_dedupe_key", "dedupe_key", unique=True),
        # The worker's only hot query: "pending and due, oldest first".
        sa.Index("ix_email_job_status_due_at", "status", "due_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    person_id: Mapped[str] = mapped_column(ForeignKey("person.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(sa.JSON, nullable=False, default=dict)
    # Doubles as the next-attempt time: backoff pushes this out rather than adding a
    # second clock the worker's due-query would have to keep in sync.
    due_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    error: Mapped[str | None] = mapped_column(String)
    status: Mapped[EmailJobStatus] = mapped_column(
        enum_type(EmailJobStatus),
        nullable=False,
        default=EmailJobStatus.pending,
        server_default=EmailJobStatus.pending.value,
    )
    attempts: Mapped[int] = mapped_column(nullable=False, default=0, server_default="0")
    # Natural idempotency key, e.g. "nudge:<prompt_id>:<person_id>". UNIQUE via the named
    # index above, so "one nudge per question per person" is a database fact rather than a
    # caller's good intention. Nullable: an ad-hoc job with no natural key is still insertable
    # (SQLite treats NULLs as distinct in a unique index).
    dedupe_key: Mapped[str | None] = mapped_column(String)
    updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class AppSetting(Base):
    """One instance setting (key/value): a Steward's choice, or a fact the server must remember
    across restarts (`attachments/transcriber_presence.py`).

    Not `SyncMixin`: these are instance settings, not memories, and never travel in sync pull.
    An absent key means the reading module's default, so a fresh install and an upgraded one
    behave the same. Read and written only through `evertold/app_settings.py`.
    """

    __tablename__ = "app_setting"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(200), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=utcnow, onupdate=utcnow
    )


class SyncOp(Base):
    """Ledger of applied client sync ops, keyed by the client's op uuid."""

    __tablename__ = "sync_op"

    # No default: the id IS the client-generated op uuid (the idempotency key), so a
    # replayed push is recognised as already-applied. Never server-generated.
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    device_session_id: Mapped[str] = mapped_column(ForeignKey("device_session.id"), nullable=False)
    applied_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
