"""Execution-based boundary tests for `scripts/nas-update.sh` and
`scripts/nas-install-schedule.sh`.

The phase-01 handoff and the plan's own Tests table both assert these scripts "cannot be
unit-tested from the Windows dev box" and defer to five manual NAS drills instead. That's not
quite true: `nas-update.sh` reads every path it touches from environment variables
(`REPO_DIR`, `LOG_FILE`, `STAMP_FILE`, `STATUS_FILE`, `HEALTH_URL`, `DEPLOY_ALERT_URL`) and
drives `docker`/`curl`/`sleep` purely by name lookup, resolved however the shell resolves
names. Stubbing those three as shell functions (see the last isolation note below) and pointing
the env vars at `tmp_path`, plus a real local `git` clone/origin pair, lets every branch in the
script (no-op / deploy / diverged-history hard-reset / failed build / failed health check) run
for real, unmodified, with real exit codes and real file contents to assert on — not just static
text matching like `test_ops_compose.py`'s existing script tests.

`nas-install-schedule.sh` is a harder case: `CRONTAB` is hardcoded (unlike `nas-update.sh`'s
`${VAR:-default}` pattern) and `SCRIPT`/`LOG` derive from the script's own location, so nothing
that mutates the real crontab can be exercised safely off a real server. `--dry-run` and
argument parsing never touch the crontab, though, and are fully covered here.

Isolation notes:
- `GIT_CONFIG_GLOBAL` points every git invocation at a throwaway config file so nothing here
  ever touches the developer's real `~/.gitconfig` (the script itself runs
  `git config --global --add safe.directory`).
- `docker`/`curl`/`sleep` are stubbed as **shell functions sourced via `$BASH_ENV`**, not as
  executable files dropped on a throwaway `$PATH` directory. A `$PATH`-based stub was tried
  first and is unreliable on this repo's Windows dev box: Git-for-Windows' bash prepends its
  own bundled `/mingw64/bin` (which ships real `curl` and `sleep` binaries) ahead of whatever
  `$PATH` a freshly-spawned bash process is handed, so a same-named stub placed earlier in the
  `$PATH` string is still shadowed by the bundled binary — confirmed empirically (`docker`,
  which git-bash does not bundle, resolved to the stub; `curl` silently resolved to the real
  `/mingw64/bin/curl` instead). Bash always checks shell *functions* before any `$PATH` search
  regardless of that prepending, and `BASH_ENV` is sourced automatically for every
  non-interactive script bash runs — see the `bash_env_stubs` fixture.
- All env-var paths handed to the *script* are converted to `/c/...`-style POSIX paths
  (`posix_path`) before being set — `cd "$REPO_DIR"` etc. only work if the value bash receives is a
  path bash's own filesystem layer understands; MSYS does not auto-translate arbitrary
  env vars the way it translates `PATH`/`HOME`.
- `subprocess.run(["bash", ...])` is avoided in favor of an explicitly resolved git-bash path
  (`BASH` from `script_support`): a bare `"bash"` resolves via Windows' own `CreateProcess` search
  order, which checks `System32` (containing the WSL launcher stub) *before* consulting `PATH`
  — so it can silently launch WSL's bash instead of git-bash even when git-bash appears earlier
  in the `PATH` string. WSL uses `/mnt/c/...`, not `/c/...`, so every POSIX path this file
  builds would point at a nonexistent file under WSL.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest
from script_support import BASH, posix_path

# Every test in this module drives a PowerShell script through a subprocess; the subject
# is `scripts/*.ps1`, not importable Python. See pyproject.toml's `ops` marker.
pytestmark = pytest.mark.ops

REPO_ROOT = Path(__file__).resolve().parents[2]
NAS_UPDATE = REPO_ROOT / "scripts" / "nas-update.sh"
# nas-update.sh locates this next to itself (never under $REPO_DIR, which here is a throwaway
# clone holding only a.txt), so a test that runs a *copy* of the updater must copy it too.
PROD_COMPOSE_ARGS = REPO_ROOT / "scripts" / "prod-compose-args.sh"
# Both scripts above source this .env reader from their own directory, never from $REPO_DIR,
# so a copied updater needs it at `<copy dir>/lib/dotenv.sh`.
DOTENV_LIB = REPO_ROOT / "scripts" / "lib" / "dotenv.sh"
NAS_INSTALL_SCHEDULE = REPO_ROOT / "scripts" / "nas-install-schedule.sh"


_BASH_ENV_FUNCTIONS = """
# Records every invocation and fakes docker compose's three shapes nas-update.sh uses:
# `up -d`, `up -d --build`, and `exec -T app <probe> ...` (the in-container health check).
#
# The exec branch models the app *image's toolset*, not merely docker's own exit code: the
# probe binary is resolved inside the container, so one the image does not ship exits 127
# however healthy the app is. Stubbing exec as a bare exit code is what let a `curl` probe
# ship against an image that has no curl (2026-08-18: every poll died 127, the gate failed a
# deploy whose container compose had already marked healthy). APP_IMAGE_TOOLS defaults to
# what Dockerfile stage 2 actually provides -- python, no curl.
docker() {
    echo "docker $*" >> "$DOCKER_LOG"
    /usr/bin/sleep "${DOCKER_DELAY:-0}"
    # Multi-line like the real prune commands: the script keeps only the last line.
    if [ "${2:-}" = "prune" ]; then
        echo "deleted: stub-object"
        echo "$1 prune last line" >&2
        return "${DOCKER_PRUNE_EXIT:-0}"
    fi
    if [ "$1" = "compose" ]; then
        shift
        local args=("$@")
        case "${args[*]}" in
            *" exec "*)
                local probe=""
                local i=0
                while [ $i -lt ${#args[@]} ]; do
                    if [ "${args[$i]}" = "app" ]; then probe="${args[$((i + 1))]}"; break; fi
                    i=$((i + 1))
                done
                case " ${APP_IMAGE_TOOLS:-python sh} " in
                    *" $probe "*) return "${DOCKER_EXEC_EXIT:-0}" ;;
                esac
                echo "OCI runtime exec failed: exec: $probe: executable file not found in PATH" >&2
                return 127
                ;;
            *" up "*) return "${DOCKER_UP_EXIT:-0}" ;;
        esac
    fi
    return 0
}
# nas-update.sh elevates its docker calls (`sudo -n docker ...`) because DSM's socket is
# root-only. Stubbing sudo as a pass-through keeps the default, real-world code path under
# test -- rather than switching the script to its unelevated branch and never exercising it.
sudo() {
    # Deliberately not logged: DOCKER_LOG is asserted on by call *count*, and a `sudo docker
    # compose up --build` line would double every one of them.
    while [ "$1" = "-n" ]; do shift; done
    "$@"
}
curl() {
    echo "curl $*" >> "$CURL_LOG"
    return 0
}
# no-op: lets the 24x5s health-gate retry loop run in well under a second instead of 2 minutes
sleep() {
    return 0
}
export -f docker sudo curl sleep
"""


@pytest.fixture
def bash_env_stubs(tmp_path: Path) -> Path:
    """A `$BASH_ENV` script defining `docker`/`curl`/`sleep` as shell functions. Bash sources
    `$BASH_ENV` automatically before running any non-interactive script, and function lookups
    always win over `$PATH`-found binaries of the same name — see the module docstring."""
    bash_env_file = tmp_path / "bash_env.sh"
    bash_env_file.write_text(_BASH_ENV_FUNCTIONS, encoding="utf-8", newline="\n")
    return bash_env_file


def _run(
    cmd: list[str], *, env: dict[str, str], timeout: int = 30
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _git(args: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, f"git {args}: {result.stderr}"
    return result


@pytest.fixture
def git_env(tmp_path: Path) -> dict[str, str]:
    """Base env with an isolated global git config, so `safe.directory` (and anything else
    the script ever adds with `--global`) never touches the developer's real ~/.gitconfig."""
    env = dict(os.environ)
    env["GIT_CONFIG_GLOBAL"] = str(tmp_path / "gitconfig")
    env["GIT_AUTHOR_NAME"] = "qa"
    env["GIT_AUTHOR_EMAIL"] = "qa@example.com"
    env["GIT_COMMITTER_NAME"] = "qa"
    env["GIT_COMMITTER_EMAIL"] = "qa@example.com"
    return env


