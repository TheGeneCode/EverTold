"""`ops/backup/litestream-status.sh`: "has every database change reached the replica?"

Runs the real script under git-bash against a temp `/data` + replica tree whose mtimes are set
with `os.utime`. `sleep` is stubbed as an exported `BASH_ENV` function (same technique as
test_ops_restic_backup.py stubs `restic`/`curl`), so the recheck path runs instantly and can
"land" a replica write during the pause. Needs only git-bash, so there is no docker gate.

The invariant under test: an idle database whose replica is caught up is `ok` (the false alarm
that put a red banner on a healthy NAS), and a database change the replica never received is not.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from script_support import BASH, posix_path

pytestmark = pytest.mark.ops

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "ops" / "backup" / "litestream-status.sh"

HOUR = 3600

_BASH_ENV = """\
sleep() {
    echo "sleep $*" >> "$SLEEP_LOG"
    if [ -n "${TOUCH_ON_SLEEP:-}" ]; then touch "$TOUCH_ON_SLEEP"; fi
}
export -f sleep
"""


class Ctx:
    def __init__(self, tmp_path: Path) -> None:
        self.data = tmp_path / "data"
        self.db = self.data / "evertold.db"
        self.wal = self.data / "evertold.db-wal"
        self.replica = tmp_path / "replica"
        self.replica_file = self.replica / "ltx" / "0" / "0000000000000001-0000000000000001.ltx"
        self.status_dir = tmp_path / "status"
        self.sleep_log = tmp_path / "sleep.log"
        self.stub = tmp_path / "stubs.sh"
        self.data.mkdir()
        self.replica_file.parent.mkdir(parents=True)
        self.stub.write_text(_BASH_ENV, encoding="utf-8", newline="\n")

    def run(
        self, env: dict[str, str] | None = None
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, Any]]:
        full = {
            **os.environ,
            "BASH_ENV": posix_path(self.stub),
            "SLEEP_LOG": posix_path(self.sleep_log),
            "BACKUP_STATUS_DIR": posix_path(self.status_dir),
            "LITESTREAM_DB_PATH": posix_path(self.db),
            "LITESTREAM_REPLICA_DIR": posix_path(self.replica),
            **(env or {}),
        }
        result = subprocess.run(
            [BASH, posix_path(SCRIPT)],
            env=full,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        status = json.loads((self.status_dir / "litestream.json").read_text(encoding="utf-8"))
        assert status["target"] == "litestream"
        assert isinstance(status["replica_bytes"], int)
        return result, status

    def sleeps(self) -> list[str]:
        if not self.sleep_log.exists():
            return []
        return self.sleep_log.read_text(encoding="utf-8").splitlines()


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def _file(path: Path, stamp: float) -> Path:
    """Create `path` with some bytes and set its mtime to the epoch second `stamp`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * 16)
    os.utime(path, (stamp, stamp))
    return path


