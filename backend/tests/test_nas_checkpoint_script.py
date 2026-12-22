"""Execution-based boundary tests for `scripts/nas-checkpoint.ps1` (phase 5 of
nas-testing-checkpoints).

`test_ops_deploy_scripts.py` already covers this script's static invariants (parses, no
hardcoded secrets, explicit compose files, `-T` on every exec, restart-in-finally, no CRLF
dependency). Those checks read the file as text; none of them ever run it. The handoff's own
"highest-risk areas" section calls out four things that got zero runtime exercise: `push`/
`pull`'s digest verification and overwrite-aside logic, `Get-LocalDataOverride`'s dotenv
parsing, the `restore` confirm/`-Force`/try-finally interaction, and the sha256
case-insensitive compare. This file runs the real script against fake `ssh`/`scp`/`uv`
binaries (never a real NAS, never the developer's real `.env`) to exercise all four.

Isolation: the script is *copied* into a per-test scratch directory as
`<scratch>/scripts/nas-checkpoint.ps1` before every run, because `$RepoRoot = Split-Path
-Parent $PSScriptRoot` — pointing `-File` at the real repo's copy would resolve `$RepoRoot`
to the real repo root and make the script read the real `backend/data/checkpoints` and the
real repo-root `.env` (which holds live secrets, per test_ops_deploy_scripts.py's own
comment on why the dotenv parser is pinned as a regex there rather than exercised live). The
scratch copy makes every path the script touches -- `.env`, `backend/data/checkpoints`, the
local checkpoint dir -- fully disposable.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_NAS_CHECKPOINT_SRC = REPO_ROOT / "scripts" / "nas-checkpoint.ps1"

_HAS_POWERSHELL = shutil.which("powershell") is not None
pytestmark = [
    pytest.mark.ops,
    pytest.mark.skipif(not _HAS_POWERSHELL, reason="powershell not available in this environment"),
]

# --- fake ssh -------------------------------------------------------------------------------
#
# Matches on substrings of the remote command text, same technique
# test_ops_deploy_scripts.py's `_FAKE_SSH_PS1` uses for nas-deploy.ps1. Every branch is
# independently controllable via an env var so one shim serves every test in this file.

_FAKE_SSH_PS1 = r"""
$cmdText = $args[$args.Count - 1]
# The OpenSSH 10.1+ post-quantum notice (and any other ssh chatter) arrives on stderr; a
# caller that treats native stderr as fatal fails here before the exit code is read.
if ($env:FAKE_SSH_STDERR) { [Console]::Error.WriteLine($env:FAKE_SSH_STDERR) }
if ($env:FAKE_SSH_LOG) { Add-Content -Path $env:FAKE_SSH_LOG -Value $cmdText }
if ($env:FAKE_SSH_ARGV_LOG) { Add-Content -Path $env:FAKE_SSH_ARGV_LOG -Value ($args -join ' ') }

if ($cmdText -match 'checkpoint show') {
    if ($env:FAKE_SHOW_EXIT) { exit ([int]$env:FAKE_SHOW_EXIT) }
    if ($env:FAKE_SHOW_JSON) {
        Write-Output $env:FAKE_SHOW_JSON
    } else {
        Write-Output '{"name":"x","format_version":1}'
    }
    exit 0
}
if ($cmdText -match 'test -d') {
    # Defaults to "not found" (exit 1): most tests push a fresh name with no prior remote
    # checkpoint and should not need to opt into that explicitly. Only the
    # already-exists-on-the-NAS tests set this to 0.
    if ($env:FAKE_REMOTE_EXISTS_EXIT) { exit ([int]$env:FAKE_REMOTE_EXISTS_EXIT) }
    exit 1
}
if ($cmdText -match 'mkdir -p') {
    if ($env:FAKE_MKDIR_EXIT) { exit ([int]$env:FAKE_MKDIR_EXIT) }
    exit 0
}
if ($cmdText -match 'sha256sum') {
    $hash = "0000000000000000000000000000000000000000000000000000000000000000"
    if ($env:FAKE_REMOTE_SHA256) { $hash = $env:FAKE_REMOTE_SHA256 }
    Write-Output "$hash  db.sqlite"
    exit 0
}
if ($cmdText -match 'checkpoint enable') {
    if ($env:FAKE_ENABLE_EXIT) { exit ([int]$env:FAKE_ENABLE_EXIT) }
    exit 0
}
if ($cmdText -match ' stop app') {
    if ($env:FAKE_STOP_EXIT) { exit ([int]$env:FAKE_STOP_EXIT) }
    exit 0
}
if ($cmdText -match 'run --rm') {
    if ($env:FAKE_RESTORE_EXIT) { exit ([int]$env:FAKE_RESTORE_EXIT) }
    exit 0
}
if ($cmdText -match ' start app') {
    if ($env:FAKE_START_EXIT) { exit ([int]$env:FAKE_START_EXIT) }
    exit 0
}
if ($cmdText -match 'api/health') {
    if ($env:FAKE_HEALTH_EXIT) { exit ([int]$env:FAKE_HEALTH_EXIT) }
    # Fail the first N probes, then answer -- the "uvicorn has not bound the port yet" shape
    # the restore path must poll through. The count comes from the call log this shim has
    # already written, so no extra state file is needed.
    if ($env:FAKE_HEALTH_FAIL_FIRST -and $env:FAKE_SSH_LOG) {
        $prior = @(Get-Content $env:FAKE_SSH_LOG | Where-Object { $_ -match 'api/health' }).Count
        if ($prior -le [int]$env:FAKE_HEALTH_FAIL_FIRST) {
            [Console]::Error.WriteLine("URLError: [Errno 99] Cannot assign requested address")
            exit 1
        }
    }
    if ($env:FAKE_HEALTH_JSON) {
        Write-Output $env:FAKE_HEALTH_JSON
    } else {
        Write-Output '{"status":"ok","database":{"journal_mode":"wal","schema_revision":"abc123"}}'
    }
    exit 0
}
exit 0
"""

# --- fake scp -------------------------------------------------------------------------------
#
# push's sources are local files scp'd to a remote-style destination -- nothing needs to
# materialize anywhere, the shim only has to log the call and exit 0. pull's sources are
# remote-style and its destination is a real local directory: to let the script's own
# post-pull steps (reading meta.json, hashing db.sqlite, invoking `checkpoint show`) run
# against real content, the shim writes FAKE_PULL_DB_CONTENT / FAKE_PULL_META_JSON into the
# destination directory when the destination is local -- standing in for what a real transfer
# from the NAS would have deposited there.

_FAKE_SCP_PS1 = r"""
$allArgs = $args
if ($env:FAKE_SCP_LOG) { Add-Content -Path $env:FAKE_SCP_LOG -Value ($allArgs -join ' ') }
if ($env:FAKE_SCP_EXIT) { exit ([int]$env:FAKE_SCP_EXIT) }

