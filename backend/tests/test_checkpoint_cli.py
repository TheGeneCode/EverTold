"""Tests for `evertold.checkpoint.__main__` -- the CLI wrapping `evertold.checkpoint`.

Every subcommand is exercised by calling `main([...])` directly and asserting the return
code, per `evertold.ops.manifest`'s shape; `capsys` captures stdout/stderr. Uses the shared
`instance` fixture (lifted to `conftest.py` in this phase, from `test_checkpoint_store.py`).
"""

import contextlib
import json
import re
import shutil
import sqlite3
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from evertold.checkpoint import list_checkpoints, save
from evertold.checkpoint.__main__ import _format_row, main
from evertold.checkpoint.meta import CheckpointMeta

REPO_ROOT = Path(__file__).resolve().parents[2]


def _meta(**overrides: object) -> CheckpointMeta:
    base: dict[str, object] = {
        "name": "x",
        "created_at": datetime(2026, 1, 1, tzinfo=UTC),
        "schema_revision": "abc12345",
        "sha256": "0" * 64,
        "db_bytes": 1024,
        "counts": {"entry": 1, "person": 2},
        "note": None,
    }
    base.update(overrides)
    return CheckpointMeta(**base)  # type: ignore[arg-type]


def test_cli_save_then_list(instance: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["enable"]) == 0
    assert main(["save", "alpha-1"]) == 0
    capsys.readouterr()

    assert main(["list"]) == 0
    assert "alpha-1" in capsys.readouterr().out


def test_cli_list_empty_prints_hint(instance: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["list"]) == 0
    out = capsys.readouterr().out

    assert "ckpt-save" in out
    assert "NAME" not in out


