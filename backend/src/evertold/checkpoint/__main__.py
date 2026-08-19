"""CLI entry point: `python -m evertold.checkpoint`.

Shaped after `evertold.ops.manifest`, not `evertold.demo_seed.__main__`: `main(argv=None) ->
int` with subparsers, so every subcommand is directly testable by calling `main([...])` and
asserting the return code, without `subprocess` or `SystemExit` gymnastics.

Every guard in `evertold.checkpoint.store` raises a `CheckpointError` subclass with a message
already written for a human, so the single `try/except CheckpointError` around dispatch is the
only error handling this module needs -- an expected refusal never prints a traceback.
"""

import argparse
import json
import logging
import sqlite3
import sys
from pathlib import Path

from evertold import checkpoint
from evertold.checkpoint import CheckpointError, CheckpointNotFoundError, RefusedToRestoreError
from evertold.checkpoint.meta import CheckpointMeta, read_meta, to_json
from evertold.checkpoint.store import AUTO_RESTORE_PREFIX, testing_marker_path
from evertold.config import get_settings

logger = logging.getLogger(__name__)

_HEADER = f"{'NAME':<24} {'SAVED':<16} {'REV':<8} {'ENTRIES':>7} {'PEOPLE':>6} {'SIZE':>7}  NOTE"


def _format_row(meta: CheckpointMeta) -> str:
    """One line of the `list`/`save` table. Shared so the columns cannot drift apart."""
    saved = meta.created_at.astimezone().strftime("%Y-%m-%d %H:%M")
    rev = (meta.schema_revision or "unmigrated")[:8]
    entries = meta.counts.get("entry", -1)
    people = meta.counts.get("person", -1)
    size_mib = meta.db_bytes / (1024 * 1024)
    note = (meta.note or "")[:40]
    return f"{meta.name:<24} {saved:<16} {rev:<8} {entries:>7} {people:>6} {size_mib:>7.1f}  {note}"


def _probe_database_unlocked(db_path: Path) -> None:
    """Best-effort check that nothing else currently has a write/read transaction open on
    `db_path` -- catches the common case of `just demo`'s uvicorn still being up, which would
    otherwise leave that process holding a handle to a file the restore is about to replace.

    Advisory only: WAL mode permits concurrent readers, so a server that happens to be idle
    will not trip it. The probe always closes its own connection in `finally`, including on
    the success path -- it must never itself become the process that blocks the restore it is
    checking for.
    """
    if not db_path.exists():
        return
    connection = sqlite3.connect(str(db_path), timeout=0)
    try:
        connection.execute("BEGIN EXCLUSIVE")
        connection.execute("ROLLBACK")
    except sqlite3.OperationalError as exc:
        raise RefusedToRestoreError(
            "Something else has the database open (is `just demo` still running?). Stop it "
            "first: `just demo-stop`. --force bypasses this check if the lock is a stale "
            "reader, but it does not bypass the schema-revision refusal."
        ) from exc
    finally:
        connection.close()


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m evertold.checkpoint",
        description="Named, restorable whole-instance snapshots for testing.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    save_parser = subparsers.add_parser("save", help="snapshot the current database under a name")
    save_parser.add_argument("name", help="checkpoint name")
    save_parser.add_argument("--note", help="a short note recording why this checkpoint exists")
    save_parser.add_argument(
        "--overwrite", action="store_true", help="replace an existing checkpoint of the same name"
    )

    restore_parser = subparsers.add_parser(
        "restore", help="revert the database to a previously saved checkpoint"
    )
    restore_parser.add_argument("name", help="checkpoint name")
    restore_parser.add_argument(
        "--force",
        action="store_true",
        help="bypass the .testing-instance marker guard and the open-database probe; never "
        "bypasses the schema-revision refusal",
    )
    restore_parser.add_argument(
        "--no-migrate", action="store_true", help="skip running forward migrations after restoring"
    )

    list_parser = subparsers.add_parser("list", help="list saved checkpoints, newest first")
    list_parser.add_argument(
        "--all", action="store_true", help="also show internal _pre-restore-* auto-saves"
    )
    list_parser.add_argument(
        "--json", action="store_true", help="print as a JSON array instead of a table"
    )

    delete_parser = subparsers.add_parser(
        "delete", help="retire a checkpoint (renamed aside, not deleted)"
    )
    delete_parser.add_argument("name", help="checkpoint name")

    subparsers.add_parser(
        "enable", help="mark this instance as disposable so restore can run without --force"
    )
    subparsers.add_parser("disable", help="remove the disposable-instance marker")

    show_parser = subparsers.add_parser("show", help="print one checkpoint's metadata as JSON")
    show_parser.add_argument("name", help="checkpoint name")

    return parser.parse_args(argv)


