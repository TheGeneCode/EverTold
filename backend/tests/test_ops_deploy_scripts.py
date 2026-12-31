"""Guards for the nas-testing-checkpoints Phase 2 dev-box deploy toolkit.

`scripts/sync-env-to-nas.ps1` and `scripts/nas-deploy.ps1` run unattended, or close to
it — a syntax error is only discovered when a deploy is needed most. These tests parse
both scripts with PowerShell's own parser (no execution, no NAS connection required), and
pin the no-hardcoded-secrets and justfile-recipe invariants the plan calls out.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

# Every test in this module drives a PowerShell script through a subprocess; the subject
# is `scripts/*.ps1`, not importable Python. See pyproject.toml's `ops` marker.
pytestmark = pytest.mark.ops

_SCRIPTS = ("scripts/sync-env-to-nas.ps1", "scripts/nas-deploy.ps1", "scripts/nas-checkpoint.ps1")
# Parsed too, but outside the NAS-parameter checks: the dot-sourced library of the three
# scripts above, and the PC Transcriber installer.
_LIB_SCRIPTS = ("scripts/lib/NasConfig.ps1", "scripts/transcriber-pc.ps1")


def test_deploy_scripts_exist() -> None:
    for script in _SCRIPTS:
        assert (REPO_ROOT / script).is_file(), f"{script} does not exist"


@pytest.mark.skipif(
    shutil.which("powershell") is None,
    reason="powershell not available in this environment",
)
@pytest.mark.parametrize("script", _SCRIPTS + _LIB_SCRIPTS)
def test_deploy_scripts_parse(script: str) -> None:
    path = REPO_ROOT / script
    parser = "[System.Management.Automation.Language.Parser]"
    command = (
        f"$errs = $null; {parser}::ParseFile('{path}', [ref]$null, [ref]$errs); exit $errs.Count"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, (
        f"{script} failed to parse ({result.returncode} error(s)): {result.stdout}{result.stderr}"
    )


def test_nas_deploy_does_not_hardcode_secrets() -> None:
    """No literal credential in any script. Host and user have no default at all (see
    test_nas_scripts_have_no_literal_host_or_user_default)."""
    pattern = re.compile(r"(?i)(token|password|secret)\s*=\s*[\"'][^\"']{8,}")
    for script in _SCRIPTS:
        content = (REPO_ROOT / script).read_text(encoding="utf-8")
        for line in content.splitlines():
            assert not pattern.search(line), f"{script}: possible hardcoded secret: {line!r}"


def test_nas_scripts_have_no_literal_host_or_user_default() -> None:
    """The `$NasHost` / `$User` param lines default from the environment only: no
    `else { ... }` fallback and no quoted literal, so no private value ships in the repo."""
    for script in _SCRIPTS:
        lines = (REPO_ROOT / script).read_text(encoding="utf-8").splitlines()
        param_lines = [ln for ln in lines if re.match(r"\s*\[string\]\$(NasHost|User)\b", ln)]
        assert len(param_lines) == 2, f"{script}: expected NasHost and User param lines"
        for line in param_lines:
            assert "else {" not in line, f"{script}: literal fallback on {line!r}"
            assert '"' not in line and "'" not in line, f"{script}: quoted literal on {line!r}"


def test_justfile_exposes_nas_recipes() -> None:
    content = (REPO_ROOT / "justfile").read_text(encoding="utf-8")
    for recipe in ("nas-deploy", "nas-env", "nas-logs"):
        # Recipes take `*args`, so the definition line is `nas-deploy *args:`, not a bare
        # `nas-deploy:` — match the recipe name at line start up to its trailing colon.
        assert re.search(rf"^{re.escape(recipe)}\b.*:", content, re.MULTILINE), (
            f"justfile is missing the `{recipe}` recipe"
        )


def test_justfile_exposes_nas_ckpt_recipes() -> None:
    content = (REPO_ROOT / "justfile").read_text(encoding="utf-8")
    for recipe in ("ckpt-nas-list", "ckpt-nas-save", "ckpt-nas-restore", "ckpt-push", "ckpt-pull"):
        assert re.search(rf"^{re.escape(recipe)}\b.*:", content, re.MULTILINE), (
            f"justfile is missing the `{recipe}` recipe"
        )


# --- nas-checkpoint.ps1 content invariants ---------------------------------------------
#
# `test_deploy_scripts_parse` (parametrized over _SCRIPTS, which now includes
# scripts/nas-checkpoint.ps1) already covers "0 parse errors; skipped when powershell is
# absent" -- the plan's Phase 5 test table row for that check. These pin the invariants
# that are specific to this script's content rather than shared with the deploy scripts.

_NAS_CHECKPOINT_PATH = REPO_ROOT / "scripts" / "nas-checkpoint.ps1"


def test_nas_checkpoint_uses_explicit_compose_files() -> None:
    """Every compose invocation must name both compose files explicitly -- the same
    tunnel-only invariant phase 1 guards for nas-deploy.ps1. The command is built as
    `${DockerBin} compose ...` (DockerBin is a parameter, not a literal `docker`), so this
    matches on the word `compose` following the variable expansion rather than the literal
    string `docker compose`."""
    content = _NAS_CHECKPOINT_PATH.read_text(encoding="utf-8")
    invocations = re.findall(r"\}\s*compose\b.*", content)
    assert invocations, "expected at least one compose invocation"
    for line in invocations:
        assert "-f docker-compose.yml -f docker-compose.prod.yml" in line, (
            f"compose invocation missing the explicit -f pair: {line!r}"
        )


def test_nas_checkpoint_exec_uses_dash_T() -> None:
    content = _NAS_CHECKPOINT_PATH.read_text(encoding="utf-8")
    exec_lines = [line for line in content.splitlines() if "compose" in line and " exec " in line]
    assert exec_lines, "expected at least one compose exec invocation"
    for line in exec_lines:
        assert " -T " in line, f"a scripted ssh channel has no TTY: {line!r}"


def test_nas_checkpoint_restarts_app_in_finally() -> None:
    content = _NAS_CHECKPOINT_PATH.read_text(encoding="utf-8")
    finally_index = content.index("finally {")
    start_index = content.index("start app", finally_index)
    assert start_index > finally_index, "the app must be restarted inside a finally block"
    assert start_index - finally_index < 500, (
        "the start-app call is too far from the finally block that should contain it"
    )


def test_nas_checkpoint_has_no_crlf_dependency() -> None:
    content = _NAS_CHECKPOINT_PATH.read_text(encoding="utf-8")
    assert "<<" not in content, (
        "a bash/sh heredoc sent over ssh would carry CRLF from a Windows-edited file into "
        "the remote shell"
    )


# --- dotenv-line regex boundaries -----------------------------------------------------
#
# `sync-env-to-nas.ps1` parses the repo-root .env with
# `^\s*([A-Za-z0-9_]+)\s*=\s*(.*)$` (after skipping comment lines separately). The
# script has no parameter to point it at a synthetic .env, and the real repo-root .env
# holds live secrets, so exercising the parser end-to-end against edge-case content would
# mean overwriting a secrets file — not worth the risk. .NET regex semantics for this
# ASCII-only pattern (character classes, `\s`, greedy `.*`, anchors) are identical to
# Python's `re`, so the pattern itself is pinned directly instead.
_DOTENV_LINE_PATTERN = re.compile(r"^\s*([A-Za-z0-9_]+)\s*=\s*(.*)$")


@pytest.mark.parametrize(
    ("line", "expect_match", "expected_key", "expected_value_trimmed"),
    [
        # key present, no value at all (a fresh `cp .env.example .env` nobody filled in)
        ("FOO=", True, "FOO", ""),
        # value itself contains `=` (e.g. a base64 blob) -- greedy `.*` must keep it whole
        ("FOO=bar=baz", True, "FOO", "bar=baz"),
        # leading whitespace before the key
        ("  FOO=bar", True, "FOO", "bar"),
        # whitespace-only line -- must not match (no key, no `=`)
        ("   ", False, None, None),
        # empty line
        ("", False, None, None),
        # key with a hyphen: not in [A-Za-z0-9_], so the anchored match fails outright and
        # the whole line is silently dropped from $values with no warning -- a real, if
        # minor, gap: a hyphenated key in .env is treated as if it were never there.
        ("FOO-BAR=baz", False, None, None),
        # key with a leading digit: the char class allows it even though POSIX env-var
        # convention forbids a leading digit -- pinning that this parser is permissive here.
        ("1FOO=bar", True, "1FOO", "bar"),
        # lowercase key
        ("database_url=sqlite:///x", True, "database_url", "sqlite:///x"),
        # value with only whitespace -- matches, and `.Trim()` (applied by the script after
        # capture) reduces it to empty, same as the no-value case.
        ("FOO=   ", True, "FOO", ""),
    ],
)
def test_dotenv_line_pattern_boundaries(
    line: str, expect_match: bool, expected_key: str | None, expected_value_trimmed: str | None
) -> None:
    m = _DOTENV_LINE_PATTERN.match(line)
    if not expect_match:
        assert m is None, f"expected no match for {line!r}, got {m.groups() if m else None}"
        return
    assert m is not None, f"expected a match for {line!r}"
    assert m.group(1) == expected_key
    assert m.group(2).strip() == expected_value_trimmed


def test_dotenv_line_pattern_trailing_cr_is_stripped_by_trim() -> None:
    """A stray trailing `\\r` (mixed line endings) would be captured into group 2 by the
    regex itself (`$` only anchors before `\\n`, not before a lone `\\r`), but the script
    always calls `.Trim()` on the captured value afterward, and `.Trim()` strips `\\r` as
    whitespace -- so this boundary resolves safely once the full pipeline (regex + Trim)
    is considered, not the regex alone."""
    m = _DOTENV_LINE_PATTERN.match("FOO=bar\r")
    assert m is not None
    assert m.group(2) == "bar\r"  # regex alone keeps the stray CR
    assert m.group(2).strip() == "bar"  # .Trim() in the script removes it


def test_secrets_regex_does_not_flag_known_safe_script_lines() -> None:
    """Pins the boundary the handoff called out: the no-hardcoded-secrets regex
    (`(?i)(token|password|secret)\\s*=\\s*["'][^"']{8,}`) must not false-positive on the
    scripts' own non-secret identifiers, independent of whatever the current file content
    happens to be -- this survives a future edit that changes those lines."""
    pattern = re.compile(r"(?i)(token|password|secret)\s*=\s*[\"'][^\"']{8,}")
    safe_lines = [
        "[string]$KeyPath = $(if ($env:EVERTOLD_NAS_KEY)  { $env:EVERTOLD_NAS_KEY } "
        'else { "$HOME\\.ssh\\nas_ed25519" })',
        '    $authOpts += @("-i", $KeyPath, "-o", "IdentitiesOnly=yes")',
        "# holds the Cloudflare tunnel token, which is the entire ingress",
    ]
    for line in safe_lines:
        assert not pattern.search(line), f"false positive on safe line: {line!r}"

    unsafe_line = '$Token = "abcdefgh12345678"'
    assert pattern.search(unsafe_line), "regex failed to catch an actual literal-looking secret"


# --- nas-deploy.ps1 runtime boundaries (fake `ssh`, no NAS ever touched) ---------------
#
# The existing tests above only parse/grep the scripts statically. The handoff's
# "highest-risk areas" call out the status-parsing switch and the switch-combination
# interactions as needing actual boundary tests. Both require *running* nas-deploy.ps1
# without a real NAS: a fake `ssh` shim on PATH (a .cmd wrapper delegating to a small
# fake-ssh.ps1) intercepts every ssh call, replies based on which remote command
# was requested, and logs every invocation so tests can assert what did/didn't happen.
# Every test here passes -SkipEnv so the real sync-env-to-nas.ps1 (and its scp call) never
# runs -- these tests never touch the developer's real .env either.

_HAS_POWERSHELL = shutil.which("powershell") is not None
_NAS_DEPLOY = REPO_ROOT / "scripts" / "nas-deploy.ps1"

_FAKE_SSH_PS1 = r"""
$cmdText = $args[$args.Count - 1]
# The OpenSSH 10.1+ post-quantum notice (and any other ssh chatter) arrives on stderr; a
# caller that treats native stderr as fatal fails here before the exit code is read.
if ($env:FAKE_SSH_STDERR) { [Console]::Error.WriteLine($env:FAKE_SSH_STDERR) }
if ($env:FAKE_SSH_LOG) { Add-Content -Path $env:FAKE_SSH_LOG -Value $cmdText }