$dest = $allArgs[$allArgs.Count - 1]
if (($dest -notmatch '@') -and (Test-Path $dest -PathType Container)) {
    # -Encoding ascii, not utf8: Windows PowerShell 5.1's `-Encoding utf8` prepends a 3-byte
    # BOM, which would silently shift every byte the test's plain-ASCII fixture content hashes
    # against (Python's `hashlib.sha256(content.encode("utf-8"))` has no BOM), turning every
    # digest-match test into a spurious mismatch. All fixture content in this file is ASCII.
    if ($env:FAKE_PULL_DB_CONTENT) {
        Set-Content -LiteralPath (Join-Path $dest 'db.sqlite') -Value $env:FAKE_PULL_DB_CONTENT `
            -NoNewline -Encoding ascii
    }
    if ($env:FAKE_PULL_META_JSON) {
        Set-Content -LiteralPath (Join-Path $dest 'meta.json') -Value $env:FAKE_PULL_META_JSON `
            -NoNewline -Encoding ascii
    }
}
exit 0
"""

# --- fake uv --------------------------------------------------------------------------------
#
# Stands in for the real `uv run python -m evertold.checkpoint show` pull uses to verify the
# transfer landed somewhere the local checkpoint module can read. The script never parses this
# call's stdout (the digest check afterward reads meta.json directly), only its exit code -- so
# the shim's only real job is recording whether EVERTOLD_CHECKPOINT_DIR/EVERTOLD_DATA_DIR were
# present in its own environment, which is exactly what a dotenv-only override never becomes
# (see test_pull_dotenv_only_override_is_not_propagated_to_the_verification_subprocess).

_FAKE_UV_PS1 = r"""
$allArgs = $args
if ($env:FAKE_UV_LOG) { Add-Content -Path $env:FAKE_UV_LOG -Value ($allArgs -join ' ') }
if ($env:FAKE_UV_ENV_LOG) {
    $ckpt = "$env:EVERTOLD_CHECKPOINT_DIR"
    $data = "$env:EVERTOLD_DATA_DIR"
    Add-Content -Path $env:FAKE_UV_ENV_LOG -Value "CKPT=[$ckpt] DATA=[$data]"
}
if ($env:FAKE_UV_EXIT) { exit ([int]$env:FAKE_UV_EXIT) }
exit 0
"""

_CMD_SHIM_TEMPLATE = (
    '@echo off\r\npowershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0{}" %*\r\n'
)


@pytest.fixture(scope="module")
def fake_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A directory with fake `ssh`, `scp`, and `uv` resolvable on PATH ahead of the real
    ones. Module-scoped like nas-deploy's `fake_ssh_bin`: behavior is entirely env-var driven
    per test, so the files themselves never change between tests."""
    bin_dir = tmp_path_factory.mktemp("fake-nas-ckpt-bin")
    (bin_dir / "fake-ssh.ps1").write_text(_FAKE_SSH_PS1, encoding="utf-8")
    (bin_dir / "ssh.cmd").write_text(_CMD_SHIM_TEMPLATE.format("fake-ssh.ps1"), encoding="utf-8")
    (bin_dir / "fake-scp.ps1").write_text(_FAKE_SCP_PS1, encoding="utf-8")
    (bin_dir / "scp.cmd").write_text(_CMD_SHIM_TEMPLATE.format("fake-scp.ps1"), encoding="utf-8")
    (bin_dir / "fake-uv.ps1").write_text(_FAKE_UV_PS1, encoding="utf-8")
    (bin_dir / "uv.cmd").write_text(_CMD_SHIM_TEMPLATE.format("fake-uv.ps1"), encoding="utf-8")
    return bin_dir


@pytest.fixture
def scratch_repo(tmp_path: Path) -> Path:
    """A throwaway `<tmp>/` standing in for the repo root: `scripts/nas-checkpoint.ps1` is a
    real copy of the file under test, so `$RepoRoot` (`Split-Path -Parent $PSScriptRoot`)
    resolves here instead of to the real repo -- every path the script reads or writes
    (`.env`, `backend/data/checkpoints`) stays inside `tmp_path`."""
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    shutil.copy2(_NAS_CHECKPOINT_SRC, scripts_dir / "nas-checkpoint.ps1")
    shutil.copytree(_NAS_CHECKPOINT_SRC.parent / "lib", scripts_dir / "lib")
    return tmp_path


