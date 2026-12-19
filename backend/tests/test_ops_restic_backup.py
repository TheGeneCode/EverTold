"""`ops/backup/restic-backup.sh --if-due`: the hourly-attempt, once-a-day contract.

Runs the real script under git-bash with `restic` and `curl` stubbed as `BASH_ENV` shell
functions (see test_nas_scripts_functional's docstring for why functions rather than `$PATH`
stubs). `find`/`grep`/`sed` are real. Needs only git-bash, so there is no docker gate.

The invariant under test: a skipped hour never touches `restic.json`; a real failure does.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from script_support import BASH, posix_path

pytestmark = pytest.mark.ops

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "ops" / "backup" / "restic-backup.sh"
CRONTAB = REPO_ROOT / "ops" / "backup" / "crontab"

DEFAULT_REPO = "rest:http://evertold:secretpw@backup-host.lan:8000/evertold/"

_BASH_ENV = """\
restic() {
    echo "restic $*" >> "$RESTIC_LOG"
    case "$1" in
        backup) return "${FAKE_RESTIC_BACKUP_EXIT:-0}" ;;
        snapshots)
            case "$*" in *--json*) echo '[{"short_id":"abc12345"}]' ;; esac
            return 0 ;;
    esac
    return 0
}
curl() { echo "curl $*" >> "$CURL_LOG"; return "${FAKE_CURL_EXIT:-0}"; }
export -f restic curl
"""

RunBackup = Callable[..., "subprocess.CompletedProcess[str]"]


class Ctx:
    def __init__(self, tmp_path: Path, run: RunBackup) -> None:
        self.status_dir = tmp_path / "status"
        self.status_file = self.status_dir / "restic.json"
        self.restic_log = tmp_path / "restic.log"
        self.curl_log = tmp_path / "curl.log"
        self.lock = tmp_path / "lock"
        self.run = run


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    stub = tmp_path / "stubs.sh"
    stub.write_text(_BASH_ENV, encoding="utf-8", newline="\n")

    def run(
        args: list[str], *, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        full = {
            **os.environ,
            "BASH_ENV": posix_path(stub),
            "RESTIC_LOG": posix_path(tmp_path / "restic.log"),
            "CURL_LOG": posix_path(tmp_path / "curl.log"),
            "BACKUP_STATUS_DIR": posix_path(tmp_path / "status"),
            "RESTIC_BACKUP_LOCK": posix_path(tmp_path / "lock"),
            "RESTIC_REPOSITORY": DEFAULT_REPO,
            **(env or {}),
        }
        return subprocess.run(
            [BASH, posix_path(SCRIPT), *args],
            env=full,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    return Ctx(tmp_path, run)


def _write_status(directory: Path, *, ok: bool, age_hours: float) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "restic.json"
    flag = "true" if ok else "false"
    path.write_text(
        f'{{\n  "ok": {flag},\n  "finished_at": "2026-01-01T00:00:00Z"\n}}\n',
        encoding="utf-8",
        newline="\n",
    )
    stamp = time.time() - age_hours * 3600
    os.utime(path, (stamp, stamp))
    return path


def _backup_called(ctx: Ctx) -> bool:
    return ctx.restic_log.exists() and "restic backup" in ctx.restic_log.read_text()


def test_if_due_with_no_status_runs_and_writes_ok(ctx: Ctx) -> None:
    result = ctx.run(["--if-due"], env={"FAKE_CURL_EXIT": "0"})
    assert result.returncode == 0, result.stderr
    assert _backup_called(ctx)
    status = json.loads(ctx.status_file.read_text())
    assert status["ok"] is True
    assert status["snapshot_id"] == "abc12345"


def test_if_due_skips_silently_when_todays_backup_succeeded(ctx: Ctx) -> None:
    path = _write_status(ctx.status_dir, ok=True, age_hours=1)
    before = (path.read_bytes(), path.stat().st_mtime)
    result = ctx.run(["--if-due"])
    assert result.returncode == 0
    assert result.stdout == ""
    assert not ctx.restic_log.exists()
    assert not ctx.curl_log.exists()
    assert (path.read_bytes(), path.stat().st_mtime) == before


def test_if_due_runs_once_success_is_older_than_20h(ctx: Ctx) -> None:
    path = _write_status(ctx.status_dir, ok=True, age_hours=21)
    old_mtime = path.stat().st_mtime
    result = ctx.run(["--if-due"])
    assert result.returncode == 0, result.stderr
    assert _backup_called(ctx)
    assert path.stat().st_mtime > old_mtime


def test_if_due_retries_after_a_recent_real_failure(ctx: Ctx) -> None:
    _write_status(ctx.status_dir, ok=False, age_hours=1)
    result = ctx.run(["--if-due"])
    assert result.returncode == 0, result.stderr
    assert _backup_called(ctx)


@pytest.mark.parametrize("curl_exit", ["6", "7", "28"])
def test_unreachable_host_keeps_last_good_status_and_logs_one_line(
    ctx: Ctx, curl_exit: str
) -> None:
    path = _write_status(ctx.status_dir, ok=True, age_hours=25)
    before = (path.read_bytes(), path.stat().st_mtime)
    result = ctx.run(["--if-due"], env={"FAKE_CURL_EXIT": curl_exit})
    assert result.returncode == 0
    assert not ctx.restic_log.exists()
    assert (path.read_bytes(), path.stat().st_mtime) == before
    lines = result.stdout.strip().splitlines()
    assert len(lines) == 1
    assert "not reachable" in lines[0]


def test_unreachable_with_no_prior_status_writes_nothing(ctx: Ctx) -> None:
    result = ctx.run(["--if-due"], env={"FAKE_CURL_EXIT": "7"})
    assert result.returncode == 0
    assert not ctx.status_file.exists()


def test_other_curl_failures_fall_through_to_restic(ctx: Ctx) -> None:
    result = ctx.run(["--if-due"], env={"FAKE_CURL_EXIT": "60"})
    assert result.returncode == 0, result.stderr
    assert _backup_called(ctx)


def test_probe_url_carries_no_credentials(ctx: Ctx) -> None:
    ctx.run(["--if-due"], env={"FAKE_CURL_EXIT": "7"})
    logged = ctx.curl_log.read_text()
    assert "http://backup-host.lan:8000/evertold/" in logged
    assert "secretpw" not in logged


def test_non_rest_repository_is_not_probed(ctx: Ctx) -> None:
    result = ctx.run(["--if-due"], env={"RESTIC_REPOSITORY": "b2:bucket:/"})
    assert result.returncode == 0, result.stderr
    assert not ctx.curl_log.exists()
    assert _backup_called(ctx)


def test_manual_run_ignores_due_window_and_probe(ctx: Ctx) -> None:
    _write_status(ctx.status_dir, ok=True, age_hours=1)
    result = ctx.run([], env={"FAKE_CURL_EXIT": "7"})
    assert result.returncode == 0, result.stderr
    assert _backup_called(ctx)
    assert not ctx.curl_log.exists()


def test_manual_run_failure_still_writes_ok_false(ctx: Ctx) -> None:
    result = ctx.run([], env={"FAKE_RESTIC_BACKUP_EXIT": "1"})
    assert result.returncode == 1
    status = json.loads(ctx.status_file.read_text())
    assert status["ok"] is False
    assert status["error"] is not None


def test_unknown_argument_is_rejected_without_writing_status(ctx: Ctx) -> None:
    result = ctx.run(["--bogus"])
    assert result.returncode == 2
    assert not ctx.status_file.exists()


def test_if_due_gives_way_to_a_running_backup(ctx: Ctx) -> None:
    probe = subprocess.run(
        [BASH, "-c", "command -v flock"], capture_output=True, text=True, check=False
    )
    if probe.returncode != 0 or not shutil.which("sleep"):
        pytest.skip("flock not available in this bash")
    holder = subprocess.Popen([BASH, "-c", 'exec 9>"$0"; flock 9; sleep 5', posix_path(ctx.lock)])
    try:
        deadline = time.time() + 5
        while not ctx.lock.exists() and time.time() < deadline:
            time.sleep(0.05)
        time.sleep(0.3)  # let the holder take the flock after creating the file
        started = time.time()
        result = ctx.run(["--if-due"])
        assert result.returncode == 0
        assert time.time() - started < 5
        assert not ctx.restic_log.exists()
    finally:
        holder.terminate()
        holder.wait(timeout=10)


def test_crontab_runs_restic_hourly_with_if_due() -> None:
    lines = [
        line.split()
        for line in CRONTAB.read_text(encoding="utf-8").splitlines()
        if "restic-backup.sh" in line and not line.lstrip().startswith("#")
    ]
    assert len(lines) == 1
    fields = lines[0]
    assert fields[1] == "*"
    assert fields[0].isdigit()
    assert fields[6] == "--if-due"