# The sudo preflight (`sudo -n <docker> version ...`) runs before anything else and gates
# the whole deploy, so it is matched first -- its text would otherwise fall through to the
# catch-all `exit 0` and always look permitted.
if ($cmdText -match 'docker version') {
    $exitCode = 0
    if ($env:FAKE_SUDO_EXIT) { $exitCode = [int]$env:FAKE_SUDO_EXIT }
    exit $exitCode
}
if ($cmdText -match 'deploy-status\.json') {
    if ($env:FAKE_STATUS_JSON) { Write-Output $env:FAKE_STATUS_JSON }
    exit 0
}
# Matched on the endpoint, not on the probe binary: the probe is deliberately not curl (the
# app image ships none), and pinning the stub to one tool is how the previous `curl` probe
# went unnoticed here -- the call simply fell through to the catch-all and returned nothing.
if ($cmdText -match 'exec -T app .*api/health') {
    # Windows drops an env var set to "", so a probe that produces *no* output -- the shape a
    # broken probe takes -- needs its own sentinel rather than an empty FAKE_HEALTH_JSON.
    if ($env:FAKE_HEALTH_JSON -eq '__EMPTY__') {
        exit 0
    }
    if ($env:FAKE_HEALTH_JSON) {
        Write-Output $env:FAKE_HEALTH_JSON
    } else {
        # The real /api/health payload shape (api/health.py: HealthReport -> DatabaseHealth).
        $db = '{"connected":true,"journal_mode":"wal","schema_revision":"f1d74718b35f"}'
        Write-Output ('{"status":"ok","version":"0.1.0","database":' + $db + '}')
    }
    exit 0
}
if ($cmdText -match 'nas-update\.sh') {
    $exitCode = 0
    if ($env:FAKE_UPDATE_EXIT) { $exitCode = [int]$env:FAKE_UPDATE_EXIT }
    exit $exitCode
}
exit 0
"""

_SSH_CMD_SHIM = (
    '@echo off\r\npowershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0fake-ssh.ps1" %*\r\n'
)


@pytest.fixture(scope="module")
def fake_ssh_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A directory containing a fake `ssh` resolvable on PATH. Built once per module: the
    shim's behavior is entirely driven by env vars set per-test, so the files themselves
    never need to change between tests."""
    bin_dir = tmp_path_factory.mktemp("fake-ssh-bin")
    (bin_dir / "fake-ssh.ps1").write_text(_FAKE_SSH_PS1, encoding="utf-8")
    (bin_dir / "ssh.cmd").write_text(_SSH_CMD_SHIM, encoding="utf-8")
    return bin_dir