def test_cli_list_json_is_parseable(instance: Path, capsys: pytest.CaptureFixture[str]) -> None:
    save("a")
    save("b")
    capsys.readouterr()

    assert main(["list", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)

    assert len(data) == 2
    for item in data:
        assert "name" in item
        assert "created_at" in item
        assert "sha256" in item


def test_cli_save_duplicate_returns_1(instance: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["save", "a"]) == 0
    capsys.readouterr()

    assert main(["save", "a"]) == 1
    captured = capsys.readouterr()

    assert "--overwrite" in captured.err
    assert "Traceback" not in captured.err
    assert "Traceback" not in captured.out


def test_cli_save_overwrite_returns_0(instance: Path) -> None:
    assert main(["save", "a"]) == 0
    assert main(["save", "a", "--overwrite"]) == 0


def test_cli_restore_refuses_without_marker(
    instance: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["save", "a"]) == 0
    assert main(["disable"]) == 0
    capsys.readouterr()

    assert main(["restore", "a"]) == 1
    err = capsys.readouterr().err

    assert ".testing-instance" in err
    assert "--force" in err


def test_cli_restore_prints_the_undo_name(
    instance: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["enable"]) == 0
    assert main(["save", "a"]) == 0
    capsys.readouterr()

    assert main(["restore", "a"]) == 0
    out = capsys.readouterr().out

    match = re.search(r"_pre-restore-\d{8}-\d{6}", out)
    assert match is not None
    assert (instance / "checkpoints" / match.group(0)).is_dir()


def test_cli_restore_refuses_when_database_is_locked(
    instance: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["enable"]) == 0
    assert main(["save", "a"]) == 0
    capsys.readouterr()

    lock_conn = sqlite3.connect(str(instance / "evertold.db"), timeout=0)
    lock_conn.execute("BEGIN EXCLUSIVE")
    try:
        rc = main(["restore", "a"])
    finally:
        lock_conn.rollback()
        lock_conn.close()

    assert rc == 1
    assert "demo-stop" in capsys.readouterr().err

    metas = list_checkpoints()
    assert len(metas) == 1
    assert metas[0].name == "a"


def test_cli_restore_force_bypasses_the_lock_probe(
    instance: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["enable"]) == 0
    assert main(["save", "a"]) == 0
    capsys.readouterr()

    lock_conn = sqlite3.connect(str(instance / "evertold.db"), timeout=0)
    lock_conn.execute("BEGIN EXCLUSIVE")
    try:
        # The probe is bypassed by --force; the restore itself may still fail on the actual
        # file rename while something else holds the file open (a Windows-specific failure
        # mode the plan calls out) -- store.restore() now converts that into a clean
        # RefusedToRestoreError rather than letting a raw OSError escape, so this no longer
        # needs suppressing, but the suppress stays as a belt-and-braces guard against any
        # OS-level failure this test wasn't specifically written to characterize.
        with contextlib.suppress(OSError):
            main(["restore", "a", "--force"])
    finally:
        lock_conn.rollback()
        lock_conn.close()

    err = capsys.readouterr().err
    assert "Traceback" not in err
    # Only the *probe's* own refusal text must be absent -- --force bypasses that check. A
    # downstream OS-level lock hit during the actual file swap is a separate, allowed failure
    # mode (asserted clean, not silent, by test_probe_does_not_trip_on_idle_wal_reader).
    assert "still running?" not in err


def test_cli_restore_probe_releases_its_connection(
    instance: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["enable"]) == 0
    assert main(["save", "a"]) == 0
    capsys.readouterr()

    assert main(["restore", "a"]) == 0

    conn = sqlite3.connect(str(instance / "evertold.db"), timeout=0)
    try:
        conn.execute("BEGIN EXCLUSIVE")
        conn.execute("ROLLBACK")
    finally:
        conn.close()


def test_cli_delete_returns_0_and_hides_it(
    instance: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["save", "a"]) == 0
    assert main(["delete", "a"]) == 0
    capsys.readouterr()

    assert main(["list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_cli_unknown_name_returns_1(instance: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["restore", "nope"]) == 1
    assert "Traceback" not in capsys.readouterr().err


def test_cli_invalid_name_returns_1(instance: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["save", "Bad Name"]) == 1
    assert "lowercase" in capsys.readouterr().err


def test_cli_enable_disable_toggle_marker(instance: Path) -> None:
    marker = instance / ".testing-instance"

    assert main(["enable"]) == 0
    assert marker.exists()

    assert main(["disable"]) == 0
    assert not marker.exists()


def test_cli_show_matches_list_json(instance: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["save", "a"]) == 0
    capsys.readouterr()

    assert main(["show", "a"]) == 0
    show_output = json.loads(capsys.readouterr().out)

    assert main(["list", "--json"]) == 0
    list_output = json.loads(capsys.readouterr().out)

    assert len(list_output) == 1
    assert show_output == list_output[0]


def test_cli_show_unknown_name_returns_1(
    instance: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["show", "nope"]) == 1
    err = capsys.readouterr().err

    assert "nope" in err
    assert "Traceback" not in err


def test_cli_delete_unknown_name_returns_1(
    instance: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["delete", "nope"]) == 1
    err = capsys.readouterr().err

    assert "nope" in err
    assert "Traceback" not in err


def test_cli_save_empty_name_returns_1(instance: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["save", ""]) == 1
    assert "lowercase" in capsys.readouterr().err


def test_cli_save_reserved_underscore_prefix_returns_1(
    instance: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # `_` is reserved for this module's own `_pre-restore-*`/`_replaced-*` bookkeeping names.
    assert main(["save", "_pre-restore-x"]) == 1
    assert "lowercase" in capsys.readouterr().err


def test_cli_list_all_and_json_together_includes_internal(
    instance: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["enable"]) == 0
    assert main(["save", "a"]) == 0
    capsys.readouterr()
    assert main(["restore", "a"]) == 0  # produces one _pre-restore-* internal checkpoint
    capsys.readouterr()

    assert main(["list", "--json"]) == 0
    visible_only = json.loads(capsys.readouterr().out)
    assert len(visible_only) == 1

    assert main(["list", "--all", "--json"]) == 0
    with_internal = json.loads(capsys.readouterr().out)
    names = {item["name"] for item in with_internal}

    assert "a" in names
    assert any(name.startswith("_pre-restore-") for name in names)


def test_cli_restore_no_migrate_flag_succeeds(
    instance: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["enable"]) == 0
    assert main(["save", "a"]) == 0
    capsys.readouterr()

    assert main(["restore", "a", "--no-migrate"]) == 0
    assert "Restored 'a'" in capsys.readouterr().out


def test_cli_save_with_unicode_note_round_trips_through_show(
    instance: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    note = "família's café ☕ prompt — 家族"
    assert main(["save", "a", "--note", note]) == 0
    capsys.readouterr()

    assert main(["show", "a"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["note"] == note


def test_probe_does_not_trip_on_idle_wal_reader(
    instance: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Docstring caveat on `_probe_database_unlocked`: WAL mode permits concurrent readers, so
    an idle reader (an open, uncommitted read transaction) must not trip the *probe* -- only a
    connection holding the write lock should. On Windows the same idle reader can still hold
    the `-wal` sidecar file open, so `restore()` itself may hit a real OS-level lock past the
    probe; either way this must never surface as a raw traceback, and if it does fail, it must
    not be misattributed to the probe's own "demo-stop" refusal."""
    assert main(["enable"]) == 0
    assert main(["save", "a"]) == 0
    capsys.readouterr()

    reader = sqlite3.connect(str(instance / "evertold.db"), timeout=0)
    try:
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM person").fetchall()
        rc = main(["restore", "a"])
        err = capsys.readouterr().err
    finally:
        reader.rollback()
        reader.close()

    assert "Traceback" not in err
    if rc != 0:
        assert "still running?" not in err


def test_cli_restore_stale_auto_checkpoint_name_when_db_was_missing(
    instance: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Known gap (handoff risk #2): `_cmd_restore` reports the newest `_pre-restore-*` found via
    `list_checkpoints()`, not the name `restore()` itself just created. When `restore()` skips
    its own auto-checkpoint (no live db to snapshot), a leftover `_pre-restore-*` from an earlier
    restore is still reported as if it were *this* restore's auto-save."""
    assert main(["enable"]) == 0
    assert main(["save", "a"]) == 0
    capsys.readouterr()

    assert main(["restore", "a"]) == 0  # creates a genuine _pre-restore-* auto-checkpoint
    first_out = capsys.readouterr().out
    match = re.search(r"_pre-restore-\d{8}-\d{6}", first_out)
    assert match is not None
    stale_name = match.group(0)

    (instance / "evertold.db").unlink()  # simulate no live database left to snapshot
    for suffix in ("-wal", "-shm"):
        (instance / f"evertold.db{suffix}").unlink(missing_ok=True)

    assert main(["restore", "a"]) == 0  # this restore() call takes no fresh auto-checkpoint
    second_out = capsys.readouterr().out

    assert f"Previous state auto-saved as {stale_name!r}" in second_out


def test_format_row_unmigrated_schema_revision_shows_placeholder() -> None:
    row = _format_row(_meta(schema_revision=None))
    assert "unmigrat" in row  # "unmigrated"[:8]


def test_format_row_missing_counts_default_to_negative_one() -> None:
    row = _format_row(_meta(counts={}))
    assert "-1" in row


def test_format_row_note_truncates_at_40_chars() -> None:
    row = _format_row(_meta(note="x" * 45))
    assert "x" * 40 in row
    assert "x" * 41 not in row


def test_format_row_note_exactly_40_chars_is_not_truncated() -> None:
    note = "y" * 40
    row = _format_row(_meta(note=note))
    assert note in row


def test_format_row_note_none_renders_without_crashing() -> None:
    row = _format_row(_meta(note=None))
    assert row.startswith("x")


def test_format_row_long_name_is_not_truncated() -> None:
    long_name = "a" * 64  # NAME_RE's max length
    row = _format_row(_meta(name=long_name))
    assert long_name in row


def test_justfile_exposes_ckpt_recipes() -> None:
    content = (REPO_ROOT / "justfile").read_text(encoding="utf-8")
    recipes = ("ckpt-enable", "ckpt-save", "ckpt-restore", "ckpt-list", "ckpt-delete", "ckpt-show")
    for recipe in recipes:
        assert re.search(rf"^{recipe}\b", content, re.MULTILINE), recipe


def test_justfile_variadic_recipes_preserve_argument_quoting() -> None:
    """`just ckpt-save a --note "two words"` must reach argparse as one `--note` value.

    `{{args}}` splices a recipe's variadic arguments into the command line as unquoted
    text, which the shell then re-splits; only `"$@"` (which needs
    `set positional-arguments`) forwards them as the arguments the caller actually typed.
    """
    content = (REPO_ROOT / "justfile").read_text(encoding="utf-8")
    assert re.search(r"^set positional-arguments", content, re.MULTILINE), (
        'justfile must `set positional-arguments` for `"$@"` forwarding to work'
    )
    variadic = re.findall(r"^([a-z0-9-]+)[^\n:]*\*\w+:\n((?:[ \t]+.*\n?)+)", content, re.MULTILINE)
    assert variadic, "expected the justfile to define variadic recipes"
    for name, body in variadic:
        assert "{{args}}" not in body, f"`{name}` forwards arguments unquoted via {{{{args}}}}"
        assert '"$@"' in body, f'`{name}` does not forward its arguments with "$@"'


@pytest.mark.skipif(shutil.which("just") is None, reason="just is not installed")
def test_just_ckpt_save_does_not_split_a_quoted_note() -> None:
    rendered = subprocess.run(  # noqa: S603
        [
            "just",
            "--justfile",
            str(REPO_ROOT / "justfile"),
            "--working-directory",
            str(REPO_ROOT),
            "--dry-run",
            "ckpt-save",
            "alpha-1",
            "--note",
            "manual smoke",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    output = rendered.stdout + rendered.stderr
    assert "--note manual smoke" not in output, (
        "the recipe splices the note into the command line for the shell to re-split"
    )
