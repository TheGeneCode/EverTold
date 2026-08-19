"""Named, restorable whole-instance snapshots for testing.

A checkpoint captures the entire live database -- including device sessions, not just journal
content -- as a point-in-time fixture that can later be restored on the same instance.

This is a testing tool, not a backup: `docs/ops/BACKUPS.md` owns real backups (Litestream and
restic). Checkpoints live inside the data volume and are pruned on a small rolling window.
"""

from evertold.checkpoint.meta import CheckpointCorruptError, CheckpointError, CheckpointMeta
from evertold.checkpoint.store import (
    CheckpointExistsError,
    CheckpointNotFoundError,
    InvalidCheckpointNameError,
    RefusedToRestoreError,
    checkpoint_path,
    checkpoint_root,
    delete,
    disable_testing_instance,
    enable_testing_instance,
    is_testing_instance,
    list_checkpoints,
    restore,
    save,
)

__all__ = [
    "CheckpointError",
    "CheckpointCorruptError",
    "CheckpointExistsError",
    "CheckpointNotFoundError",
    "InvalidCheckpointNameError",
    "RefusedToRestoreError",
    "CheckpointMeta",
    "save",
    "restore",
    "delete",
    "list_checkpoints",
    "checkpoint_root",
    "checkpoint_path",
    "is_testing_instance",
    "enable_testing_instance",
    "disable_testing_instance",
]
