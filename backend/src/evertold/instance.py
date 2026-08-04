"""This install's stable identity, used by the export manifest and the import conflict rule.

A file on the data volume rather than a column: the identifier says *which install* produced
an archive, the data volume is the thing being identified, and a column would cost a migration
for one string that never changes.
"""

import logging
from pathlib import Path

from evertold.config import get_settings
from evertold.models.base import new_id

logger = logging.getLogger(__name__)

INSTANCE_ID_FILENAME = "instance_id"

#: A UUID string and nothing else. A file this small that is not a UUID is a corrupted or
#: hand-edited file, and silently trusting it would let a stray byte become an archive's
#: identity — which the import conflict rule then compares against.
_MAX_INSTANCE_ID_LEN = 64


def instance_id_path() -> Path:
    return get_settings().data_dir / INSTANCE_ID_FILENAME


def get_instance_id() -> str:
    """This install's identifier, created on first read.

    Not cached: `get_settings` is `lru_cache`d and the test suite repoints `data_dir` between
    tests, so a module-level cache would hand one test's identity to the next.
    """
    path = instance_id_path()
    try:
        existing = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        existing = ""
    if existing and len(existing) <= _MAX_INSTANCE_ID_LEN:
        return existing

    if existing:
        logger.warning("Ignoring an unreadable %s; minting a new instance id", path)
    minted = new_id()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write-then-replace so a crash mid-write cannot leave a half-written identity behind.
    tmp = path.with_suffix(".tmp")
    tmp.write_text(minted, encoding="utf-8")
    tmp.replace(path)
    logger.info("Minted instance id %s", minted)
    return minted