def _run_nas_deploy(
    args: list[str],
    fake_ssh_bin: Path,
    tmp_path: Path,
    *,
    status_json: str | None = None,
    health_json: str | None = None,
    update_exit: str | None = None,
    sudo_exit: str | None = None,
    ssh_stderr: str | None = None,
) -> tuple[subprocess.CompletedProcess[str], Path]:
    ssh_log = tmp_path / "ssh.log"
    env = dict(os.environ)
    env["PATH"] = f"{fake_ssh_bin}{os.pathsep}{env.get('PATH', '')}"
    env["FAKE_SSH_LOG"] = str(ssh_log)
    # Host and user have no script default; a dev box's real .env must not decide the target.
    env["EVERTOLD_NAS_HOST"] = "nas.test"
    env["EVERTOLD_NAS_USER"] = "tester"
    for key, value in (
        ("FAKE_STATUS_JSON", status_json),
        ("FAKE_HEALTH_JSON", health_json),
        ("FAKE_UPDATE_EXIT", update_exit),
        ("FAKE_SUDO_EXIT", sudo_exit),
        ("FAKE_SSH_STDERR", ssh_stderr),
    ):
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value

    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(_NAS_DEPLOY),
            *args,
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return result, ssh_log


pytestmark_nas_deploy = pytest.mark.skipif(
    not _HAS_POWERSHELL, reason="powershell not available in this environment"
)


@pytestmark_nas_deploy
def test_nas_deploy_skipdeploy_and_logsonly_together_throws(
    fake_ssh_bin: Path, tmp_path: Path
) -> None:
    result, _ = _run_nas_deploy(["-SkipDeploy", "-LogsOnly"], fake_ssh_bin, tmp_path)
    assert result.returncode != 0
    assert "mutually exclusive" in result.stderr


@pytestmark_nas_deploy
def test_nas_deploy_logsonly_ignores_force(fake_ssh_bin: Path, tmp_path: Path) -> None:
    """`-LogsOnly` returns before `$Force` is ever acted on, so `-LogsOnly -Force` still
    drops the stamp-clear (the combination isn't rejected outright, unlike
    `-SkipDeploy -LogsOnly`) -- but it now warns rather than staying silent about it."""
    result, ssh_log = _run_nas_deploy(["-SkipEnv", "-LogsOnly", "-Force"], fake_ssh_bin, tmp_path)
    assert result.returncode == 0
    calls = ssh_log.read_text(encoding="utf-8").splitlines()
    assert any("logs -f" in c for c in calls), f"expected the log tail to run, got {calls}"
    assert not any("nas-update.sh" in c for c in calls), f"the updater must not run: {calls}"
    assert not any(".deployed_commit" in c for c in calls), f"the stamp must be untouched: {calls}"


@pytestmark_nas_deploy
def test_nas_deploy_skipenv_and_skipdeploy_together_touches_no_network(
    fake_ssh_bin: Path, tmp_path: Path
) -> None:
    """`-SkipEnv -SkipDeploy` is a real "does nothing" combination the plan's Step 3 flagged
    as worth rejecting; it is not currently guarded. Pinning that it is at least *inert*
    (zero ssh/scp calls) rather than doing something unexpected."""
    result, ssh_log = _run_nas_deploy(["-SkipEnv", "-SkipDeploy"], fake_ssh_bin, tmp_path)
    assert result.returncode == 0
    assert not ssh_log.exists(), (
        "no ssh call should happen when env sync and deploy are both skipped"
    )


