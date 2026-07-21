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
