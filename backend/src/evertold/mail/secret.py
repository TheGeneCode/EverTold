"""The HMAC key behind every unsubscribe token.

A file on the data volume rather than a column or an env var. Not a column, because the
whole point is that a database leak — a Litestream replica, a checkpoint, an export
archive — carries no usable opt-out credential; a key stored beside the hashes would defeat
that. Not an env var, because it would sit in the same compose file on the same NAS (so it
buys no isolation) while adding a required deploy step that, if forgotten, silently breaks
every opt-out link in every inbox.

Minted on first use, so a Steward never configures anything. Losing it is survivable but
not free: a database-only restore into a fresh volume mints a new key, every derived token
changes, and unsubscribe links already sitting in inboxes stop working — `mail/prefs.py`
re-derives and rewrites each person's stored hash on their next email, so the app heals
itself. Keep the data volume in the backup set (docs/ops/BACKUPS.md).
"""

import logging
import secrets
from pathlib import Path

from evertold.config import get_settings
from evertold.datadir_file import DataDirFile

logger = logging.getLogger(__name__)

UNSUBSCRIBE_SECRET_FILENAME = "unsubscribe_secret"

#: 32 bytes, `token_urlsafe`-encoded — the same key length SHA-256's block size wants.
UNSUBSCRIBE_SECRET_BYTES = 32

#: A `token_urlsafe(32)` string is 43 characters. Anything appreciably longer is a corrupted
#: or hand-edited file; re-mint rather than trust it. The ceiling is generous so a key a
#: future version chose to make longer still reads back.
_MAX_SECRET_LEN = 128

_file = DataDirFile(
    UNSUBSCRIBE_SECRET_FILENAME, max_len=_MAX_SECRET_LEN, label="unsubscribe secret"
)


def unsubscribe_secret_path() -> Path:
    return _file.path(get_settings().data_dir)


def _mint_secret() -> str:
    # Deliberately logs no value, and says nothing a log reader could use.
    logger.info("Minted a new unsubscribe secret")
    return secrets.token_urlsafe(UNSUBSCRIBE_SECRET_BYTES)


def get_unsubscribe_secret() -> bytes:
    """The HMAC key, created on first use. Never log the return value."""
    return _file.read(get_settings().data_dir, _mint_secret).encode("utf-8")