def _run_nas_checkpoint(
    args: list[str],
    repo_root: Path,
    fake_bin: Path,
    *,
    env_overrides: dict[str, str] | None = None,
    fake_env: dict[str, str | None] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PATH"] = f"{fake_bin}{os.pathsep}{env.get('PATH', '')}"
    # A dev box that already has these exported would make the "no propagation" boundary
    # untestable and could leak a real checkpoint dir into an assertion -- always start clean.
    for key in ("EVERTOLD_CHECKPOINT_DIR", "EVERTOLD_DATA_DIR"):
        env.pop(key, None)
    # Connection settings: start from a known host/user so tests are independent of the dev
    # box's exports; fake_env can override or remove them (None).
    for key in ("EVERTOLD_NAS_HOST", "EVERTOLD_NAS_USER", "EVERTOLD_NAS_PORT"):
        env.pop(key, None)
    env["EVERTOLD_NAS_HOST"] = "nas.test"
    env["EVERTOLD_NAS_USER"] = "tester"
    # restore polls /api/health for 2 minutes by default (see Wait-AppHealth); a failure-path
    # test would otherwise spend that whole budget sleeping and blow the subprocess timeout
    # below. Individual tests override these when the poll cadence is what they assert on.
    env["EVERTOLD_NAS_HEALTH_ATTEMPTS"] = "3"
    env["EVERTOLD_NAS_HEALTH_DELAY"] = "0"
    for key, value in (fake_env or {}).items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    if env_overrides:
        env.update(env_overrides)

    return subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(repo_root / "scripts" / "nas-checkpoint.ps1"),
            *args,
        ],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        stdin=subprocess.DEVNULL,
    )


def _log_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


_WHITESPACE_RE = re.compile(r"\s+")


def _squash(text: str) -> str:
    """PowerShell wraps a `throw`'s captured error text to a fixed host width when stdout/
    stderr are redirected (no real console) -- a long temp path (pytest's nested `tmp_path`
    routinely exceeds it) can end up with a literal newline and leading spaces spliced into
    the middle of the path itself. Assertions on substrings of `result.stderr`/`result.stdout`
    compare with all whitespace collapsed out of both sides so a mid-string wrap can never
    turn a real match into a spurious failure."""
    return _WHITESPACE_RE.sub("", text)


# --- argument validation: no network reached ------------------------------------------------