@pytestmark_nas_deploy
def test_nas_deploy_status_ok_reports_target_commit(fake_ssh_bin: Path, tmp_path: Path) -> None:
    result, _ = _run_nas_deploy(
        ["-SkipEnv"],
        fake_ssh_bin,
        tmp_path,
        status_json='{"result":"ok","target_commit":"abc1234567890"}',
    )
    assert result.returncode == 0
    assert "[ok] Deployed abc1234" in result.stdout


@pytestmark_nas_deploy
def test_nas_deploy_status_noop_reports_success(fake_ssh_bin: Path, tmp_path: Path) -> None:
    result, _ = _run_nas_deploy(
        ["-SkipEnv"],
        fake_ssh_bin,
        tmp_path,
        status_json='{"result":"noop","target_commit":"deadbee0000"}',
    )
    assert result.returncode == 0
    assert "Already up to date" in result.stdout


@pytestmark_nas_deploy
def test_nas_deploy_status_falls_back_to_deployed_commit_when_target_absent(
    fake_ssh_bin: Path, tmp_path: Path
) -> None:
    result, _ = _run_nas_deploy(
        ["-SkipEnv"],
        fake_ssh_bin,
        tmp_path,
        status_json='{"result":"ok","deployed_commit":"deadbee0000"}',
    )
    assert result.returncode == 0
    assert "[ok] Deployed deadbee" in result.stdout


@pytestmark_nas_deploy
def test_nas_deploy_status_sha_shorter_than_seven_chars_does_not_crash(
    fake_ssh_bin: Path, tmp_path: Path
) -> None:
    """`.Substring(0, [Math]::Min(7, $shaField.Length))` -- boundary on a sha shorter than
    the truncation length (e.g. a malformed/truncated commit field)."""
    result, _ = _run_nas_deploy(
        ["-SkipEnv"], fake_ssh_bin, tmp_path, status_json='{"result":"ok","target_commit":"ab"}'
    )
    assert result.returncode == 0
    assert "[ok] Deployed ab" in result.stdout


@pytestmark_nas_deploy
def test_nas_deploy_status_failed_exits_nonzero_even_with_zero_ssh_exit_code(
    fake_ssh_bin: Path, tmp_path: Path
) -> None:
    """The core "assertion that `just nas-deploy` can never report success over a stale
    image" the plan calls out: `result: "failed"` must exit 1 even though the ssh process
    that ran the updater itself exited 0 (the updater's failure is reported via the status
    file, not the ssh exit code)."""
    result, _ = _run_nas_deploy(
        ["-SkipEnv"],
        fake_ssh_bin,
        tmp_path,
        status_json='{"result":"failed","detail":"health check never passed"}',
    )
    assert result.returncode != 0
    assert "[ERR] Deploy failed" in result.stdout
    # the failed branch must short-circuit before the independent health re-check
    assert "Checking health" not in result.stdout


@pytestmark_nas_deploy
def test_nas_deploy_status_unrecognized_result_fails_closed(
    fake_ssh_bin: Path, tmp_path: Path
) -> None:
    """An unrecognized `result` value (a typo, or a future field this client predates) means
    the status contract itself is broken -- the health check that follows only proves the
    container is alive, not that it's running the right commit, so this must fail closed
    rather than fall through to a health-check-only "success"."""
    result, _ = _run_nas_deploy(
        ["-SkipEnv"], fake_ssh_bin, tmp_path, status_json='{"result":"bogus"}'
    )
    assert result.returncode != 0
    assert "Unrecognized deploy-status.json result 'bogus'" in result.stdout
    assert "Checking health" not in result.stdout


@pytestmark_nas_deploy
def test_nas_deploy_missing_status_file_with_zero_ssh_exit_fails_closed(
    fake_ssh_bin: Path, tmp_path: Path
) -> None:
    """`cat deploy-status.json` returning nothing (file never written -- e.g. nas-update.sh
    crashed after acquiring its lock but before `write_status` ran) combined with a zero ssh
    exit code must still fail: a stale-but-healthy container answers the health check just as
    happily as a freshly-deployed one, so an unconfirmed status can never read as success --
    exactly what the plan's Step 3 says this tooling exists to prevent."""
    result, _ = _run_nas_deploy(["-SkipEnv"], fake_ssh_bin, tmp_path, status_json=None)
    assert result.returncode != 0
    assert "deploy-status.json unreadable" in result.stdout
    assert "Checking health" not in result.stdout


@pytestmark_nas_deploy
def test_nas_deploy_malformed_status_json_fails_closed(fake_ssh_bin: Path, tmp_path: Path) -> None:
    """Same as the missing-file case, reached via the `ConvertFrom-Json` catch branch
    instead: truncated/corrupt JSON (e.g. a write that raced or was cut off mid-flush) must
    also fail closed rather than fall through to the health check."""
    result, _ = _run_nas_deploy(["-SkipEnv"], fake_ssh_bin, tmp_path, status_json="{not valid json")
    assert result.returncode != 0
    assert "Could not parse deploy-status.json" in result.stdout
    assert "Checking health" not in result.stdout


@pytestmark_nas_deploy
def test_nas_deploy_missing_status_with_nonzero_ssh_exit_does_fail(
    fake_ssh_bin: Path, tmp_path: Path
) -> None:
    """Companion/sanity case: when the status file is unreadable *and* the ssh exit code
    was nonzero, the script fails fast the same way it now does for a zero exit code --
    an unreadable status is always a failure, regardless of the ssh exit code."""
    result, _ = _run_nas_deploy(
        ["-SkipEnv"], fake_ssh_bin, tmp_path, status_json=None, update_exit="1"
    )
    assert result.returncode != 0
    assert "deploy-status.json unreadable" in result.stdout
    assert "Checking health" not in result.stdout


# --- privilege: DSM's docker socket is root-only --------------------------------------
#
# /var/run/docker.sock on DSM is `srw-rw---- root root` and DSM ships no `docker` group an
# account could join, so every remote docker call -- and nas-update.sh itself, which is
# nothing but docker calls -- has to run as root or the deploy dies with
# "permission denied ... /var/run/docker.sock". These pin that the ssh commands actually
# carry the privilege, since nothing else in the suite can reach a real NAS to notice.


