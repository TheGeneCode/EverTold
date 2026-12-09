"""Wire shapes for the worker API (`api/transcriber.py`)."""

from datetime import datetime

from pydantic import BaseModel, Field


class TranscriberJobOut(BaseModel):
    attachment_id: str
    lease_id: str
    mime: str
    size_bytes: int
    lease_expires_at: datetime


class TranscriberResultIn(BaseModel):
    lease_id: str = Field(min_length=36, max_length=36)
    transcript: str = Field(max_length=200_000)
    duration_ms: int | None = Field(default=None, ge=1, le=21_600_000)
    # Logged, e.g. `faster-whisper/small/int8`; not stored.
    engine: str = Field(default="", max_length=120)


class TranscriberFailIn(BaseModel):
    lease_id: str = Field(min_length=36, max_length=36)
    reason: str = Field(default="", max_length=500)
