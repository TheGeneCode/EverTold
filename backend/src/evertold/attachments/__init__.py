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

__all__ = [
    "TooManyAttachmentsError",
    "UnsupportedMediaError",
    "add_attachment",
    "attachment_root",
    "blobs",
    "list_for_entry",
    "mime",
    "readable_attachment",
    "restore_attachment",
    "set_caption",
    "trash_attachment",
]
