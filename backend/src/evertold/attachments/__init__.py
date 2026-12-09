"""Attachment domain: content-addressed blob storage for photos and voice recordings.

`service.py` is the only module allowed to write `Attachment` rows; everything else here is
the leaf modules it composes.
"""

from evertold.attachments import blobs, mime
from evertold.attachments.mime import UnsupportedMediaError
from evertold.attachments.service import (
    TooManyAttachmentsError,
    add_attachment,
    attachment_root,
    list_for_entry,
    readable_attachment,
    restore_attachment,
    set_caption,
    trash_attachment,
)
from evertold.attachments.transcripts import (
    MAX_TRANSCRIPT_CHARS,
    Job,
    LeaseLostError,
    NotARecordingError,
    TranscriptionOffError,
    claim_next,
    complete,
    fail,
    initial_status,
    leased_attachment,
    retry,
    set_transcript,
)

__all__ = [
    "MAX_TRANSCRIPT_CHARS",
    "Job",
    "LeaseLostError",
    "NotARecordingError",
    "TooManyAttachmentsError",
    "TranscriptionOffError",
    "UnsupportedMediaError",
    "add_attachment",
    "attachment_root",
    "blobs",
    "claim_next",
    "complete",
    "fail",
    "initial_status",
    "leased_attachment",
    "list_for_entry",
    "mime",
    "readable_attachment",
    "restore_attachment",
    "retry",
    "set_caption",
    "set_transcript",
    "trash_attachment",
]