def _cmd_save(args: argparse.Namespace) -> int:
    meta = checkpoint.save(args.name, note=args.note, overwrite=args.overwrite)
    print(_format_row(meta))
    print(checkpoint.checkpoint_path(args.name).resolve())
    return 0


def _cmd_restore(args: argparse.Namespace) -> int:
    if not args.force:
        _probe_database_unlocked(get_settings().data_dir / "evertold.db")
    meta = checkpoint.restore(args.name, force=args.force, migrate=not args.no_migrate)

    saved_local = meta.created_at.astimezone().strftime("%Y-%m-%d %H:%M")
    print(f"Restored {args.name!r} (saved {saved_local})")

    auto_checkpoints = [
        m
        for m in checkpoint.list_checkpoints(include_internal=True)
        if m.name.startswith(AUTO_RESTORE_PREFIX)
    ]
    if auto_checkpoints:
        # Newest first (list_checkpoints' sort order), so [0] is this restore's own auto-save.
        print(f"Previous state auto-saved as {auto_checkpoints[0].name!r}")

    print(
        "The app must be stopped during a restore -- if it wasn't, stop it now with "
        "`just demo-stop`. Start it again with `just demo-resume`: a plain `just demo` "
        "re-seeds the database and would throw this restored state away."
    )
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    metas = checkpoint.list_checkpoints(include_internal=args.all)

    if args.json:
        print(json.dumps([json.loads(to_json(m)) for m in metas], indent=2, sort_keys=True))
        return 0

    if not metas:
        print("No checkpoints yet. Build some state in the app, then: just ckpt-save <name>")
        return 0

    print(_HEADER)
    for meta in metas:
        print(_format_row(meta))
    return 0


def _cmd_delete(args: argparse.Namespace) -> int:
    dest = checkpoint.delete(args.name)
    print(f"Renamed {args.name!r} aside to {dest} -- not deleted; it will be pruned later.")
    return 0


def _cmd_enable(args: argparse.Namespace) -> int:
    path = checkpoint.enable_testing_instance()
    print(f"Marked this instance as disposable ({path}).")
    print(
        "restore can now run here without --force. NEVER run this against a real family's database."
    )
    return 0


def _cmd_disable(args: argparse.Namespace) -> int:
    checkpoint.disable_testing_instance()
    print(f"Removed the disposable-instance marker ({testing_marker_path()}).")
    return 0


def _cmd_show(args: argparse.Namespace) -> int:
    path = checkpoint.checkpoint_path(args.name)
    if not path.is_dir():
        raise CheckpointNotFoundError(f"No checkpoint named {args.name!r}.")
    meta = read_meta(path)
    print(json.dumps(json.loads(to_json(meta)), indent=2, sort_keys=True))
    return 0


_COMMANDS = {
    "save": _cmd_save,
    "restore": _cmd_restore,
    "list": _cmd_list,
    "delete": _cmd_delete,
    "enable": _cmd_enable,
    "disable": _cmd_disable,
    "show": _cmd_show,
}


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = _parse_args(argv)
    try:
        return _COMMANDS[args.command](args)
    except CheckpointError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