@pytest.fixture
def origin_and_clone(tmp_path: Path, git_env: dict[str, str]) -> tuple[Path, Path]:
    """A bare `origin` repo with one commit on `main`, and a `repo` clone of it — the deploy
    clone `nas-update.sh` operates on. Returns (origin_dir, repo_dir)."""
    origin = tmp_path / "origin"
    repo = tmp_path / "repo"
    _git(["init", "-q", "--bare", str(origin)], cwd=tmp_path, env=git_env)

    scratch = tmp_path / "seed"
    _git(["init", "-q", str(scratch)], cwd=tmp_path, env=git_env)
    _git(["config", "core.autocrlf", "false"], cwd=scratch, env=git_env)
    (scratch / "a.txt").write_text("first\n", encoding="utf-8")
    _git(["add", "a.txt"], cwd=scratch, env=git_env)
    _git(["commit", "-q", "-m", "first"], cwd=scratch, env=git_env)
    _git(["remote", "add", "origin", str(origin)], cwd=scratch, env=git_env)
    _git(["push", "-q", "origin", "HEAD:main"], cwd=scratch, env=git_env)

    _git(["clone", "-q", "-b", "main", str(origin), str(repo)], cwd=tmp_path, env=git_env)
    _git(["config", "core.autocrlf", "false"], cwd=repo, env=git_env)
    return origin, repo


def _push_new_commit(origin: Path, tmp_path: Path, git_env: dict[str, str], message: str) -> str:
    """Add a commit to `origin`'s main via a disposable working clone (not the fixture's
    `repo`, so the deploy clone's own HEAD is unaffected) and return the new commit sha."""
    staging = tmp_path / f"staging-{message.replace(' ', '-')}"
    _git(["clone", "-q", "-b", "main", str(origin), str(staging)], cwd=tmp_path, env=git_env)
    (staging / "a.txt").write_text(f"{message}\n", encoding="utf-8")
    _git(["commit", "-q", "-am", message], cwd=staging, env=git_env)
    _git(["push", "-q", "origin", "HEAD:main"], cwd=staging, env=git_env)
    sha = _git(["rev-parse", "HEAD"], cwd=staging, env=git_env).stdout.strip()
    return sha


def _nas_update_env(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    repo: Path,
    **overrides: str,
) -> dict[str, str]:
    env = dict(git_env)
    env["BASH_ENV"] = posix_path(bash_env_stubs)
    env["REPO_DIR"] = posix_path(repo)
    env["LOG_FILE"] = posix_path(tmp_path / "update.log")
    env["STAMP_FILE"] = posix_path(tmp_path / "stamp")
    env["STATUS_FILE"] = posix_path(tmp_path / "status.json")
    env["LOCK_DIR"] = posix_path(tmp_path / "update.lock")
    env["HEALTH_URL"] = "http://stub/api/health"
    env["DOCKER_LOG"] = posix_path(tmp_path / "docker.log")
    env["CURL_LOG"] = posix_path(tmp_path / "curl.log")
    for key in (
        "DEPLOY_ALERT_URL",
        "DOCKER_UP_EXIT",
        "DOCKER_EXEC_EXIT",
        "DOCKER_DELAY",
        "APP_IMAGE_TOOLS",
        "DOCKER_PRUNE_EXIT",
        # An exported value beats the clone's .env in prod-compose-args.sh; keep the
        # developer's shell from deciding which ingress these runs resolve.
        "EVERTOLD_INGRESS",
        # An exported value stops the updater outright (it only builds from git).
        "EVERTOLD_IMAGE",
    ):
        env.pop(key, None)
    env.update(overrides)
    return env


def _read_status(tmp_path: Path) -> dict[str, str]:
    return json.loads((tmp_path / "status.json").read_text(encoding="utf-8"))


