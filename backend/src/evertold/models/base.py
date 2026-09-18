"""Cross-cutting model primitives: aware-UTC enforcement, UUIDv7 ids, sync columns."""

from datetime import UTC, datetime
from enum import Enum

import sqlalchemy as sa
import uuid6
from sqlalchemy import BigInteger, CheckConstraint, String
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    """Current time as an aware UTC datetime."""
    return datetime.now(UTC)


def new_id() -> str:
    """Generate a UUIDv7 string id.

    UUIDv7 is time-ordered (so ids sort by creation time, which keeps SQLite b-tree
    inserts append-only) and client-generatable offline: MVP phase 5 clients mint
    compatible ids locally while offline and the server accepts them as-is.
    """
    return str(uuid6.uuid7())


def enum_type(enum_cls: type[Enum]) -> sa.Enum:
    """Portable enum column type: TEXT plus a real CHECK constraint.

    Every flag matters and all three must travel together, which is why this is a
    helper rather than a repeated literal:

    - `native_enum=False` — store TEXT (SQLite has no native ENUM).
    - `validate_strings=True` — reject bad strings on the ORM write path.
    - `create_constraint=True` — actually emit the CHECK in DDL. SQLAlchemy 2.x
      defaults this to False, so without it the column accepts any string from a
      raw-SQL or non-ORM writer and only the Python side is guarded.
    """
    return sa.Enum(enum_cls, native_enum=False, validate_strings=True, create_constraint=True)


class UTCDateTime(TypeDecorator[datetime]):
    """Datetime column that refuses naive values and always returns aware UTC.

    SQLite has no timezone-aware type, so aware values are normalised to UTC and
    stored naive; reads re-attach UTC. Naive input is rejected at the boundary
    rather than silently assumed to be UTC.
    """

    impl = sa.DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
            raise ValueError("naive datetime rejected; pass an aware UTC datetime")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC)


class SyncMixin:
    """Columns every syncable table carries (entry, prompt, life_fact).

    `rev` starts at 0 meaning "not yet stamped"; the phase-2 flush listener assigns
    the real monotonic value from the rev_counter row inside the write transaction.
    """

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    rev: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False, default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True, default=None)


class RevCounter(Base):
    """Single-row monotonic revision counter (SQLite has no sequences)."""

    __tablename__ = "rev_counter"
    __table_args__ = (CheckConstraint("id = 1", name="rev_counter_singleton"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    value: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
