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


class LifeFact(SyncMixin, Base):
    __tablename__ = "life_fact"

    journal_id: Mapped[str] = mapped_column(ForeignKey("journal.id"), nullable=False, index=True)
    kind: Mapped[LifeFactKind] = mapped_column(enum_type(LifeFactKind), nullable=False)
    relation: Mapped[Relation | None] = mapped_column(enum_type(Relation), nullable=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    birth_year: Mapped[int | None] = mapped_column()
    death_year: Mapped[int | None] = mapped_column()
    start_year: Mapped[int | None] = mapped_column()
    end_year: Mapped[int | None] = mapped_column()
    details: Mapped[dict[str, Any]] = mapped_column(sa.JSON, nullable=False, default=dict)


class Notification(Base):
    __tablename__ = "notification"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    person_id: Mapped[str] = mapped_column(ForeignKey("person.id"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(sa.JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class EmailJob(Base):
    __tablename__ = "email_job"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    person_id: Mapped[str] = mapped_column(ForeignKey("person.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(sa.JSON, nullable=False, default=dict)
    due_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    error: Mapped[str | None] = mapped_column(String)


class SyncOp(Base):
    """Ledger of applied client sync ops, keyed by the client's op uuid."""

    __tablename__ = "sync_op"

    # No default: the id IS the client-generated op uuid (the idempotency key), so a
    # replayed push is recognised as already-applied. Never server-generated.
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    device_session_id: Mapped[str] = mapped_column(ForeignKey("device_session.id"), nullable=False)
    applied_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