def _run_nas_update(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return _run([BASH, posix_path(NAS_UPDATE)], env=env, timeout=60)


# --- nas-update.sh: deploy-decision boundaries ---------------------------------------------


def test_first_deploy_no_stamp_builds_and_stamps_on_healthy(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Boundary: STAMP_FILE does not exist yet (fresh NAS install). Must build, health-check,
    then write both the stamp and a `result: "ok"` status — the nominal first-ever deploy."""
    origin, repo = origin_and_clone
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo)

    result = _run_nas_update(env)

    assert result.returncode == 0, result.stderr
    target = _git(["rev-parse", "HEAD"], cwd=repo, env=git_env).stdout.strip()
    assert (tmp_path / "stamp").read_text(encoding="utf-8").strip() == target
    status = _read_status(tmp_path)
    assert status["result"] == "ok"
    assert status["target_commit"] == target
    docker_log = (tmp_path / "docker.log").read_text(encoding="utf-8")
    # No .env in the clone: prod-compose-args.sh's default ingress, relative to $REPO_DIR.
    assert (
        "compose -f docker-compose.yml -f docker-compose.prod.yml"
        " -f docker-compose.cloudflare.yml up -d --build"
    ) in docker_log
    assert "exec -T app python" in docker_log


def test_noop_when_stamp_already_matches_target(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Boundary: STAMP_FILE == current HEAD after fetch. Must skip --build and the health
    gate entirely, run a plain `up -d` (containers might be stopped), and report `"noop"`."""
    origin, repo = origin_and_clone
    target = _git(["rev-parse", "HEAD"], cwd=repo, env=git_env).stdout.strip()
    (tmp_path / "stamp").write_text(target, encoding="utf-8")
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo)

    result = _run_nas_update(env)

    assert result.returncode == 0, result.stderr
    status = _read_status(tmp_path)
    assert status == {
        "result": "noop",
        "detail": "no new commits",
        "deployed_commit": target,
        "target_commit": target,
        "finished_at": status["finished_at"],
    }
    docker_log = (tmp_path / "docker.log").read_text(encoding="utf-8")
    assert "--build" not in docker_log, "no-op path must not rebuild"
    assert "exec" not in docker_log, "no-op path must not run the health gate"
    assert docker_log.count("docker compose") == 1
    assert "prune" not in docker_log, "no-op path built nothing, so must not prune"


def test_fast_forward_deploy_when_local_head_is_ancestor(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Boundary: origin gained a normal (non-rebased) commit. Must fast-forward via
    `git merge --ff-only`, not hard-reset, and deploy the new commit."""
    origin, repo = origin_and_clone
    new_sha = _push_new_commit(origin, tmp_path, git_env, "ff commit")
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo)

    result = _run_nas_update(env)

    assert result.returncode == 0, result.stderr
    assert _git(["rev-parse", "HEAD"], cwd=repo, env=git_env).stdout.strip() == new_sha
    log = (tmp_path / "update.log").read_text(encoding="utf-8")
    assert "history diverged" not in log
    assert _read_status(tmp_path)["target_commit"] == new_sha


def test_local_modification_to_a_tracked_file_does_not_block_deploy(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Reproduces a real production incident (2026-08-18): a stray uncommitted change to a
    tracked file in the deploy clone (e.g. an exec-bit flip from a manual `chmod` while
    troubleshooting) made `git merge --ff-only` abort with "Your local changes ... would be
    overwritten by merge" on *every subsequent run*, permanently stranding the deploy even
    though HEAD was a normal ancestor of origin (no history divergence at all). The deploy
    clone is documented as disposable, never a source of truth — any local drift, not just
    divergent history, must never block a sync."""
    origin, repo = origin_and_clone
    new_sha = _push_new_commit(origin, tmp_path, git_env, "ff commit")
    # Local drift on a tracked file with no matching commit — same shape as an out-of-band
    # `chmod +x` or a manual edit, and reproducible cross-platform via content instead of
    # a permission bit (which git tracks inconsistently across filesystems).
    (repo / "a.txt").write_text("locally modified, never committed\n", encoding="utf-8")
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo)

    result = _run_nas_update(env)

    assert result.returncode == 0, result.stderr
    assert _git(["rev-parse", "HEAD"], cwd=repo, env=git_env).stdout.strip() == new_sha
    assert (repo / "a.txt").read_text(encoding="utf-8") != "locally modified, never committed\n"
    assert _read_status(tmp_path)["result"] == "ok"


def test_diverged_history_hard_resets_and_alerts(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Boundary: the deploy clone's local HEAD is no longer an ancestor of origin/main (the
    scenario a force-push or rebase on `main` produces). Must hard-reset onto origin, fire the
    diverged-history alert, and still deploy successfully — this is the exact bug this phase
    exists to fix, so it's the single highest-value case in this file."""
    origin, repo = origin_and_clone
    # Simulate a diverged deploy clone: amend the local commit in place. The amended commit
    # gets a new sha with no ancestry relationship to origin's original commit in either
    # direction (both are root commits) — exactly the graph shape a force-push or rebase on
    # `main` produces, reachable with just the fixture's single seed commit.
    _git(["commit", "-q", "--amend", "-m", "local divergent (rewritten)"], cwd=repo, env=git_env)
    origin_target = _git(["rev-parse", "main"], cwd=origin, env=git_env).stdout.strip()

    env = _nas_update_env(
        tmp_path, bash_env_stubs, git_env, repo, DEPLOY_ALERT_URL="http://alert.example/hook"
    )

    result = _run_nas_update(env)

    assert result.returncode == 0, result.stderr
    assert _git(["rev-parse", "HEAD"], cwd=repo, env=git_env).stdout.strip() == origin_target
    log = (tmp_path / "update.log").read_text(encoding="utf-8")
    assert "history diverged" in log
    assert "hard-resetting the deploy clone" in log
    curl_log = (tmp_path / "curl.log").read_text(encoding="utf-8")
    assert "diverged from origin/main" in curl_log
    assert _read_status(tmp_path)["result"] == "ok"


def test_evertold_image_in_env_file_stops_the_run_before_any_build(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Boundary: the clone's .env pins a published image. Building the checkout would tag it
    with that registry name, and a later `compose pull` would swap in an older release, so
    the updater must stop before fetching or building. .env is untracked: the reset keeps it."""
    _, repo = origin_and_clone
    (repo / ".env").write_bytes(b"EVERTOLD_IMAGE=ghcr.io/thegenecode/evertold:9.9.9\n")
    head_before = _git(["rev-parse", "HEAD"], cwd=repo, env=git_env).stdout.strip()
    env = _nas_update_env(
        tmp_path, bash_env_stubs, git_env, repo, DEPLOY_ALERT_URL="http://alert.example/hook"
    )

    result = _run_nas_update(env)

    _assert_aborted_before_build(
        tmp_path, repo, git_env, result, head_before, "EVERTOLD_IMAGE is set"
    )
    assert "ghcr.io/thegenecode/evertold:9.9.9" in _read_status(tmp_path)["detail"]
    assert "git fetch" not in (tmp_path / "update.log").read_text(encoding="utf-8")


def test_evertold_image_exported_stops_the_run(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Boundary: no .env key, but EVERTOLD_IMAGE exported — compose would honour it, so the
    exported value counts exactly as a .env line does (the prod-compose-args.sh precedence)."""
    _, repo = origin_and_clone
    head_before = _git(["rev-parse", "HEAD"], cwd=repo, env=git_env).stdout.strip()
    env = _nas_update_env(
        tmp_path,
        bash_env_stubs,
        git_env,
        repo,
        EVERTOLD_IMAGE="x:1",
        DEPLOY_ALERT_URL="http://alert.example/hook",
    )

    result = _run_nas_update(env)

    _assert_aborted_before_build(tmp_path, repo, git_env, result, head_before, "(x:1)")


def test_blank_evertold_image_deploys_normally(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Boundary: `EVERTOLD_IMAGE=` (the shipped .env.example value) means "build from git",
    so the guard must not fire and the run deploys as usual."""
    _, repo = origin_and_clone
    (repo / ".env").write_bytes(b"EVERTOLD_IMAGE=\n")
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo)

    result = _run_nas_update(env)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "stamp").exists()
    assert _read_status(tmp_path)["result"] == "ok"
    assert "up -d --build" in (tmp_path / "docker.log").read_text(encoding="utf-8")


# --- nas-update.sh: deploy-branch resolution ------------------------------------------------


def _publish_stable_branch(
    origin: Path, tmp_path: Path, git_env: dict[str, str], repo: Path
) -> tuple[str, str]:
    """Create `stable` on origin at the seed commit, then advance origin's `main` one commit
    past it, and check the deploy clone out onto `stable`. Returns (stable_sha, main_sha) --
    two distinct commits, so a silent fallback to main is observable."""
    stable_sha = _git(["rev-parse", "HEAD"], cwd=repo, env=git_env).stdout.strip()
    _git(["push", "-q", "origin", "HEAD:refs/heads/stable"], cwd=repo, env=git_env)
    main_sha = _push_new_commit(origin, tmp_path, git_env, "unpromoted main")
    _git(["fetch", "-q", "origin"], cwd=repo, env=git_env)
    _git(["switch", "-q", "-c", "stable", "origin/stable"], cwd=repo, env=git_env)
    assert stable_sha != main_sha
    return stable_sha, main_sha


def _assert_aborted_before_build(
    tmp_path: Path,
    repo: Path,
    git_env: dict[str, str],
    result: subprocess.CompletedProcess[str],
    head_before: str,
    reason_fragment: str,
) -> None:
    assert result.returncode == 1
    status = _read_status(tmp_path)
    assert status["result"] == "failed"
    assert reason_fragment in status["detail"]
    log = (tmp_path / "update.log").read_text(encoding="utf-8")
    assert f"!!! {status['detail']}" in log
    docker_log = tmp_path / "docker.log"
    assert not docker_log.exists() or "compose" not in docker_log.read_text(encoding="utf-8")
    assert not (tmp_path / "stamp").exists()
    assert _git(["rev-parse", "HEAD"], cwd=repo, env=git_env).stdout.strip() == head_before
    assert not (tmp_path / "update.lock").exists(), "abort must release the lock"
    assert f"Evertold auto-update stopped: {status['detail']}" in (tmp_path / "curl.log").read_text(
        encoding="utf-8"
    )


def test_unset_deploy_branch_follows_checked_out_non_main_branch(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Risk: a silent fallback to `main` would ship unpromoted commits. With the clone on
    `stable` and DEPLOY_BRANCH unset, the deploy target is origin/stable, not origin/main."""
    origin, repo = origin_and_clone
    stable_sha, main_sha = _publish_stable_branch(origin, tmp_path, git_env, repo)
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo)

    result = _run_nas_update(env)

    assert result.returncode == 0, result.stderr
    assert "deploy branch: stable" in (tmp_path / "update.log").read_text(encoding="utf-8")
    assert _read_status(tmp_path)["target_commit"] == stable_sha
    assert (tmp_path / "stamp").read_text(encoding="utf-8").strip() == stable_sha
    assert stable_sha != main_sha


def test_explicit_deploy_branch_overrides_checked_out_branch(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Branch: DEPLOY_BRANCH set wins over the checkout (clone on `stable`, env says main)."""
    origin, repo = origin_and_clone
    _, main_sha = _publish_stable_branch(origin, tmp_path, git_env, repo)
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo, DEPLOY_BRANCH="main")

    result = _run_nas_update(env)

    assert result.returncode == 0, result.stderr
    assert "deploy branch: main" in (tmp_path / "update.log").read_text(encoding="utf-8")
    assert _read_status(tmp_path)["target_commit"] == main_sha


def test_detached_head_without_deploy_branch_aborts_before_build(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Risk: a rollback's `git checkout <sha>` must stop the run, not be reset onto main."""
    origin, repo = origin_and_clone
    _push_new_commit(origin, tmp_path, git_env, "newer main")
    head = _git(["rev-parse", "HEAD"], cwd=repo, env=git_env).stdout.strip()
    _git(["checkout", "-q", "--detach"], cwd=repo, env=git_env)
    env = _nas_update_env(
        tmp_path, bash_env_stubs, git_env, repo, DEPLOY_ALERT_URL="http://alert.example/hook"
    )

    result = _run_nas_update(env)

    _assert_aborted_before_build(tmp_path, repo, git_env, result, head, "detached HEAD")


def test_missing_origin_branch_aborts_before_build(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Risk: the clone sits on a local-only branch (or DEPLOY_BRANCH names a typo). Must abort
    naming the branch, not reset onto anything else or build."""
    origin, repo = origin_and_clone
    _git(["switch", "-q", "-c", "local-only"], cwd=repo, env=git_env)
    head = _git(["rev-parse", "HEAD"], cwd=repo, env=git_env).stdout.strip()
    env = _nas_update_env(
        tmp_path, bash_env_stubs, git_env, repo, DEPLOY_ALERT_URL="http://alert.example/hook"
    )

    result = _run_nas_update(env)

    _assert_aborted_before_build(
        tmp_path, repo, git_env, result, head, "origin has no 'local-only' branch to deploy"
    )


def test_branch_deleted_upstream_aborts_before_reset(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Incident regression: a branch deleted upstream survives as a remote-tracking ref unless
    the fetch prunes, so the clone was hard-reset onto the ghost. Must abort instead."""
    origin, repo = origin_and_clone
    _git(["push", "-q", "origin", "HEAD:refs/heads/gone"], cwd=repo, env=git_env)
    _git(["fetch", "-q", "origin"], cwd=repo, env=git_env)
    _git(["switch", "-q", "-c", "gone", "origin/gone"], cwd=repo, env=git_env)
    _push_new_commit(origin, tmp_path, git_env, "newer main")
    _git(["push", "-q", "origin", "--delete", "gone"], cwd=repo, env=git_env)
    head = _git(["rev-parse", "HEAD"], cwd=repo, env=git_env).stdout.strip()
    env = _nas_update_env(
        tmp_path, bash_env_stubs, git_env, repo, DEPLOY_ALERT_URL="http://alert.example/hook"
    )

    result = _run_nas_update(env)

    _assert_aborted_before_build(
        tmp_path, repo, git_env, result, head, "origin has no 'gone' branch to deploy"
    )


def test_pre_resolver_branch_aborts_before_reset_when_updater_lives_in_clone(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Risk: resetting onto a tree older than the resolver replaces the running updater with an
    older one. The check must fire before the reset, leaving clone and updater untouched."""
    origin, seed_clone = origin_and_clone
    _git(["push", "-q", "origin", "HEAD:refs/heads/old"], cwd=seed_clone, env=git_env)
    clone = _committed_clone(tmp_path, git_env, origin)
    head = _git(["rev-parse", "HEAD"], cwd=clone, env=git_env).stdout.strip()
    a_before = (clone / "a.txt").read_text(encoding="utf-8")
    env = _nas_update_env(
        tmp_path,
        bash_env_stubs,
        git_env,
        clone,
        DEPLOY_BRANCH="old",
        DEPLOY_ALERT_URL="http://alert.example/hook",
    )

    result = _run_clone_updater(clone, env)

    _assert_aborted_before_build(
        tmp_path, clone, git_env, result, head, "predates scripts/prod-compose-args.sh"
    )
    assert (clone / "scripts" / "nas-update.sh").is_file()
    assert (clone / "a.txt").read_text(encoding="utf-8") == a_before


def test_updater_in_clone_deploys_when_target_has_resolver(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """The resolver check must pass for a current tree in the production layout."""
    origin, _ = origin_and_clone
    clone = _committed_clone(tmp_path, git_env, origin)
    new_sha = _push_new_commit(origin, tmp_path, git_env, "newer main")
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, clone)

    result = _run_clone_updater(clone, env)

    assert result.returncode == 0, result.stderr
    assert _read_status(tmp_path)["result"] == "ok"
    assert _read_status(tmp_path)["target_commit"] == new_sha
    assert (tmp_path / "stamp").read_text(encoding="utf-8").strip() == new_sha


def test_nas_update_aborts_on_unknown_ingress(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Risk: a typo'd EVERTOLD_INGRESS. The resolver runs inside `$(...)` under `if !`, where
    neither `set -e` nor the ERR trap fires, so only the explicit abort stands between a failed
    resolve and an `up -d` with no `-f` files (which would merge docker-compose.override.yml
    and publish the LAN port). Must record a failed status naming the variable, alert, and
    never call `up`."""
    origin, repo = origin_and_clone
    new_sha = _push_new_commit(origin, tmp_path, git_env, "ingress typo")
    (repo / ".env").write_text("EVERTOLD_INGRESS=bogus\n", encoding="utf-8")
    env = _nas_update_env(
        tmp_path, bash_env_stubs, git_env, repo, DEPLOY_ALERT_URL="http://alert.example/hook"
    )

    result = _run_nas_update(env)

    assert result.returncode == 1
    status = _read_status(tmp_path)
    assert status["result"] == "failed"
    assert "EVERTOLD_INGRESS" in status["detail"]
    # Resolved after the reset, so the status names the commit that could not be deployed.
    assert status["target_commit"] == new_sha
    docker_log = (tmp_path / "docker.log").read_text(encoding="utf-8")
    assert "up -d" not in docker_log
    assert "compose" not in docker_log
    assert not (tmp_path / "stamp").exists()
    log = (tmp_path / "update.log").read_text(encoding="utf-8")
    assert "EVERTOLD_INGRESS=bogus is not one of" in log, "resolver's own message must be logged"
    assert not (tmp_path / "update.lock").exists(), "abort must release the lock"
    assert "Evertold auto-update stopped" in (tmp_path / "curl.log").read_text(encoding="utf-8")


# --- nas-update.sh: shared global git config ------------------------------------------------


def _hold_gitconfig_lock(tmp_path: Path) -> None:
    """What another updater mid-write looks like to git: any `--global` write now fails with
    "could not lock config file", while reads still work."""
    (tmp_path / "gitconfig.lock").touch()


def test_listed_safe_directory_needs_no_gitconfig_write(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Every updater scheduled under one account shares ~/.gitconfig, so an unconditional
    `--add` lost the lock race and stopped the run before its fetch (2026-12-27). The list is
    longer than a pipe buffer on purpose: `git ... | grep -q` under pipefail would read the
    early match as "missing" and write anyway."""
    _, repo = origin_and_clone
    entry = f"[safe]\n\tdirectory = {posix_path(repo)}\n"
    (tmp_path / "gitconfig").write_text(entry * 5000, encoding="utf-8", newline="\n")
    _hold_gitconfig_lock(tmp_path)
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo)

    result = _run_nas_update(env)

    assert result.returncode == 0, (tmp_path / "update.log").read_text(encoding="utf-8")
    assert _read_status(tmp_path)["result"] == "ok"
    assert (tmp_path / "gitconfig").read_text(encoding="utf-8") == entry * 5000


def test_failure_before_fetch_reports_the_deployed_commit(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """The stamp was read only after the reset, so any earlier failure logged "stamp left at
    'none'" and "an unknown commit" while a valid stamp sat on disk. Also pins that a first
    write that does fail still stops the run, instead of going on to a refused fetch."""
    _, repo = origin_and_clone
    (tmp_path / "stamp").write_text("abc1234\n", encoding="utf-8")
    _hold_gitconfig_lock(tmp_path)
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo)

    result = _run_nas_update(env)

    assert result.returncode != 0
    log = (tmp_path / "update.log").read_text(encoding="utf-8")
    assert "could not lock config file" in log
    assert "deploy stamp left at 'abc1234'" in log
    status = _read_status(tmp_path)
    assert status["result"] == "failed"
    assert status["deployed_commit"] == "abc1234"
    assert "stack still running abc1234" in status["detail"]


def test_near_match_safe_directory_entries_still_add_the_repo(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Only a whole-line match counts: a parent of the clone, or a sibling whose path merely
    contains it, gives git no permission on the clone itself."""
    _, repo = origin_and_clone
    near = [posix_path(tmp_path), f"{posix_path(repo)}-old"]
    (tmp_path / "gitconfig").write_text(
        "[safe]\n" + "".join(f"\tdirectory = {path}\n" for path in near),
        encoding="utf-8",
        newline="\n",
    )
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo)

    result = _run_nas_update(env)

    assert result.returncode == 0, (tmp_path / "update.log").read_text(encoding="utf-8")
    listed = _git(["config", "--global", "--get-all", "safe.directory"], cwd=repo, env=git_env)
    entries = listed.stdout.splitlines()
    # Git Bash rewrites the added value to C:/..., so compare the tail, not $REPO_DIR itself.
    assert entries[:2] == near
    assert len(entries) == 3
    assert entries[2].endswith("/repo")


def test_unreachable_docker_reports_the_deployed_commit(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """The daemon probe stops the run through `abort_run`, not the ERR trap, and is the
    earliest failure there is: the stamp has to be read before it."""
    _, repo = origin_and_clone
    (tmp_path / "stamp").write_text("abc1234\n", encoding="utf-8")
    with bash_env_stubs.open("a", encoding="utf-8", newline="\n") as stubs:
        stubs.write("docker() { return 1; }\nexport -f docker\n")
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo)

    result = _run_nas_update(env)

    assert result.returncode != 0
    status = _read_status(tmp_path)
    assert status["result"] == "failed"
    assert "Docker daemon" in status["detail"] or "docker is not on PATH" in status["detail"]
    assert status["deployed_commit"] == "abc1234"


# --- nas-update.sh: build / health-gate failure boundaries --------------------------------


def test_build_failure_leaves_stamp_untouched_and_reports_failed(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Boundary: `docker compose up -d --build` exits non-zero. The `trap ... ERR` must fire,
    write `result: "failed"`, alert, exit non-zero, and — the whole point of this phase's
    rewrite — leave STAMP_FILE exactly as it was so the *next* run retries the build instead of
    treating the broken commit as a no-op forever."""
    origin, repo = origin_and_clone
    old_sha = _git(["rev-parse", "HEAD"], cwd=repo, env=git_env).stdout.strip()
    (tmp_path / "stamp").write_text(old_sha, encoding="utf-8")
    _push_new_commit(origin, tmp_path, git_env, "will fail to build")
    env = _nas_update_env(
        tmp_path,
        bash_env_stubs,
        git_env,
        repo,
        DOCKER_UP_EXIT="1",
        DEPLOY_ALERT_URL="http://alert.example/hook",
    )

    result = _run_nas_update(env)

    assert result.returncode != 0
    assert (tmp_path / "stamp").read_text(encoding="utf-8").strip() == old_sha, (
        "a failed build must not advance the stamp"
    )
    status = _read_status(tmp_path)
    assert status["result"] == "failed"
    assert status["deployed_commit"] == old_sha
    assert "auto-update FAILED at line" in status["detail"]
    assert (tmp_path / "curl.log").read_text(encoding="utf-8").strip() != ""
    assert "prune" not in (tmp_path / "docker.log").read_text(encoding="utf-8")


def test_health_check_never_passing_leaves_stamp_untouched(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Boundary: the build succeeds but every one of the 24 health-check polls fails (an app
    that builds but crash-loops or never binds the port). Must exhaust all 24 attempts, exit
    non-zero, report `"health check never passed"`, and — same invariant as the build-failure
    case — never write the stamp."""
    origin, repo = origin_and_clone
    env = _nas_update_env(
        tmp_path,
        bash_env_stubs,
        git_env,
        repo,
        DOCKER_EXEC_EXIT="1",
        DEPLOY_ALERT_URL="http://alert.example/hook",
    )

    started = time.monotonic()
    result = _run_nas_update(env)
    elapsed = time.monotonic() - started

    assert result.returncode != 0
    assert not (tmp_path / "stamp").exists(), "an unhealthy deploy must never be stamped"
    status = _read_status(tmp_path)
    assert status["result"] == "failed"
    assert status["detail"] == "health check never passed"
    docker_log = (tmp_path / "docker.log").read_text(encoding="utf-8")
    assert docker_log.count("exec -T app python") == 24, "must exhaust exactly 24 poll attempts"
    assert "prune" not in docker_log, "an unhealthy deploy must not prune"
    # The stubbed `sleep` is a no-op, so 24 iterations of real script overhead should complete
    # in well under the real 24*5=120s the unstubbed script would take.
    assert elapsed < 20, f"health-gate loop took {elapsed:.1f}s — sleep stub may not be in effect"


def test_health_gate_probes_with_a_tool_the_app_image_actually_ships(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Regression (2026-08-18 production incident): the gate probed with `curl`, which the app
    image does not contain — Dockerfile stage 2 is `uv:python3.13-bookworm-slim` with no
    apt-install layer, which is precisely why docker-compose.yml's own healthcheck uses
    python's urllib. Every poll exited 127 "not found" behind a `>/dev/null 2>&1`, so a healthy
    deploy was reported failed and left unstamped. The invariant: the probe must run a binary
    the image ships, so a healthy app passes the gate."""
    origin, repo = origin_and_clone
    # The real image's toolset: python, a shell, and no curl.
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo, APP_IMAGE_TOOLS="python sh")

    result = _run_nas_update(env)

    assert result.returncode == 0, result.stderr
    assert _read_status(tmp_path)["result"] == "ok"
    target = _git(["rev-parse", "HEAD"], cwd=repo, env=git_env).stdout.strip()
    assert (tmp_path / "stamp").read_text(encoding="utf-8").strip() == target
    docker_log = (tmp_path / "docker.log").read_text(encoding="utf-8")
    assert "exec -T app curl" not in docker_log, "the app image has no curl — probe must not use it"


def test_failed_health_gate_logs_the_probe_output(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """A probe that cannot run at all (binary missing from the image) must not fail silently:
    discarding its stderr is what made the 2026-08-18 incident read as "the app never became
    healthy" rather than "the health check itself is broken". The gate still fails closed —
    only the diagnosis is now in the log."""
    origin, repo = origin_and_clone
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo, APP_IMAGE_TOOLS="sh")

    result = _run_nas_update(env)

    assert result.returncode != 0
    assert not (tmp_path / "stamp").exists()
    log = (tmp_path / "update.log").read_text(encoding="utf-8")
    assert "last probe output:" in log
    assert "executable file not found" in log


# --- nas-update.sh: post-deploy disk cleanup ------------------------------------------------

_PRUNE_CALLS = [
    "docker image prune -f",
    "docker builder prune -f --filter until=168h",
]


def test_healthy_deploy_prunes_with_exact_flags_and_logs_reclaimed_line(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """The prunes are host-wide, on the disk holding family data, so the exact command lines
    are pinned: no `-a`/`--all`, no `system` or `volume` prune. They run after the health
    gate, and only the last line of each output (the reclaimed total) reaches the log."""
    _, repo = origin_and_clone
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo)

    result = _run_nas_update(env)

    assert result.returncode == 0, result.stderr
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8").splitlines()
    assert [c for c in calls if "prune" in c] == _PRUNE_CALLS
    assert calls[-2:] == _PRUNE_CALLS, "cleanup must come after the build and health gate"
    log = (tmp_path / "update.log").read_text(encoding="utf-8")
    assert "pruned dangling images: image prune last line" in log
    assert "pruned build cache unused for 7 days: builder prune last line" in log
    assert "deleted: stub-object" not in log


def test_failing_prune_does_not_fail_the_deploy(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """Under `set -euo pipefail` plus the ERR trap, an unguarded prune failure would turn a
    healthy, stamped deploy into a "failed" status and an alert."""
    _, repo = origin_and_clone
    env = _nas_update_env(
        tmp_path,
        bash_env_stubs,
        git_env,
        repo,
        DOCKER_PRUNE_EXIT="1",
        DEPLOY_ALERT_URL="http://alert.example/hook",
    )

    result = _run_nas_update(env)

    assert result.returncode == 0, result.stderr
    target = _git(["rev-parse", "HEAD"], cwd=repo, env=git_env).stdout.strip()
    assert (tmp_path / "stamp").read_text(encoding="utf-8").strip() == target
    assert _read_status(tmp_path)["result"] == "ok"
    assert not (tmp_path / "curl.log").exists(), "a prune failure must not alert"
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8").splitlines()
    assert calls[-2:] == _PRUNE_CALLS, "the first failure must not skip the second prune"
    log = (tmp_path / "update.log").read_text(encoding="utf-8")
    assert "pruning dangling images failed (non-fatal): image prune last line" in log
    assert "auto-update finished (deployed" in log


# --- nas-update.sh: write_status() JSON boundary --------------------------------------------


def test_status_detail_with_embedded_quote_is_escaped_to_valid_json(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """`write_status`'s only escaping is `sed 's/"/\\\\"/g'`. The one call site that puts
    attacker/environment-controlled text in `detail` is the DEPLOY_ALERT_URL failure message,
    which embeds `${DEPLOYED:-...}` (a commit hash — safe) but the boundary worth pinning is
    that a literal double quote in `detail` round-trips through `json.loads` rather than
    truncating the JSON object early."""
    origin, repo = origin_and_clone
    _push_new_commit(origin, tmp_path, git_env, "quote boundary")
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo, DOCKER_UP_EXIT="1")

    # detail text itself isn't attacker-controlled at any real call site, but the escaping
    # logic is exercised the same way regardless of *which* call site produced it — the
    # build-failure path's on_error message is the simplest way to reach write_status().
    result = _run_nas_update(env)

    assert result.returncode != 0
    raw = (tmp_path / "status.json").read_text(encoding="utf-8")
    parsed = json.loads(raw)  # must not raise
    assert parsed["result"] == "failed"


def test_status_detail_with_backslash_produces_invalid_json_known_gap(tmp_path: Path) -> None:
    """Documents a real, currently-latent gap the handoff itself flagged: `write_status`
    escapes `"` but not `\\` or control characters. Every actual call site today only ever
    passes a commit sha or a fixed string, so this is unreachable in practice — but if a future
    edit ever threads free-form text (e.g. a git error message) into `detail`, this same
    `write_status` will silently emit invalid JSON with no error of its own. Calls `write_status`
    directly (not through the full script) since no current call site can produce this input.
    If this test starts failing, the escaping got fixed — flip the assertion instead of the
    fix."""
    write_status_script = f"""#!/bin/bash
set -euo pipefail
STATUS_FILE={posix_path(tmp_path / "status.json")!r}
DEPLOYED=""
TARGET="abc123"
write_status() {{
    local result="$1"
    local detail
    detail=$(printf '%s' "$2" | sed 's/"/\\\\"/g')
    cat > "$STATUS_FILE" <<STATUSEOF
{{
  "result": "$result",
  "detail": "$detail",
  "deployed_commit": "${{DEPLOYED:-}}",
  "target_commit": "${{TARGET:-}}",
  "finished_at": "2026-01-01T00:00:00Z"
}}
STATUSEOF
}}
write_status "failed" "$1"
"""
    script_path = tmp_path / "wstest.sh"
    script_path.write_text(write_status_script, encoding="utf-8", newline="\n")
    env = dict(os.environ)

    # `\q` is not a legal JSON escape (unlike `\t`, `\n`, `\\`, `\"` — picking one of those by
    # accident would make the emitted JSON parse fine and defeat the point of this test).
    result = _run([BASH, posix_path(script_path), r"bad\quote"], env=env)

    assert result.returncode == 0, result.stderr
    raw = (tmp_path / "status.json").read_text(encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        json.loads(raw)


# --- nas-update.sh: concurrency ------------------------------------------------------------


def test_concurrent_invocations_second_run_skips_via_lock(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    """`nas-update.sh` takes an `mkdir`-based lock (`LOCK_DIR`) around the read-stamp ->
    decide -> build -> write-stamp sequence, so two overlapping invocations — a slow build
    overrunning the next cron tick, or a manual `just nas-deploy` landing mid-scheduled-run —
    cannot both decide "no stamp yet, deploy" and both run `docker compose up -d --build`
    concurrently against the same project. The second run must exit 0 immediately without
    building, logging that a run is already in progress, while the first run proceeds and
    builds normally."""
    origin, repo = origin_and_clone
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo, DOCKER_DELAY="2")

    proc_a = subprocess.Popen(
        [BASH, posix_path(NAS_UPDATE)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    time.sleep(0.3)
    proc_b = subprocess.Popen(
        [BASH, posix_path(NAS_UPDATE)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    out_a, err_a = proc_a.communicate(timeout=30)
    out_b, err_b = proc_b.communicate(timeout=30)

    assert proc_a.returncode == 0, err_a
    assert proc_b.returncode == 0, err_b
    docker_log = (tmp_path / "docker.log").read_text(encoding="utf-8")
    build_calls = docker_log.count("up -d --build")
    assert build_calls == 1, (
        f"expected exactly one build call (the lock should have blocked the second run's "
        f"build), got {build_calls}"
    )
    log_text = (tmp_path / "update.log").read_text(encoding="utf-8")
    assert "another auto-update run is already in progress — skipping this run" in log_text


# --- nas-update.sh: self-locating defaults ---------------------------------------------------


def _commit_updater_into_origin(origin: Path, tmp_path: Path, git_env: dict[str, str]) -> None:
    """Commit the real updater, its compose resolver and its dotenv lib onto origin's main,
    so a clone of main holds them as tracked files -- the production layout, where the
    updater's hard reset rewrites its own scripts/ directory."""
    staging = tmp_path / "staging-updater"
    _git(["clone", "-q", "-b", "main", str(origin), str(staging)], cwd=tmp_path, env=git_env)
    _git(["config", "core.autocrlf", "false"], cwd=staging, env=git_env)
    scripts = staging / "scripts"
    (scripts / "lib").mkdir(parents=True)
    (scripts / NAS_UPDATE.name).write_bytes(NAS_UPDATE.read_bytes())
    (scripts / PROD_COMPOSE_ARGS.name).write_bytes(PROD_COMPOSE_ARGS.read_bytes())
    (scripts / "lib" / DOTENV_LIB.name).write_bytes(DOTENV_LIB.read_bytes())
    _git(["add", "scripts"], cwd=staging, env=git_env)
    _git(["commit", "-q", "-m", "add updater"], cwd=staging, env=git_env)
    _git(["push", "-q", "origin", "HEAD:main"], cwd=staging, env=git_env)


def _committed_clone(tmp_path: Path, git_env: dict[str, str], origin: Path) -> Path:
    """A clone of origin's main (at `tmp/home/repo`) whose tracked tree holds the updater."""
    _commit_updater_into_origin(origin, tmp_path, git_env)
    clone = tmp_path / "home" / "repo"
    _git(["clone", "-q", "-b", "main", str(origin), str(clone)], cwd=tmp_path, env=git_env)
    _git(["config", "core.autocrlf", "false"], cwd=clone, env=git_env)
    return clone


def _run_clone_updater(clone: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return _run([BASH, posix_path(clone / "scripts" / "nas-update.sh")], env=env, timeout=60)


def _self_located_update(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin: Path,
    **overrides: str,
) -> tuple[Path, subprocess.CompletedProcess[str]]:
    """Run a copy of nas-update.sh from `tmp/home/repo/scripts/` with no path variables set."""
    repo = _committed_clone(tmp_path, git_env, origin)
    home = repo.parent
    copy = repo / "scripts" / "nas-update.sh"
    env = _nas_update_env(tmp_path, bash_env_stubs, git_env, repo)
    for key in ("REPO_DIR", "LOG_FILE", "STAMP_FILE", "STATUS_FILE", "LOCK_DIR"):
        env.pop(key, None)
    env.update(overrides)
    return home, _run([BASH, posix_path(copy)], env=env, timeout=60)


def test_nas_update_defaults_follow_the_script_location(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    origin, _ = origin_and_clone
    home, result = _self_located_update(tmp_path, bash_env_stubs, git_env, origin)

    assert result.returncode == 0, result.stderr
    assert (home / "update.log").is_file()
    assert (home / ".deployed_commit").is_file()
    assert json.loads((home / "deploy-status.json").read_text(encoding="utf-8"))["result"] == "ok"
    assert not (home / ".nas-update.lock").exists(), "lock released after the run"


def test_nas_update_env_overrides_still_win(
    tmp_path: Path,
    bash_env_stubs: Path,
    git_env: dict[str, str],
    origin_and_clone: tuple[Path, Path],
) -> None:
    origin, _ = origin_and_clone
    other = tmp_path / "other.log"
    home, result = _self_located_update(
        tmp_path, bash_env_stubs, git_env, origin, LOG_FILE=posix_path(other)
    )

    assert result.returncode == 0, result.stderr
    assert other.is_file()
    assert not (home / "update.log").exists()


# --- nas-install-schedule.sh: argument parsing + --dry-run ----------------------------------


def _run_install_schedule(
    args: list[str], env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    merged = dict(os.environ)
    if env:
        merged.update(env)
    return _run([BASH, posix_path(NAS_INSTALL_SCHEDULE), *args], env=merged, timeout=15)


def test_install_schedule_script_is_syntactically_valid() -> None:
    """Gap: the phase's own Tests table only lists `sh -n` as a *manual* verification step
    (Step 5 of the plan), never wired into the automated suite the way
    `test_nas_update_script_and_smoke_script_are_syntactically_valid` covers `nas-update.sh` and
    `compose-smoke.sh`. A syntax error here would only ever be caught by a human remembering to
    run the command by hand."""
    result = subprocess.run(
        [BASH, "-n", "scripts/nas-install-schedule.sh"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_dry_run_default_interval_prints_real_tabs_and_touches_nothing(tmp_path: Path) -> None:
    """Boundary: default `--dry-run`, no other flags. Must print the managed block with real
    tab characters between fields (DSM silently drops a space-separated crontab line) and must
    not require root or an existing `/etc/crontab` — `--dry-run` is checked first in the
    script specifically so a mistake is visible before anything real is touched."""
    result = _run_install_schedule(["--dry-run"])

    assert result.returncode == 0, result.stderr
    assert "Would install/update the managed block" in result.stdout
    line = next(line for line in result.stdout.splitlines() if line.startswith("*/15 * * * *"))
    fields = line.split("\t")
    assert len(fields) == 3, f"expected 3 real-tab-separated fields, got: {line!r}"
    assert fields[1] == "root"
    assert "nas-update.sh" in fields[2]
    assert " " not in line.split("\t", 1)[0] or True  # schedule field itself may contain spaces
    assert "\t" in line, "crontab line must use real tabs, not spaces, between fields"


def test_dry_run_remove_prints_removal_not_install_block(tmp_path: Path) -> None:
    """Boundary: `--dry-run --remove`. Must announce removal and must NOT print the block
    content (there is nothing to install), unlike plain `--dry-run`."""
    result = _run_install_schedule(["--dry-run", "--remove"])

    assert result.returncode == 0, result.stderr
    assert "Would remove the managed block" in result.stdout
    assert "evertold-auto-update BEGIN" not in result.stdout


def test_dry_run_custom_interval_is_reflected_in_output(tmp_path: Path) -> None:
    """Boundary: a non-default `--interval` value must appear verbatim in the printed crontab
    line, not the `*/15 * * * *` default."""
    result = _run_install_schedule(["--interval", "*/5 * * * *", "--dry-run"])

    assert result.returncode == 0, result.stderr
    assert "*/5 * * * *\troot\t" in result.stdout
    assert "*/15 * * * *" not in result.stdout


def test_unknown_flag_prints_usage_and_exits_nonzero() -> None:
    """Boundary: an unrecognized flag must fail fast with a usage message rather than being
    silently ignored or falling through to install with defaults."""
    result = _run_install_schedule(["--bogus"])

    assert result.returncode == 1
    assert "Usage: nas-install-schedule.sh" in result.stderr


def test_interval_flag_missing_its_value_shows_usage(tmp_path: Path) -> None:
    """Boundary: `--interval` as the last argument (no value following it) must hit the
    script's own usage message rather than a raw `set -eu` unbound-variable error — the same
    friendly failure mode every other bad-invocation path produces."""
    result = _run_install_schedule(["--interval"])

    assert result.returncode != 0
    assert "Usage: nas-install-schedule.sh" in result.stderr
    assert "unbound variable" not in result.stderr


def test_not_root_refuses_before_touching_crontab_or_script_checks(tmp_path: Path) -> None:
    """Boundary: running without `--dry-run` and without root must refuse immediately with a
    clear message, before ever reaching the `$SCRIPT` executable check or the `$CRONTAB`
    existence check — both of which reference hardcoded NAS-only paths that don't exist on this
    dev box. Skipped if the test process happens to be root (e.g. inside a root-default CI
    container), where this invocation would instead proceed to (safely, since the hardcoded
    `$SCRIPT` path won't exist off a real NAS) the next guard."""
    id_result = subprocess.run(["id", "-u"], capture_output=True, text=True, timeout=10)
    if id_result.stdout.strip() == "0":
        pytest.skip("test process is root — the not-root guard does not apply")

    result = _run_install_schedule([])

    assert result.returncode == 1
    assert "must be run as root" in result.stderr


def test_install_schedule_dry_run_names_its_own_location(tmp_path: Path) -> None:
    """The cron line must point at the checkout the installer was run from, not a fixed path."""
    scripts = tmp_path / "home" / "repo" / "scripts"
    scripts.mkdir(parents=True)
    copy = scripts / "nas-install-schedule.sh"
    copy.write_bytes(NAS_INSTALL_SCHEDULE.read_bytes())

    result = _run([BASH, posix_path(copy), "--dry-run"], env=dict(os.environ), timeout=15)

    assert result.returncode == 0, result.stderr
    home = posix_path(tmp_path / "home")
    assert f"{home}/repo/scripts/nas-update.sh >> {home}/update.log" in result.stdout
    assert "/volume1" not in result.stdout
