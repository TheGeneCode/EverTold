"""The HMAC key emailed link tokens are derived from (auth/links.py::derive_link_token).

A file on the data volume for the same reason as mail/secret.py: a database-only copy —
Litestream replica, checkpoint, pre-migration copy — must carry no usable link. Losing it
only suppresses link mails still queued (their re-derived token no longer matches the stored
hash); links already delivered keep working, because redemption checks the hash alone.
"""

import logging
import secrets
from pathlib import Path

from evertold.config import get_settings
from evertold.datadir_file import DataDirFile

logger = logging.getLogger(__name__)

LINK_SECRET_FILENAME = "link_secret"
LINK_SECRET_BYTES = 32

#: A `token_urlsafe(32)` string is 43 characters; anything far longer is a corrupted or
#: hand-edited file and is re-minted rather than trusted.
_MAX_SECRET_LEN = 128

_file = DataDirFile(LINK_SECRET_FILENAME, max_len=_MAX_SECRET_LEN, label="link secret")


def link_secret_path() -> Path:
    return _file.path(get_settings().data_dir)


def _mint_secret() -> str:
    # Deliberately logs no value.
    logger.info("Minted a new link secret")
    return secrets.token_urlsafe(LINK_SECRET_BYTES)


def get_link_secret() -> bytes:
    """The HMAC key, created on first use. Never log the return value."""
    return _file.read(get_settings().data_dir, _mint_secret).encode("utf-8")