@pytest.mark.parametrize("action", ["save", "restore", "delete", "push", "pull"])
def test_name_required_for_actions_that_need_it(
    action: str, scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    ssh_log = tmp_path / "ssh.log"
    result = _run_nas_checkpoint(
        ["-Action", action],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_SSH_LOG": str(ssh_log)},
    )
    assert result.returncode != 0
    assert "-Name is required" in result.stderr
    assert not _log_lines(ssh_log), "no remote command should run before argument validation"


def test_nas_checkpoint_survives_ssh_stderr_warnings(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    ssh_log = tmp_path / "ssh.log"
    result = _run_nas_checkpoint(
        ["-Action", "list"],
        scratch_repo,
        fake_bin,
        fake_env={
            "FAKE_SSH_LOG": str(ssh_log),
            "FAKE_SSH_STDERR": "** WARNING: not using a post-quantum key exchange algorithm.",
        },
    )
    assert result.returncode == 0, result.stderr
    assert "NativeCommandError" not in result.stderr
    assert any("checkpoint list" in line for line in _log_lines(ssh_log))


def test_list_does_not_require_name(scratch_repo: Path, fake_bin: Path, tmp_path: Path) -> None:
    ssh_log = tmp_path / "ssh.log"
    result = _run_nas_checkpoint(
        ["-Action", "list"], scratch_repo, fake_bin, fake_env={"FAKE_SSH_LOG": str(ssh_log)}
    )
    assert result.returncode == 0, result.stderr
    assert any("checkpoint list" in line for line in _log_lines(ssh_log))


def test_enable_without_force_throws_and_touches_no_network(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    ssh_log = tmp_path / "ssh.log"
    result = _run_nas_checkpoint(
        ["-Action", "enable"], scratch_repo, fake_bin, fake_env={"FAKE_SSH_LOG": str(ssh_log)}
    )
    assert result.returncode != 0
    assert "Re-run with -Force" in result.stderr
    assert not _log_lines(ssh_log)


def test_enable_with_force_reaches_the_remote(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    ssh_log = tmp_path / "ssh.log"
    result = _run_nas_checkpoint(
        ["-Action", "enable", "-Force"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_SSH_LOG": str(ssh_log)},
    )
    assert result.returncode == 0, result.stderr
    assert any("checkpoint enable" in line for line in _log_lines(ssh_log))


# --- Get-LocalDataOverride: env var / dotenv / POSIX-absolute-guard boundaries --------------
#
# Exercised through `push`'s "No local checkpoint '<name>' at <path>" error, which is thrown
# before any network call and echoes the exact `$localDir` the override logic resolved -- no
# fake ssh/scp needed for any of these.


def test_push_missing_local_checkpoint_uses_default_path_when_no_override(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    ssh_log = tmp_path / "ssh.log"
    scp_log = tmp_path / "scp.log"
    result = _run_nas_checkpoint(
        ["-Action", "push", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_SSH_LOG": str(ssh_log), "FAKE_SCP_LOG": str(scp_log)},
    )
    assert result.returncode != 0
    expected = str(scratch_repo / "backend" / "data" / "checkpoints" / "foo")
    assert _squash(expected) in _squash(result.stderr)
    assert not _log_lines(ssh_log)
    assert not _log_lines(scp_log)


def test_push_missing_local_checkpoint_env_var_override_wins(
    scratch_repo: Path, fake_bin: Path
) -> None:
    custom = scratch_repo / "custom-ckpts"
    result = _run_nas_checkpoint(
        ["-Action", "push", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        env_overrides={"EVERTOLD_CHECKPOINT_DIR": str(custom)},
    )
    assert result.returncode != 0
    assert _squash(str(custom / "foo")) in _squash(result.stderr)


def test_push_missing_local_checkpoint_data_dir_override_joins_checkpoints_subdir(
    scratch_repo: Path, fake_bin: Path
) -> None:
    custom_data = scratch_repo / "custom-data"
    result = _run_nas_checkpoint(
        ["-Action", "push", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        env_overrides={"EVERTOLD_DATA_DIR": str(custom_data)},
    )
    assert result.returncode != 0
    assert _squash(str(custom_data / "checkpoints" / "foo")) in _squash(result.stderr)


def test_push_missing_local_checkpoint_checkpoint_dir_beats_data_dir(
    scratch_repo: Path, fake_bin: Path
) -> None:
    ckpt_dir = scratch_repo / "ckpt-wins"
    data_dir = scratch_repo / "data-loses"
    result = _run_nas_checkpoint(
        ["-Action", "push", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        env_overrides={
            "EVERTOLD_CHECKPOINT_DIR": str(ckpt_dir),
            "EVERTOLD_DATA_DIR": str(data_dir),
        },
    )
    assert result.returncode != 0
    assert _squash(str(ckpt_dir / "foo")) in _squash(result.stderr)
    assert _squash(str(data_dir)) not in _squash(result.stderr)


def test_push_dotenv_posix_absolute_value_is_ignored_falls_back_to_default(
    scratch_repo: Path, fake_bin: Path
) -> None:
    """The `.env` this script reads is the same file `sync-env-to-nas.ps1` ships to the NAS,
    whose default `EVERTOLD_DATA_DIR=/data` is the *container's* mount path. A POSIX-absolute
    dotenv value must be treated as unset, not resolved into a literal `/data/checkpoints`
    that can never exist on a Windows dev box."""
    (scratch_repo / ".env").write_text("EVERTOLD_DATA_DIR=/data\n", encoding="utf-8")
    result = _run_nas_checkpoint(["-Action", "push", "-Name", "foo"], scratch_repo, fake_bin)
    assert result.returncode != 0
    expected = str(scratch_repo / "backend" / "data" / "checkpoints" / "foo")
    assert _squash(expected) in _squash(result.stderr)
    assert "/data/checkpoints" not in _squash(result.stderr)


def test_push_dotenv_windows_absolute_value_is_honored(scratch_repo: Path, fake_bin: Path) -> None:
    custom = scratch_repo / "dotenv-ckpts"
    (scratch_repo / ".env").write_text(f"EVERTOLD_CHECKPOINT_DIR={custom}\n", encoding="utf-8")
    result = _run_nas_checkpoint(["-Action", "push", "-Name", "foo"], scratch_repo, fake_bin)
    assert result.returncode != 0
    assert _squash(str(custom / "foo")) in _squash(result.stderr)


def test_push_real_env_var_takes_precedence_over_dotenv(scratch_repo: Path, fake_bin: Path) -> None:
    dotenv_dir = scratch_repo / "from-dotenv"
    real_dir = scratch_repo / "from-real-env"
    (scratch_repo / ".env").write_text(f"EVERTOLD_CHECKPOINT_DIR={dotenv_dir}\n", encoding="utf-8")
    result = _run_nas_checkpoint(
        ["-Action", "push", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        env_overrides={"EVERTOLD_CHECKPOINT_DIR": str(real_dir)},
    )
    assert result.returncode != 0
    assert _squash(str(real_dir / "foo")) in _squash(result.stderr)
    assert _squash(str(dotenv_dir)) not in _squash(result.stderr)


# --- push: digest verification --------------------------------------------------------------


def _write_local_checkpoint(root: Path, name: str, content: bytes) -> Path:
    ckpt_dir = root / "backend" / "data" / "checkpoints" / name
    ckpt_dir.mkdir(parents=True)
    (ckpt_dir / "db.sqlite").write_bytes(content)
    (ckpt_dir / "meta.json").write_text("{}", encoding="utf-8")
    return ckpt_dir


def test_push_digest_match_reports_ok_and_verifies_readback(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    content = b"checkpoint bytes for push digest match"
    _write_local_checkpoint(scratch_repo, "foo", content)
    digest = hashlib.sha256(content).hexdigest()
    ssh_log = tmp_path / "ssh.log"

    result = _run_nas_checkpoint(
        ["-Action", "push", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_REMOTE_SHA256": digest, "FAKE_SSH_LOG": str(ssh_log)},
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "digest verified" in result.stdout
    calls = _log_lines(ssh_log)
    assert any("mkdir -p" in c for c in calls)
    assert any("checkpoint show foo" in c for c in calls)
    assert any("sha256sum" in c for c in calls)


def test_push_digest_mismatch_throws(scratch_repo: Path, fake_bin: Path) -> None:
    content = b"checkpoint bytes for push digest mismatch"
    _write_local_checkpoint(scratch_repo, "foo", content)
    wrong_digest = "f" * 64

    result = _run_nas_checkpoint(
        ["-Action", "push", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_REMOTE_SHA256": wrong_digest},
    )

    assert result.returncode != 0
    assert "Digest mismatch after push" in result.stderr


def test_push_readback_failure_after_scp_throws(scratch_repo: Path, fake_bin: Path) -> None:
    _write_local_checkpoint(scratch_repo, "foo", b"content")
    result = _run_nas_checkpoint(
        ["-Action", "push", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_SHOW_EXIT": "1"},
    )
    assert result.returncode != 0
    assert "could not read it back" in result.stderr


def test_push_sha256_compare_is_case_insensitive(scratch_repo: Path, fake_bin: Path) -> None:
    """`Get-FileHash` returns uppercase hex; a real remote `sha256sum` prints lowercase. Both
    sides call `.ToLowerInvariant()`, so an uppercase remote digest (e.g. a future change to
    the remote hashing tool) must still compare equal, not spuriously mismatch."""
    content = b"case insensitive digest content"
    _write_local_checkpoint(scratch_repo, "foo", content)
    uppercase_digest = hashlib.sha256(content).hexdigest().upper()

    result = _run_nas_checkpoint(
        ["-Action", "push", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_REMOTE_SHA256": uppercase_digest},
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "digest verified" in result.stdout


def test_push_existing_remote_checkpoint_without_overwrite_throws(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    """Fixed bug: unlike `pull` (which refuses to clobber an existing *local* checkpoint
    without `-Overwrite`) and unlike the checkpoint module's own `save` (which raises
    CheckpointExistsError unless `--overwrite` is passed), `push` used to scp straight over
    an existing NAS checkpoint of the same name with no guard at all. It now probes
    `test -d` on the remote checkpoint directory before touching anything and refuses
    unless `-Overwrite` is passed -- mirroring `pull`'s local guard."""
    content = b"content that must not silently clobber an existing remote checkpoint"
    _write_local_checkpoint(scratch_repo, "foo", content)
    ssh_log = tmp_path / "ssh.log"
    scp_log = tmp_path / "scp.log"

    result = _run_nas_checkpoint(
        ["-Action", "push", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        fake_env={
            "FAKE_REMOTE_EXISTS_EXIT": "0",
            "FAKE_SSH_LOG": str(ssh_log),
            "FAKE_SCP_LOG": str(scp_log),
        },
    )

    assert result.returncode != 0
    assert "-Overwrite to replace it" in result.stderr
    assert not _log_lines(scp_log), "must never scp when the remote existence probe found one"
    calls = _log_lines(ssh_log)
    assert not any("mkdir -p" in c for c in calls), "must abort before creating the remote dir"


def test_push_existing_remote_checkpoint_with_overwrite_proceeds(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    content = b"content that intentionally replaces an existing remote checkpoint"
    _write_local_checkpoint(scratch_repo, "foo", content)
    digest = hashlib.sha256(content).hexdigest()
    ssh_log = tmp_path / "ssh.log"

    result = _run_nas_checkpoint(
        ["-Action", "push", "-Name", "foo", "-Overwrite"],
        scratch_repo,
        fake_bin,
        fake_env={
            "FAKE_REMOTE_EXISTS_EXIT": "0",
            "FAKE_REMOTE_SHA256": digest,
            "FAKE_SSH_LOG": str(ssh_log),
        },
    )

    assert result.returncode == 0, result.stdout + result.stderr
    calls = _log_lines(ssh_log)
    assert any("mkdir -p" in c for c in calls)


def test_push_fresh_name_needs_no_overwrite_flag(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    """The existence probe defaults to "not found" in this test's fake shim, matching the
    common case: pushing a name that has never been on the NAS before must not require
    `-Overwrite`."""
    content = b"first push of this name"
    _write_local_checkpoint(scratch_repo, "foo", content)
    digest = hashlib.sha256(content).hexdigest()
    ssh_log = tmp_path / "ssh.log"

    result = _run_nas_checkpoint(
        ["-Action", "push", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_REMOTE_SHA256": digest, "FAKE_SSH_LOG": str(ssh_log)},
    )

    assert result.returncode == 0, result.stdout + result.stderr
    calls = _log_lines(ssh_log)
    exists_index = next(i for i, c in enumerate(calls) if "test -d" in c)
    mkdir_index = next(i for i, c in enumerate(calls) if "mkdir -p" in c)
    assert exists_index < mkdir_index, "the existence probe must run before mkdir/scp"


# --- pull: overwrite-aside and digest verification -------------------------------------------


def _valid_meta_json(sha256: str) -> str:
    return (
        '{"name":"foo","format_version":1,"created_at":"2026-01-01T00:00:00+00:00",'
        f'"schema_revision":null,"sha256":"{sha256}","db_bytes":1,"counts":{{}},'
        '"note":null,"source_host":null,"git_commit":null}'
    )


def test_pull_remote_checkpoint_not_found_aborts_before_any_local_change(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    scp_log = tmp_path / "scp.log"
    result = _run_nas_checkpoint(
        ["-Action", "pull", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_SHOW_EXIT": "1", "FAKE_SCP_LOG": str(scp_log)},
    )
    assert result.returncode != 0
    assert "No checkpoint named 'foo' on the NAS" in result.stderr
    assert not _log_lines(scp_log)
    local_dir = scratch_repo / "backend" / "data" / "checkpoints" / "foo"
    assert not local_dir.exists()


def test_pull_existing_local_checkpoint_without_overwrite_throws(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    _write_local_checkpoint(scratch_repo, "foo", b"pre-existing local content")
    scp_log = tmp_path / "scp.log"

    result = _run_nas_checkpoint(
        ["-Action", "pull", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_SCP_LOG": str(scp_log)},
    )

    assert result.returncode != 0
    assert "-Overwrite to replace it" in result.stderr
    assert not _log_lines(scp_log)


def test_pull_success_verifies_digest_and_reports_ok(scratch_repo: Path, fake_bin: Path) -> None:
    content = "fresh pulled bytes"
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()

    result = _run_nas_checkpoint(
        ["-Action", "pull", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        fake_env={
            "FAKE_PULL_DB_CONTENT": content,
            "FAKE_PULL_META_JSON": _valid_meta_json(digest),
            "FAKE_UV_EXIT": "0",
        },
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "digest verified" in result.stdout
    local_db = scratch_repo / "backend" / "data" / "checkpoints" / "foo" / "db.sqlite"
    assert local_db.read_text(encoding="utf-8") == content


def test_pull_digest_mismatch_throws(scratch_repo: Path, fake_bin: Path) -> None:
    content = "bytes that will not match the recorded digest"
    wrong_digest = "e" * 64

    result = _run_nas_checkpoint(
        ["-Action", "pull", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        fake_env={
            "FAKE_PULL_DB_CONTENT": content,
            "FAKE_PULL_META_JSON": _valid_meta_json(wrong_digest),
            "FAKE_UV_EXIT": "0",
        },
    )

    assert result.returncode != 0
    assert "Digest mismatch after pull" in result.stderr


def test_pull_overwrite_moves_existing_local_checkpoint_aside(
    scratch_repo: Path, fake_bin: Path
) -> None:
    _write_local_checkpoint(scratch_repo, "foo", b"old content to be moved aside")
    new_content = "brand new pulled content"
    digest = hashlib.sha256(new_content.encode("utf-8")).hexdigest()

    result = _run_nas_checkpoint(
        ["-Action", "pull", "-Name", "foo", "-Overwrite"],
        scratch_repo,
        fake_bin,
        fake_env={
            "FAKE_PULL_DB_CONTENT": new_content,
            "FAKE_PULL_META_JSON": _valid_meta_json(digest),
            "FAKE_UV_EXIT": "0",
        },
    )

    assert result.returncode == 0, result.stdout + result.stderr
    checkpoints_dir = scratch_repo / "backend" / "data" / "checkpoints"
    replaced = [p for p in checkpoints_dir.iterdir() if p.name.startswith("_replaced-foo-")]
    assert len(replaced) == 1, f"expected exactly one moved-aside dir, got {replaced}"
    assert (replaced[0] / "db.sqlite").read_bytes() == b"old content to be moved aside"
    new_db = checkpoints_dir / "foo" / "db.sqlite"
    assert new_db.read_text(encoding="utf-8") == new_content


def test_pull_local_verification_failure_throws(scratch_repo: Path, fake_bin: Path) -> None:
    """`uv run ... checkpoint show` failing after a real transfer (e.g. corrupt metadata) must
    still be treated as a pull failure, not silently swallowed."""
    content = "content"
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()

    result = _run_nas_checkpoint(
        ["-Action", "pull", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        fake_env={
            "FAKE_PULL_DB_CONTENT": content,
            "FAKE_PULL_META_JSON": _valid_meta_json(digest),
            "FAKE_UV_EXIT": "1",
        },
    )

    assert result.returncode != 0
    assert "checkpoint show foo' failed after pull" in result.stderr


def test_pull_dotenv_only_override_is_propagated_to_the_verification_subprocess(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    """Fixed bug: `Get-LocalDataOverride` resolves `$LocalCheckpoints` from the repo-root
    `.env` when no real environment variable is set, and the script uses that resolved path
    for its own scp destination -- but it used to never export
    `$env:EVERTOLD_CHECKPOINT_DIR` before invoking `uv run python -m evertold.checkpoint show
    $Name`. `evertold.config.Settings` has no `env_file` configured (confirmed by reading
    backend/src/evertold/config.py), so that subprocess resolved `checkpoint_root()` from its
    own inherited environment only -- which, with a dotenv-only override, never contained the
    key, so verification looked in the *default* directory while the pulled file sat
    elsewhere. The script now sets `$env:EVERTOLD_CHECKPOINT_DIR = $LocalCheckpoints`
    immediately before the `uv run` call, so the child process always resolves the exact same
    directory the script itself just resolved, regardless of which override source produced
    it. This test proves the propagation: the fake `uv` records its own environment, and the
    override key must be present and equal to the dotenv-resolved directory."""
    custom = scratch_repo / "dotenv-only-ckpts"
    (scratch_repo / ".env").write_text(f"EVERTOLD_CHECKPOINT_DIR={custom}\n", encoding="utf-8")
    content = "dotenv override content"
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    uv_env_log = tmp_path / "uv-env.log"

    result = _run_nas_checkpoint(
        ["-Action", "pull", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        fake_env={
            "FAKE_PULL_DB_CONTENT": content,
            "FAKE_PULL_META_JSON": _valid_meta_json(digest),
            "FAKE_UV_EXIT": "0",
            "FAKE_UV_ENV_LOG": str(uv_env_log),
        },
    )

    assert result.returncode == 0, result.stdout + result.stderr
    # The script's own file operation landed the pull in the dotenv-configured directory, not
    # the default -- proving $LocalCheckpoints really did pick up the override.
    assert (custom / "foo" / "db.sqlite").read_text(encoding="utf-8") == content
    # ...and the verification subprocess now sees the same directory.
    env_log_lines = _log_lines(uv_env_log)
    assert env_log_lines == [f"CKPT=[{custom}] DATA=[]"], (
        f"expected the override to reach the verification subprocess's environment, "
        f"got: {env_log_lines}"
    )


# --- restore: confirm / -Force / try-finally interaction ------------------------------------


def test_restore_nonexistent_checkpoint_aborts_before_stopping_the_app(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    ssh_log = tmp_path / "ssh.log"
    result = _run_nas_checkpoint(
        ["-Action", "restore", "-Name", "foo", "-Force"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_SHOW_EXIT": "1", "FAKE_SSH_LOG": str(ssh_log)},
    )
    assert result.returncode != 0
    assert "refusing to stop the app for a typo" in result.stderr
    calls = _log_lines(ssh_log)
    assert not any(" stop app" in c for c in calls)
    assert not any(" start app" in c for c in calls)


def test_restore_without_force_refuses_via_confirmation_never_touches_the_app(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    """Run non-interactively (stdin is the null device -- see `_run_nas_checkpoint`), so
    `Read-Host` reads EOF immediately and can never match the typed-name confirmation. The
    safety property under test is that an unattended/scripted invocation without `-Force` can
    never proceed to stop the app, not the exact wording of whatever error EOF produces."""
    ssh_log = tmp_path / "ssh.log"
    result = _run_nas_checkpoint(
        ["-Action", "restore", "-Name", "foo"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_SSH_LOG": str(ssh_log)},
    )
    assert result.returncode != 0
    calls = _log_lines(ssh_log)
    assert not any(" stop app" in c for c in calls)
    assert not any(" start app" in c for c in calls)


def test_restore_with_force_runs_stop_then_restore_then_start_in_order(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    ssh_log = tmp_path / "ssh.log"
    result = _run_nas_checkpoint(
        ["-Action", "restore", "-Name", "foo", "-Force"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_SSH_LOG": str(ssh_log)},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    calls = _log_lines(ssh_log)
    stop_i = next(i for i, c in enumerate(calls) if " stop app" in c)
    restore_i = next(i for i, c in enumerate(calls) if "run --rm" in c)
    start_i = next(i for i, c in enumerate(calls) if " start app" in c)
    assert stop_i < restore_i < start_i, f"expected stop -> restore -> start order, got: {calls}"


def test_restore_failure_still_restarts_the_app_via_finally(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    """The actual fix the handoff calls out: a failed restore must never leave the family's
    instance down. `start app` must run even though the restore command itself failed, and the
    overall exit code must still reflect the restore failure, not a false success."""
    ssh_log = tmp_path / "ssh.log"
    result = _run_nas_checkpoint(
        ["-Action", "restore", "-Name", "foo", "-Force"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_RESTORE_EXIT": "1", "FAKE_SSH_LOG": str(ssh_log)},
    )
    assert result.returncode != 0
    calls = _log_lines(ssh_log)
    assert any(" start app" in c for c in calls), (
        f"the app must be restarted even when the restore itself fails, got: {calls}"
    )


def test_restore_failure_and_health_probe_failure_the_restore_error_still_wins(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    """The health probe inside `finally` is wrapped in its own try/catch specifically so a
    health-probe failure never masks a real restore failure. Both failing at once must still
    exit non-zero for the restore's own reason, and the app must still have been restarted."""
    ssh_log = tmp_path / "ssh.log"
    result = _run_nas_checkpoint(
        ["-Action", "restore", "-Name", "foo", "-Force"],
        scratch_repo,
        fake_bin,
        fake_env={
            "FAKE_RESTORE_EXIT": "1",
            "FAKE_HEALTH_EXIT": "1",
            "FAKE_SSH_LOG": str(ssh_log),
        },
    )
    assert result.returncode != 0
    calls = _log_lines(ssh_log)
    assert any(" start app" in c for c in calls)
    assert any("api/health" in c for c in calls)


def test_restore_health_check_prints_journal_mode_and_schema_revision(
    scratch_repo: Path, fake_bin: Path
) -> None:
    result = _run_nas_checkpoint(
        ["-Action", "restore", "-Name", "foo", "-Force"],
        scratch_repo,
        fake_bin,
        fake_env={
            "FAKE_HEALTH_JSON": (
                '{"status":"ok","database":{"journal_mode":"wal","schema_revision":"f1d74718b35f"}}'
            )
        },
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "journal_mode:    wal" in result.stdout
    assert "schema_revision: f1d74718b35f" in result.stdout


def test_restore_polls_health_until_the_app_is_listening(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    """`compose start app` returns when the container process exists, not when uvicorn has
    bound the port -- the entrypoint still runs the migration gate first. A single probe fired
    the instant `start` returns therefore reports a perfectly good restore as a failure. The
    first two probes here fail exactly the way a not-yet-listening app does; the restore must
    keep polling and end green."""
    ssh_log = tmp_path / "ssh.log"
    result = _run_nas_checkpoint(
        ["-Action", "restore", "-Name", "foo", "-Force"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_HEALTH_FAIL_FIRST": "2", "FAKE_SSH_LOG": str(ssh_log)},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    probes = [c for c in _log_lines(ssh_log) if "api/health" in c]
    assert len(probes) == 3, f"expected the probe to be retried, got {len(probes)}: {probes}"
    assert "journal_mode:    wal" in result.stdout


def test_restore_exits_non_zero_when_health_never_confirms(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    """A restore whose outcome cannot be confirmed is a failure, not a warning: the restored
    state has not been shown to serve. Reporting exit 0 with a warning is the same
    "unconfirmed reads as success" trap nas-deploy.ps1 fails closed on for an unreadable
    deploy-status.json. The app must still be running afterwards."""
    ssh_log = tmp_path / "ssh.log"
    result = _run_nas_checkpoint(
        ["-Action", "restore", "-Name", "foo", "-Force"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_HEALTH_EXIT": "1", "FAKE_SSH_LOG": str(ssh_log)},
    )
    assert result.returncode != 0, result.stdout + result.stderr
    calls = _log_lines(ssh_log)
    assert any(" start app" in c for c in calls), "the app must be restarted regardless"
    assert "could not be verified" in result.stdout


def test_restore_health_probe_targets_the_loopback_address(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    """`localhost` resolves ::1 first and the container has no IPv6 address, so urllib's
    `create_connection` re-raises the *first* attempt's error: every probe failure reads as
    `[Errno 99] Cannot assign requested address` for an address uvicorn never binds
    (entrypoint.sh binds 0.0.0.0). Probing 127.0.0.1 makes a failure name its real cause."""
    ssh_log = tmp_path / "ssh.log"
    _run_nas_checkpoint(
        ["-Action", "restore", "-Name", "foo", "-Force"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_SSH_LOG": str(ssh_log)},
    )
    probes = [c for c in _log_lines(ssh_log) if "api/health" in c]
    assert probes, "the restore path made no health probe at all"
    for probe in probes:
        assert "http://127.0.0.1:8000/api/health" in probe, probe


# --- connection settings: precedence is process env -> .env -> default/error ----------------


@pytest.mark.parametrize("key", ["EVERTOLD_NAS_HOST", "EVERTOLD_NAS_USER"])
def test_missing_required_connection_setting_fails_with_key_name(
    key: str, scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    ssh_log = tmp_path / "ssh.log"
    result = _run_nas_checkpoint(
        ["-Action", "list"],
        scratch_repo,
        fake_bin,
        fake_env={key: None, "FAKE_SSH_LOG": str(ssh_log)},
    )
    assert result.returncode != 0
    assert key in result.stderr
    assert not _log_lines(ssh_log)


def test_nas_host_falls_back_to_dotenv(scratch_repo: Path, fake_bin: Path, tmp_path: Path) -> None:
    (scratch_repo / ".env").write_text("EVERTOLD_NAS_HOST=from-dotenv.test\n", encoding="utf-8")
    argv_log = tmp_path / "argv.log"
    result = _run_nas_checkpoint(
        ["-Action", "list"],
        scratch_repo,
        fake_bin,
        fake_env={"EVERTOLD_NAS_HOST": None, "FAKE_SSH_ARGV_LOG": str(argv_log)},
    )
    assert result.returncode == 0, result.stderr
    assert "tester@from-dotenv.test" in "\n".join(_log_lines(argv_log))


def test_process_env_beats_dotenv(scratch_repo: Path, fake_bin: Path, tmp_path: Path) -> None:
    (scratch_repo / ".env").write_text("EVERTOLD_NAS_HOST=from-dotenv.test\n", encoding="utf-8")
    argv_log = tmp_path / "argv.log"
    result = _run_nas_checkpoint(
        ["-Action", "list"],
        scratch_repo,
        fake_bin,
        fake_env={"EVERTOLD_NAS_HOST": "from-env.test", "FAKE_SSH_ARGV_LOG": str(argv_log)},
    )
    assert result.returncode == 0, result.stderr
    argv = "\n".join(_log_lines(argv_log))
    assert "@from-env.test" in argv
    assert "from-dotenv.test" not in argv


def test_port_defaults_to_22(scratch_repo: Path, fake_bin: Path, tmp_path: Path) -> None:
    argv_log = tmp_path / "argv.log"
    result = _run_nas_checkpoint(
        ["-Action", "list"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_SSH_ARGV_LOG": str(argv_log)},
    )
    assert result.returncode == 0, result.stderr
    assert "-p 22" in "\n".join(_log_lines(argv_log))


def test_blank_dotenv_host_is_treated_as_unset(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    (scratch_repo / ".env").write_text("EVERTOLD_NAS_HOST=   \n", encoding="utf-8")
    ssh_log = tmp_path / "ssh.log"
    result = _run_nas_checkpoint(
        ["-Action", "list"],
        scratch_repo,
        fake_bin,
        fake_env={"EVERTOLD_NAS_HOST": None, "FAKE_SSH_LOG": str(ssh_log)},
    )
    assert result.returncode != 0
    assert "EVERTOLD_NAS_HOST" in result.stderr
    assert not _log_lines(ssh_log)


def test_port_from_dotenv_is_used_as_integer(
    scratch_repo: Path, fake_bin: Path, tmp_path: Path
) -> None:
    (scratch_repo / ".env").write_text("EVERTOLD_NAS_PORT=2222\n", encoding="utf-8")
    argv_log = tmp_path / "argv.log"
    result = _run_nas_checkpoint(
        ["-Action", "list"],
        scratch_repo,
        fake_bin,
        fake_env={"FAKE_SSH_ARGV_LOG": str(argv_log)},
    )
    assert result.returncode == 0, result.stderr
    assert "-p 2222" in "\n".join(_log_lines(argv_log))