def _ssh_calls(ssh_log: Path) -> list[str]:
    return ssh_log.read_text(encoding="utf-8").splitlines() if ssh_log.exists() else []


def _docker_calls(ssh_log: Path) -> list[str]:
    """Remote commands that talk to the daemon. Matched on `compose` rather than `docker`:
    the NAS paths themselves contain `/volume1/docker/...`, so every `cat`/`tail` call would
    otherwise match too."""
    return [c for c in _ssh_calls(ssh_log) if " compose " in c]


@pytestmark_nas_deploy
def test_nas_deploy_runs_every_remote_docker_command_under_sudo(
    fake_ssh_bin: Path, tmp_path: Path
) -> None:
    result, ssh_log = _run_nas_deploy(
        ["-SkipEnv"],
        fake_ssh_bin,
        tmp_path,
        status_json='{"result":"ok","target_commit":"abc1234567890"}',
    )
    assert result.returncode == 0
    docker_calls = _docker_calls(ssh_log)
    assert docker_calls, "expected the health-check compose call to be logged"
    for call in docker_calls:
        assert call.startswith("sudo -n "), f"remote docker command runs unprivileged: {call!r}"
        # The -f resolver reaches the remote shell as a literal `$(...)` (PowerShell did not
        # evaluate it locally) and runs as the ssh user: the sudoers grant names docker alone.
        resolver = re.search(r"\$\(bash \S+/scripts/prod-compose-args\.sh \S+\)", call)
        assert resolver, f"compose -f files not resolved on the server: {call!r}"
        assert "sudo" not in resolver.group(0), f"resolver must not run under sudo: {call!r}"


@pytestmark_nas_deploy
def test_nas_deploy_health_probe_uses_a_tool_the_app_image_ships(
    fake_ssh_bin: Path, tmp_path: Path
) -> None:
    """Sibling of the nas-update.sh gate (2026-08-18 incident): the app image is
    `uv:python3.13-bookworm-slim` with no apt-install layer, so it has no curl -- an
    in-container `curl` probe exits 127 against a perfectly healthy app. The probe must use
    python's urllib (what docker-compose.yml's healthcheck uses) and its output must reach
    the operator as parsed health JSON."""
    result, ssh_log = _run_nas_deploy(
        ["-SkipEnv"],
        fake_ssh_bin,
        tmp_path,
        status_json='{"result":"ok","target_commit":"abc1234567890"}',
        health_json=(
            '{"status":"ok","version":"0.1.0","database":'
            '{"connected":true,"journal_mode":"wal","schema_revision":"f1d74718b35f"}}'
        ),
    )

    assert result.returncode == 0, result.stdout + result.stderr
    # Read from the real payload shape: journal_mode/schema_revision are nested under
    # `database` (api/health.py's HealthReport), so a top-level read prints blanks.
    assert "journal_mode:    wal" in result.stdout
    assert "schema_revision: f1d74718b35f" in result.stdout
    probes = [c for c in _ssh_calls(ssh_log) if "api/health" in c]
    assert probes, "expected an in-container health probe"
    for probe in probes:
        assert " curl " not in probe, f"app image has no curl: {probe!r}"
        assert "python -c" in probe, f"health probe must use python's urllib: {probe!r}"


def test_update_md_sudoers_block_matches_the_script() -> None:
    """docs/ops/UPDATE.md carries a copy of the grant body; it must not drift from the script.

    The copy already drifted once (both still told the operator to run `visudo`, which DSM's
    sudo build does not ship, so the printed remediation could never be completed as written).
    The doc's copy sits inside a numbered list item, so its fence carries list indentation --
    dedent before comparing, or a raw substring check can never match.
    """
    ps1 = (REPO_ROOT / "scripts" / "nas-deploy.ps1").read_text(encoding="utf-8")
    body = re.search(r"\$SudoersGrantBody = @'\r?\n(.*?)\r?\n'@", ps1, re.DOTALL)
    assert body, "could not find $SudoersGrantBody in nas-deploy.ps1"

    docs = (REPO_ROOT / "docs" / "ops" / "UPDATE.md").read_text(encoding="utf-8")
    fences = [
        fence
        for fence in re.findall(
            r"^[ \t]*```bash\r?\n(.*?)^[ \t]*```", docs, re.DOTALL | re.MULTILINE
        )
        if "sudoers.d/evertold" in fence
    ]
    assert len(fences) == 1, (
        f"expected exactly one ```bash fence naming sudoers.d/evertold, found {len(fences)}"
    )
    fence = textwrap.dedent(fences[0].replace("\r\n", "\n"))

    assert body.group(1).replace("\r\n", "\n") in fence, (
        "the whole $SudoersGrantBody must appear in UPDATE.md's sudoers block"
    )
    assert "visudo -c" not in docs, "DSM ships no visudo -- docs must not tell anyone to run it"
    # The argument lines Assert-NasSudo passes to Format-SudoersInstall: one command per
    # backslash-continued line, the last one unterminated.
    assert fence.rstrip("\n").endswith(
        "'/usr/local/bin/docker' \\\n'/var/packages/ContainerManager/target/usr/bin/docker'"
    ), "the doc block must end with the same docker paths Assert-NasSudo installs"


def test_nas_deploy_compose_cmd_resolves_files_on_the_server() -> None:
    """`$composeCmd` takes its -f files from scripts/prod-compose-args.sh on the NAS, so the
    ingress EVERTOLD_INGRESS picks there is what every remote compose call runs. The backtick
    keeps `$(` literal for the remote shell; a hard-coded prod pair would leave the ingress
    service out of every `logs` tail this script runs."""
    ps1 = _NAS_DEPLOY.read_text(encoding="utf-8")
    assignment = re.search(r'^\$composeCmd = "(.*)"$', ps1, re.MULTILINE)
    assert assignment, "could not find the $composeCmd assignment in nas-deploy.ps1"
    literal = assignment.group(1)
    assert "`$(bash $RepoDir/scripts/prod-compose-args.sh $RepoDir)" in literal
    assert "docker-compose.prod.yml" not in literal


