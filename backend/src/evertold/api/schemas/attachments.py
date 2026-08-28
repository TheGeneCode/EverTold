"""Schemas for attachments: what one looks like on the wire, and what may be edited."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from evertold.models import AttachmentKind


class AttachmentOut(BaseModel):
    """One file on an entry.

    Metadata only — the bytes are fetched separately from
    `GET /api/attachments/{id}/blob`, lazily, and are never precached into the offline
    mirror (docs/ARCHITECTURE.md §Attachments). `sha256` travels so a client can tell two
    attachments apart by content and so a future integrity check needs no extra call.

    Tombstoned attachments never appear here: `models/entry.py::Entry.attachments` filters
    them out, and their disappearance from the entry's array is what tells a mirror to drop
    them (see the strategy index).
    """

    model_config = ConfigDict(from_attributes=True)

    id: str
    entry_id: str
    kind: AttachmentKind
    mime: str
    sha256: str
    size_bytes: int
    original_filename: str | None
    caption: str | None
    position: int
    width: int | None
    height: int | None
    duration_ms: int | None
    created_at: datetime
    updated_at: datetime


class AttachmentCaptionIn(BaseModel):
    # Matches the column width. `None` clears the caption.
    caption: str | None = Field(default=None, max_length=2000)