def _iso(stamp: float) -> str:
    return datetime.fromtimestamp(int(stamp), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _seconds_ago(iso: str) -> float:
    return time.time() - datetime.fromisoformat(iso).timestamp()


def test_idle_database_caught_up_is_ok(ctx: Ctx) -> None:
    now = time.time()
    _file(ctx.replica_file, now - 3 * HOUR)
    _file(ctx.db, now - 4 * HOUR)
    _file(ctx.wal, now - 4 * HOUR)

    _, status = ctx.run()

    assert status["ok"] is True
    assert status["error"] is None
    # "Verified in sync now", not the replica's 3-hour-old mtime.
    assert _seconds_ago(status["finished_at"]) < 120
    assert ctx.sleeps() == []


def test_same_second_mtimes_are_caught_up(ctx: Ctx) -> None:
    stamp = time.time() - 2 * HOUR
    for path in (ctx.replica_file, ctx.db, ctx.wal):
        _file(path, stamp)

    _, status = ctx.run()

    assert status["ok"] is True


def test_wal_within_grace_is_caught_up(ctx: Ctx) -> None:
    replica_at = time.time() - 2 * HOUR
    _file(ctx.replica_file, replica_at)
    _file(ctx.db, replica_at)
    _file(ctx.wal, replica_at + 200)

    _, status = ctx.run()

    assert status["ok"] is True


@pytest.mark.parametrize(("offset", "expected_ok"), [(300, True), (301, False)])
def test_grace_boundary_is_inclusive(ctx: Ctx, offset: int, expected_ok: bool) -> None:
    """write == replica + 300 is caught up; one second more is behind (`-gt`, not `-ge`)."""
    replica_at = int(time.time()) - 2 * HOUR
    _file(ctx.replica_file, replica_at)
    _file(ctx.db, replica_at)
    _file(ctx.wal, replica_at + offset)

    _, status = ctx.run({"LITESTREAM_RECHECK_SECONDS": "0"})

    assert status["ok"] is expected_ok


def test_checkpoint_newer_db_ignored_when_wal_exists(ctx: Ctx) -> None:
    """A passive checkpoint rewrites the db file after replication with no new data."""
    now = time.time()
    replica_at = now - 2 * HOUR
    _file(ctx.replica_file, replica_at)
    _file(ctx.wal, replica_at - 10)
    _file(ctx.db, now - 1 * HOUR)

    _, status = ctx.run()

    assert status["ok"] is True


def test_unreplicated_write_is_behind(ctx: Ctx) -> None:
    now = time.time()
    replica_at = now - 3 * HOUR
    write_at = now - 1 * HOUR
    _file(ctx.replica_file, replica_at)
    _file(ctx.db, write_at)
    _file(ctx.wal, write_at)

    _, status = ctx.run({"LITESTREAM_RECHECK_SECONDS": "0"})

    assert status["ok"] is False
    assert status["finished_at"] == _iso(replica_at)
    assert _iso(replica_at) in status["error"]
    assert _iso(write_at) in status["error"]
    assert ctx.sleeps() == []


def test_behind_rechecks_once_and_recovers(ctx: Ctx) -> None:
    """The first write after a long idle can precede Litestream's next 1s sync."""
    now = time.time()
    _file(ctx.replica_file, now - 3 * HOUR)
    _file(ctx.db, now - 1 * HOUR)
    _file(ctx.wal, now - 1 * HOUR)

    _, status = ctx.run({"TOUCH_ON_SLEEP": posix_path(ctx.replica_file)})

    assert ctx.sleeps() == ["sleep 5"]
    assert status["ok"] is True


def test_behind_after_recheck_stays_behind(ctx: Ctx) -> None:
    now = time.time()
    _file(ctx.replica_file, now - 3 * HOUR)
    _file(ctx.db, now - 1 * HOUR)
    _file(ctx.wal, now - 1 * HOUR)

    _, status = ctx.run()

    assert ctx.sleeps() == ["sleep 5"]
    assert status["ok"] is False


def test_no_wal_falls_back_to_db_file(ctx: Ctx) -> None:
    now = time.time()
    _file(ctx.replica_file, now - 3 * HOUR)
    _file(ctx.db, now - 1 * HOUR)

    _, status = ctx.run({"LITESTREAM_RECHECK_SECONDS": "0"})

    assert status["ok"] is False


def test_missing_replica_dir_reports_null(ctx: Ctx) -> None:
    ctx.replica_file.unlink(missing_ok=True)
    for directory in (ctx.replica_file.parent, ctx.replica_file.parent.parent, ctx.replica):
        directory.rmdir()
    _file(ctx.db, time.time())

    _, status = ctx.run()

    assert status["ok"] is False
    assert status["finished_at"] is None
    assert status["replica_bytes"] == 0
    assert status["error"] is not None


def test_empty_replica_dir_reports_null(ctx: Ctx) -> None:
    _file(ctx.db, time.time())

    _, status = ctx.run()

    assert status["ok"] is False
    assert status["finished_at"] is None


def test_missing_database_reports_error(ctx: Ctx) -> None:
    replica_at = time.time() - 1 * HOUR
    _file(ctx.replica_file, replica_at)

    _, status = ctx.run()

    assert status["ok"] is False
    assert status["finished_at"] == _iso(replica_at)
    assert status["error"] is not None


def test_litestream_status_does_not_use_gnu_only_find_flags() -> None:
    """Regression guard: GNU find's `-newermt` is not supported by Alpine/BusyBox find. Under
    `set -eu` inside a command substitution it fails *silently* (empty output, no error), which
    would make the script report every replica wrong forever, with no log line. `bash -n` cannot
    catch it (the flag is syntactically valid). The poller now compares `stat -c %Y` mtimes."""
    content = SCRIPT.read_text(encoding="utf-8")
    # Comment lines may name the forbidden flag to explain why it isn't used.
    code = "\n".join(line for line in content.splitlines() if not line.strip().startswith("#"))
    assert "-newermt" not in code, "GNU-only find flag reintroduced into an executable line"
    assert "stat -c" in code, "expected the BusyBox-compatible mtime read to still be present"