@pytestmark_nas_deploy
def test_format_sudoers_install_boundary_shapes(tmp_path: Path) -> None:
    """Direct unit coverage of `Format-SudoersInstall`, called nowhere else: the
    doc-mirroring test above only proves the doc matches whatever the function currently
    emits, not that the emitted shape is itself correct. Dot-sources just the extracted
    `$SudoersGrantBody`/`Format-SudoersInstall` definitions (not the whole script, which
    would run the live sudo/ssh preflight) to call the function directly with a
    single-command list and with the two real docker paths Assert-NasSudo passes.
    """
    ps1 = _NAS_DEPLOY.read_text(encoding="utf-8")
    body_match = re.search(r"\$SudoersGrantBody = @'\r?\n.*?\r?\n'@", ps1, re.DOTALL)
    assert body_match, "could not find $SudoersGrantBody in nas-deploy.ps1"
    func_match = re.search(
        r"function Format-SudoersInstall\(\[string\[\]\]\$Commands\) \{.*?\n\}", ps1, re.DOTALL
    )
    assert func_match, "could not find Format-SudoersInstall in nas-deploy.ps1"

    probe = tmp_path / "probe.ps1"
    probe.write_text(
        "$User = 'testuser'\n"
        f"{body_match.group(0)}\n"
        f"{func_match.group(0)}\n"
        "Write-Output (Format-SudoersInstall @('/usr/local/bin/docker'))\n"
        "Write-Output '===SPLIT==='\n"
        "Write-Output (Format-SudoersInstall @("
        "'/usr/local/bin/docker', '/var/packages/ContainerManager/target/usr/bin/docker'))\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-File", str(probe)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    single_out, multi_out = (
        part.strip("\n") for part in result.stdout.replace("\r\n", "\n").split("===SPLIT===")
    )
    single_lines = single_out.splitlines()
    multi_lines = multi_out.splitlines()

    assert single_lines[-1] == "'/usr/local/bin/docker'", (
        "a single-command list must not carry a trailing backslash continuation"
    )
    assert multi_lines[-2].endswith(" \\"), "every command but the last must continue with ' \\'"
    assert multi_lines[-1] == "'/var/packages/ContainerManager/target/usr/bin/docker'", (
        "the last command line must not continue with a backslash"
    )
    for lines in (single_lines, multi_lines):
        for line in lines:
            assert len(line) <= 80, (
                f"line exceeds 80 columns; PowerShell wraps a thrown message at the host's "
                f"width, splitting a pasted shell line mid-command: {line!r}"
            )


@pytestmark_nas_deploy
def test_nas_deploy_fails_when_the_health_probe_returns_nothing(
    fake_ssh_bin: Path, tmp_path: Path
) -> None:
    """A probe that produces no output at all (the shape a broken probe takes -- a missing
    binary writes only to stderr) must fail closed. `$null | ConvertFrom-Json` returns $null
    without throwing, so the parse-error branch alone would let it through as a success."""
    result, _ = _run_nas_deploy(
        ["-SkipEnv"],
        fake_ssh_bin,
        tmp_path,
        status_json='{"result":"ok","target_commit":"abc1234567890"}',
        health_json="__EMPTY__",
    )

    assert result.returncode != 0, result.stdout + result.stderr
    assert "[ERR]" in result.stdout


@pytestmark_nas_deploy
def test_nas_deploy_calls_docker_by_absolute_path(fake_ssh_bin: Path, tmp_path: Path) -> None:
    """A non-login ssh shell on DSM has no /usr/local/bin on PATH, so a bare `docker` is
    "command not found" -- the absolute path is what makes the remote call resolve at all
    (and what a sudoers rule can match)."""
    _, ssh_log = _run_nas_deploy(
        ["-SkipEnv"],
        fake_ssh_bin,
        tmp_path,
        status_json='{"result":"ok","target_commit":"abc1234567890"}',
    )
    docker_calls = _docker_calls(ssh_log)
    assert docker_calls
    for call in docker_calls:
        assert "/usr/local/bin/docker" in call, f"docker invoked via PATH lookup: {call!r}"


@pytestmark_nas_deploy
def test_nas_deploy_nosudo_drops_the_sudo_prefix(fake_ssh_bin: Path, tmp_path: Path) -> None:
    """-NoSudo is the escape hatch for a host whose ssh account reaches the socket directly
    (a plain Linux VPS with the user in the docker group), and it must also skip the sudo
    preflight -- otherwise the escape hatch is gated on the thing it exists to bypass."""
    result, ssh_log = _run_nas_deploy(
        ["-SkipEnv", "-NoSudo"],
        fake_ssh_bin,
        tmp_path,
        status_json='{"result":"ok","target_commit":"abc1234567890"}',
        sudo_exit="1",
    )
    assert result.returncode == 0
    for call in _docker_calls(ssh_log):
        assert not call.startswith("sudo"), f"-NoSudo still used sudo: {call!r}"


@pytestmark_nas_deploy
def test_nas_deploy_aborts_before_deploying_when_sudo_is_not_permitted(
    fake_ssh_bin: Path, tmp_path: Path
) -> None:
    """Without the sudoers rule the deploy cannot possibly succeed, so it must stop up front
    with the rule to add -- not part-run and surface a raw socket error from inside
    update.log, which reads like a broken build rather than a missing permission."""
    result, ssh_log = _run_nas_deploy(
        ["-SkipEnv"],
        fake_ssh_bin,
        tmp_path,
        status_json='{"result":"ok","target_commit":"abc1234567890"}',
        sudo_exit="1",
    )
    assert result.returncode != 0
    assert "NOPASSWD" in result.stderr
    assert not any("nas-update.sh" in c for c in _ssh_calls(ssh_log)), (
        "the updater must not run when sudo is not permitted"
    )


@pytestmark_nas_deploy
def test_nas_deploy_survives_ssh_stderr_warnings(fake_ssh_bin: Path, tmp_path: Path) -> None:
    """OpenSSH 10.1+ prints a key-exchange warning on stderr; Windows PowerShell 5.1 turns that
    into a terminating NativeCommandError unless native calls go through the helper."""
    result, _ = _run_nas_deploy(
        ["-SkipEnv"],
        fake_ssh_bin,
        tmp_path,
        status_json='{"result":"ok","target_commit":"abc1234567890"}',
        ssh_stderr="** WARNING: connection is not using a post-quantum key exchange algorithm.",
    )
    assert result.returncode == 0, result.stderr
    assert "[ok] Deployed abc1234" in result.stdout
    assert "NativeCommandError" not in result.stderr


@pytestmark_nas_deploy
def test_nas_deploy_sudo_refusal_still_detected_with_ssh_stderr(
    fake_ssh_bin: Path, tmp_path: Path
) -> None:
    """The helper must not hide a real nonzero exit behind the warning noise."""
    result, ssh_log = _run_nas_deploy(
        ["-SkipEnv"],
        fake_ssh_bin,
        tmp_path,
        status_json='{"result":"ok","target_commit":"abc1234567890"}',
        sudo_exit="1",
        ssh_stderr="** WARNING: connection is not using a post-quantum key exchange algorithm.",
    )
    assert result.returncode != 0
    assert "NOPASSWD" in result.stderr
    assert not any("nas-update.sh" in c for c in _ssh_calls(ssh_log))


def test_nas_scripts_call_ssh_and_scp_only_through_the_helper() -> None:
    """Guards against a new raw `& ssh` / `& scp` reintroducing the stderr-is-fatal bug."""
    raw = re.compile(r"^\s*(\$\w+\s*=\s*)?&\s*(ssh|scp)\b")
    for name in ("nas-deploy.ps1", "nas-checkpoint.ps1", "sync-env-to-nas.ps1"):
        text = (REPO_ROOT / "scripts" / name).read_text(encoding="utf-8")
        offenders = [
            line
            for line in text.splitlines()
            if not line.lstrip().startswith("#") and raw.match(line)
        ]
        assert not offenders, f"{name} calls ssh/scp directly: {offenders}"
    config = (REPO_ROOT / "scripts" / "lib" / "NasConfig.ps1").read_text(encoding="utf-8")
    assert "function Invoke-NasNative" in config


@pytestmark_nas_deploy
def test_nas_deploy_force_is_passed_to_the_updater_not_an_unlink(
    fake_ssh_bin: Path, tmp_path: Path
) -> None:
    """The deploy stamp is root-owned once the updater runs as root, so -Force asks the
    updater to ignore it rather than deleting it over ssh -- which would need a second,
    far broader sudoers rule (`rm` as root) to work at all."""
    result, ssh_log = _run_nas_deploy(
        ["-SkipEnv", "-Force"],
        fake_ssh_bin,
        tmp_path,
        status_json='{"result":"ok","target_commit":"abc1234567890"}',
    )
    assert result.returncode == 0
    calls = ssh_log.read_text(encoding="utf-8").splitlines()
    assert not any("rm -f" in c for c in calls), "-Force must not unlink the stamp over ssh"
    updater = [c for c in calls if "nas-update.sh" in c]
    assert updater and all("--force" in c for c in updater), (
        f"-Force must reach the updater as --force: {updater}"
    )


@pytestmark_nas_deploy
def test_nas_deploy_runs_the_updater_unprivileged(fake_ssh_bin: Path, tmp_path: Path) -> None:
    """nas-update.sh elevates its own docker calls, so the deploy needs no sudoers rule for
    the script itself -- which would hand root to whatever `origin/main` last pushed into
    the deploy clone."""
    _, ssh_log = _run_nas_deploy(
        ["-SkipEnv"],
        fake_ssh_bin,
        tmp_path,
        status_json='{"result":"ok","target_commit":"abc1234567890"}',
    )
    updater = [c for c in _ssh_calls(ssh_log) if "nas-update.sh" in c]
    assert updater, "the updater should have run"
    for call in updater:
        assert not call.startswith("sudo"), f"the updater must not need root itself: {call!r}"


def test_nas_update_elevates_only_its_docker_calls() -> None:
    """The privilege boundary this deployment depends on: root for the docker binary,
    nothing else. `id -u` 0 (the scheduled route) skips sudo entirely so both routes issue
    the same commands."""
    content = (REPO_ROOT / "scripts" / "nas-update.sh").read_text(encoding="utf-8")
    assert 'DOCKER_SUDO="${DOCKER_SUDO-sudo -n}"' in content, "docker calls must be elevated"
    assert 'DOCKER_SUDO="${DOCKER_SUDO-}"' in content, "running as root must skip sudo"
    assert 'if [ "$(id -u)" -eq 0 ]; then' in content
    assert 'COMPOSE="$DOCKER compose' in content, "compose calls must go through $DOCKER"


def test_nas_update_preflights_the_docker_daemon() -> None:
    """nas-update.sh is reached by two routes (the root schedule and `just nas-deploy`), and
    both have reached the daemon unprivileged before. It must name that cause itself rather
    than let the first compose call fail with a wall of Go socket text."""
    content = (REPO_ROOT / "scripts" / "nas-update.sh").read_text(encoding="utf-8")
    assert "$DOCKER info" in content, "nas-update.sh has no Docker daemon preflight"
    assert "root-only on DSM" in content, "the preflight must name the cause in plain words"
    # The preflight has to run before the first compose call, or it explains nothing.
    assert content.index("$DOCKER info") < content.index("$COMPOSE up")


def test_nas_update_supports_force() -> None:
    content = (REPO_ROOT / "scripts" / "nas-update.sh").read_text(encoding="utf-8")
    assert "--force) FORCE=1" in content
    assert '[ "$FORCE" -ne 1 ] && [ "$TARGET" = "$DEPLOYED" ]' in content, (
        "--force must bypass the already-deployed short-circuit"
    )


def test_nas_checkpoint_execs_as_app_user() -> None:
    """The app runs as uid 10001 (`docs/ops/HARDENING.md` § The app runs unprivileged). Every
    in-container checkpoint invocation must pass `-u evertold`, or the CLI creates root-owned
    files in /data that the unprivileged app can no longer write. Bare `python` is the venv's:
    the image puts /app/.venv/bin on PATH."""
    content = _NAS_CHECKPOINT_PATH.read_text(encoding="utf-8")
    module_lines = [
        line
        for line in content.splitlines()
        if "compose" in line and " exec " in line and "evertold.checkpoint" in line
    ]
    assert module_lines, "expected at least one in-container checkpoint invocation"
    # The restore path is a `run --entrypoint ''` as root on purpose (see nas-checkpoint.ps1).
    for line in module_lines:
        assert "-u evertold app python -m evertold.checkpoint" in line, (
            f"checkpoint CLI must run as the unprivileged app user: {line!r}"
        )


def test_runtime_image_creates_unprivileged_user() -> None:
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    runtime = dockerfile.rsplit("\nFROM ", 1)[1]
    assert "useradd" in runtime and "--uid 10001" in runtime
    assert "--shell /usr/sbin/nologin evertold" in runtime, "`exec -u evertold` needs this name"


def test_entrypoint_drops_privileges_before_running_python() -> None:
    content = (REPO_ROOT / "scripts" / "entrypoint.sh").read_text(encoding="utf-8")
    code = "\n".join(ln for ln in content.splitlines() if not ln.lstrip().startswith("#"))
    assert "--no-new-privs" in code
    drop = code.index("setpriv --reuid=")
    assert drop < code.index("python -m evertold.ops.migrate")
    assert drop < code.index("uvicorn evertold.main:app")
    assert code.index("chown") < drop, "ownership repair must precede the privilege drop"


def test_entrypoint_pins_uvicorn_proxy_and_workers() -> None:
    content = (REPO_ROOT / "scripts" / "entrypoint.sh").read_text(encoding="utf-8")
    exec_lines = [ln for ln in content.splitlines() if ln.startswith("exec uvicorn")]

    assert len(exec_lines) == 1
    assert "--no-proxy-headers" in exec_lines[0]
    assert "--workers 1" in exec_lines[0]


def test_no_root_exec_of_app_python_in_scripts() -> None:
    """Any `exec -T app python -m ...` / `uv run ...` without `-u` runs as root and leaves
    root-owned files in /data. Read-only `python -c` health probes are exempt."""
    root_exec = re.compile(r"\bexec\b[^|\n]*\bapp (?:uv run|python -m|python -$|python <)")
    offenders = [
        f"{path.relative_to(REPO_ROOT)}:{n}"
        for pattern in ("scripts/*.sh", "scripts/*.ps1", "docs/ops/*.md")
        for path in sorted(REPO_ROOT.glob(pattern))
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if root_exec.search(line) and " -u evertold " not in line
    ]
    assert offenders == []


def test_nas_checkpoint_hands_scp_forward_slash_local_paths() -> None:
    r"""scp derives the remote filename from the source argument's basename, and Git for
    Windows' MSYS OpenSSH splits that basename on '/' only. `just` runs its recipes through
    Git Bash's sh, which puts Git's `usr\bin` ahead of `System32\OpenSSH` on the PATH
    PowerShell inherits, so a backslashed local path pushed to a directory destination lands
    on the NAS as a single file literally named `C:\Users\...\db.sqlite` -- scp reports a
    clean 100% transfer and the checkpoint is unreadable. Every local path handed to scp must
    be slash-normalized so both OpenSSH builds resolve the same basename."""
    content = _NAS_CHECKPOINT_PATH.read_text(encoding="utf-8")
    assert "function ConvertTo-ScpPath" in content, (
        "the slash-normalizing helper scp's basename derivation depends on is gone"
    )
    scp_lines = [
        line.strip()
        for line in content.splitlines()
        if line.strip().startswith("Invoke-NasNative scp ")
    ]
    assert scp_lines, "expected at least one scp invocation"
    for line in scp_lines:
        for local_arg in re.findall(r"\$local[A-Za-z]*", line):
            assert f"ConvertTo-ScpPath {local_arg}" in line, (
                f"{local_arg} reaches scp as a raw Windows path in: {line!r}"
            )


def test_nas_checkpoint_polls_health_after_restarting_the_app() -> None:
    """`compose start app` returns when the container process exists, not when uvicorn is
    listening -- scripts/entrypoint.sh still runs the migration gate first, which is why
    docker-compose.yml grants a 30s start_period and scripts/nas-update.sh polls its probe 24
    times. A single probe fired the instant `start` returns loses that race and reports a
    healthy restore as a failed one. The restore path must poll, and must treat an
    unconfirmed health check as a failure rather than a warning."""
    content = _NAS_CHECKPOINT_PATH.read_text(encoding="utf-8")
    assert "function Wait-AppHealth" in content, "the polling health helper is gone"
    wait_body = content[content.index("function Wait-AppHealth") :]
    wait_body = wait_body[: wait_body.index("\nfunction ")]
    assert "Start-Sleep" in wait_body and "for (" in wait_body, (
        "Wait-AppHealth must retry the probe, not fire it once"
    )
    restore_body = content[content.index('"restore" {') : content.index('"push" {')]
    assert "Wait-AppHealth" in restore_body, (
        "the restore path must poll for health after restarting the app"
    )
    assert "urlopen" not in restore_body, (
        "the restore path must probe through Wait-AppHealth, not inline a single-shot probe"
    )
    assert "exit 1" in restore_body, (
        "an unverified restore must fail closed, the way nas-deploy.ps1 does for an "
        "unreadable deploy-status.json"
    )


@pytest.mark.parametrize(
    "script", ("scripts/nas-checkpoint.ps1", "scripts/nas-deploy.ps1", "scripts/nas-update.sh")
)
def test_in_container_health_probes_use_the_loopback_address(script: str) -> None:
    """`localhost` resolves ::1 before 127.0.0.1, and the app container has no IPv6 address,
    so `socket.create_connection` re-raises the *first* attempt's error: every probe failure
    -- including a plain "uvicorn is not listening yet" -- surfaces as `OSError: [Errno 99]
    Cannot assign requested address` for an address the app never binds (entrypoint.sh binds
    0.0.0.0:8000). docker-compose.yml's healthcheck already probes the literal loopback
    address; the ssh-side probes must agree so their errors name the real failure."""
    content = (REPO_ROOT / script).read_text(encoding="utf-8")
    assert "http://localhost:8000/api/health" not in content, (
        "an in-container probe of localhost reports ::1's error, masking the real one"
    )
    assert "http://127.0.0.1:8000/api/health" in content, f"{script} lost its health probe"
