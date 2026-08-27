"""This install's stable identity, used by the export manifest and the import conflict rule.

A file on the data volume rather than a column: the identifier says *which install* produced
an archive, the data volume is the thing being identified, and a column would cost a migration
for one string that never changes.
"""

import logging
from pathlib import Path

from evertold.config import get_settings
from evertold.datadir_file import DataDirFile
from evertold.models.base import new_id

logger = logging.getLogger(__name__)

INSTANCE_ID_FILENAME = "instance_id"

#: A UUID string and nothing else. A file this small that is not a UUID is a corrupted or
#: hand-edited file, and silently trusting it would let a stray byte become an archive's
#: identity — which the import conflict rule then compares against.
_MAX_INSTANCE_ID_LEN = 64

_file = DataDirFile(INSTANCE_ID_FILENAME, max_len=_MAX_INSTANCE_ID_LEN, label="instance id")


def instance_id_path() -> Path:
    return _file.path(get_settings().data_dir)


def _mint_instance_id() -> str:
    # Logged here rather than in DataDirFile: the *other* DataDirFile holds a secret, so
    # the helper never logs a value. This runs only for the thread that wins the mint.
    minted = new_id()
    logger.info("Minted instance id %s", minted)
    return minted


def get_instance_id() -> str:
    """This install's identifier, created on first read."""
    return _file.read(get_settings().data_dir, _mint_instance_id)
