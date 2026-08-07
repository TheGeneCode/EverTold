"""Boundary tests for the ops-backups-deploy Phase 1 compose layout.

No application code changed in that phase (see `plans/ops-backups-deploy/
ops-backups-deploy-phase-01.md`), so there is no importable Python unit under test. The
thing worth regression-protecting is the *tunnel-only invariant* itself: production must
never publish a port, and `docker-compose.prod.yml` must refuse to start without
`CLOUDFLARE_TUNNEL_TOKEN`. Both are enforced only by which `-f` flags an operator happens to
type, so they are exactly the kind of thing that silently regresses when phase 4 or 7 adds
another compose file. These tests shell out to the real `docker compose config` parser
(no daemon required) so a future edit that reintroduces a published port, or loosens the
required-token guard, fails CI instead of being caught on the NAS.

Isolated from the developer's real `.env` via `--env-file` pointed at a `tmp_path` file, so
no test here ever reads or writes the repo-root `.env`.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(
    shutil.which("docker") is None,
    reason="docker CLI not available in this environment",
)


def _run_compose(args: list[str], env_file: Path) -> subprocess.CompletedProcess[str]:
    """Run `docker compose --env-file <env_file> <args>` from the repo root.

    `docker compose config` only parses and interpolates the YAML — it never touches the
    daemon — so this works even when Docker Desktop's engine isn't running (as on this dev
    box; see the phase-01 handoff).
    """
    return subprocess.run(
        ["docker", "compose", "--env-file", str(env_file), *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@pytest.fixture
def empty_env_file(tmp_path: Path) -> Path:
    """An env file with no keys at all — the "token entirely unset" boundary."""
    f = tmp_path / "empty.env"
    f.write_text("", encoding="utf-8")
    return f


@pytest.fixture
def token_env_file(tmp_path: Path) -> Path:
    """An env file with a well-formed, non-empty token — the nominal production case."""
    f = tmp_path / "token.env"
    f.write_text("CLOUDFLARE_TUNNEL_TOKEN=qa-test-token-value\n", encoding="utf-8")
    return f


def test_dev_bare_compose_publishes_override_port_and_has_no_cloudflared(
    empty_env_file: Path,
) -> None:
    """Bare `docker compose` (base + auto-merged override) must keep working for `just
    smoke` and local dev: it publishes 8081 and never pulls in the prod-only cloudflared
    service."""
    result = _run_compose(["config"], empty_env_file)

    assert result.returncode == 0, result.stderr
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load(result.stdout)
    app_ports = doc["services"]["app"].get("ports", [])
    assert any(p.get("published") == "8081" for p in app_ports), (
        f"dev override should publish 8081, got ports={app_ports}"
    )
    assert "cloudflared" not in doc["services"]


def test_base_file_alone_publishes_no_port_and_has_no_cloudflared(
    empty_env_file: Path,
) -> None:
    """`-f docker-compose.yml` with no override and no prod file is a real operator
    mistake (neither dev-reachable nor tunnel-reachable) that the split makes possible.
    Pinning this "locked out" shape so it stays a conscious tradeoff, not a surprise."""
    result = _run_compose(["-f", "docker-compose.yml", "config"], empty_env_file)

    assert result.returncode == 0, result.stderr
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load(result.stdout)
    assert "ports" not in doc["services"]["app"]
    assert "cloudflared" not in doc["services"]


def test_prod_compose_with_token_set_publishes_no_port(token_env_file: Path) -> None:
    """The core tunnel-only assertion (the plan calls this "the one that must never
    regress"): with a valid token, the prod pair parses clean and `app` has no `ports` key
    at all — structural, not a string search, so it can't be fooled by an unrelated env
    value that happens to contain "8081" (e.g. `EVERTOLD_PUBLIC_BASE_URL`)."""
    result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config"],
        token_env_file,
    )

    assert result.returncode == 0, result.stderr
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load(result.stdout)
    assert "ports" not in doc["services"]["app"]
    assert doc["services"]["cloudflared"]["environment"]["TUNNEL_TOKEN"] == ("qa-test-token-value")


def test_prod_compose_token_unset_fails_with_guard_message(empty_env_file: Path) -> None:
    """`${CLOUDFLARE_TUNNEL_TOKEN:?...}` must fail at parse time, not let cloudflared
    crash-loop at runtime against an empty token."""
    result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config", "-q"],
        empty_env_file,
    )

    assert result.returncode != 0
    assert "set CLOUDFLARE_TUNNEL_TOKEN in .env" in result.stderr


def test_prod_compose_token_empty_string_fails_same_as_unset(tmp_path: Path) -> None:
    """Boundary: the key present but with an empty value (e.g. a fresh `cp .env.example
    .env` nobody has filled in yet) must be treated the same as fully unset."""
    env_file = tmp_path / "blank.env"
    env_file.write_text("CLOUDFLARE_TUNNEL_TOKEN=\n", encoding="utf-8")

    result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config", "-q"],
        env_file,
    )

    assert result.returncode != 0
    assert "set CLOUDFLARE_TUNNEL_TOKEN in .env" in result.stderr


def test_prod_compose_token_whitespace_only_fails_same_as_unset(tmp_path: Path) -> None:
    """Boundary: a value that is only whitespace (a plausible paste mistake — copying the
    token but grabbing a leading/trailing space instead) must also trip the guard rather
    than silently starting cloudflared with a blank credential."""
    env_file = tmp_path / "whitespace.env"
    env_file.write_text("CLOUDFLARE_TUNNEL_TOKEN=   \n", encoding="utf-8")

    result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config", "-q"],
        env_file,
    )

    assert result.returncode != 0
    assert "set CLOUDFLARE_TUNNEL_TOKEN in .env" in result.stderr


def test_prod_compose_token_with_surrounding_whitespace_is_trimmed_and_accepted(
    tmp_path: Path,
) -> None:
    """Companion to the whitespace-only case: a *real* token with incidental
    leading/trailing whitespace around it must still be accepted, with the whitespace
    stripped rather than baked into the credential compose hands to cloudflared."""
    env_file = tmp_path / "padded.env"
    env_file.write_text("CLOUDFLARE_TUNNEL_TOKEN=  abc123  \n", encoding="utf-8")

    result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config"],
        env_file,
    )

    assert result.returncode == 0, result.stderr
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load(result.stdout)
    assert doc["services"]["cloudflared"]["environment"]["TUNNEL_TOKEN"] == "abc123"


def test_explicitly_chaining_override_with_prod_reintroduces_the_port(
    token_env_file: Path,
) -> None:
    """Documents a real gap, not a regression to fix here: the tunnel-only invariant is
    enforced by which files an operator happens to pass with `-f`, not by anything in the
    compose files themselves. `docker-compose.yml`'s header comment says naming files with
    `-f` "suppresses the override entirely" — true only for the *documented* two-file prod
    command. If an operator (or a copy-pasted command, or shell history) explicitly adds
    `docker-compose.override.yml` back into the `-f` chain alongside the prod file, nothing
    stops port 8081 from publishing even with a valid token. Every actual invocation this
    phase ships (justfile recipes, DEPLOY.md, VPS-MIGRATION.md, nas-update.sh) only ever
    uses the documented two-file pair, so this is a latent footgun rather than a live bug —
    pinned here so it's a conscious, visible tradeoff instead of a surprise."""
    result = _run_compose(
        [
            "-f",
            "docker-compose.yml",
            "-f",
            "docker-compose.override.yml",
            "-f",
            "docker-compose.prod.yml",
            "config",
        ],
        token_env_file,
    )

    assert result.returncode == 0, result.stderr
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load(result.stdout)
    app_ports = doc["services"]["app"].get("ports", [])
    assert any(p.get("published") == "8081" for p in app_ports), (
        "expected the known gap (override port survives when explicitly chained after "
        "prod) — if this now fails, the gap has been closed and this test's docstring "
        "should be updated instead of the assertion relaxed"
    )


def test_nas_update_script_and_smoke_script_are_syntactically_valid() -> None:
    """`scripts/nas-update.sh` runs unattended on the NAS with no human watching stdout — a
    syntax error there is only ever discovered by a failed auto-update at 3am. Cheap to
    catch here for both scripts this phase touched."""
    for script in ("scripts/nas-update.sh", "scripts/compose-smoke.sh"):
        # A relative path with cwd=REPO_ROOT, not an absolute Windows path: on this repo's
        # Windows dev box "bash" resolves to Git Bash / MSYS, whose argv parsing mangles a
        # literal "C:\...\script.sh" (backslashes read as escapes) even though the same
        # command works fine given a POSIX-style relative path.
        #
        # 30s, not 10s: MSYS's fork/exec emulation is slow under contention, and a full
        # `pytest -n auto` run has dozens of workers spawning subprocesses concurrently —
        # this call passed in isolation but timed out at 10s in the full parallel suite.
        result = subprocess.run(
            ["bash", "-n", script],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert result.returncode == 0, f"{script}: {result.stderr}"


def test_env_example_defines_cloudflare_token_exactly_once() -> None:
    """Regression for a deliberate decision recorded in the phase-01 handoff: the new
    production section must not duplicate `EVERTOLD_PUBLIC_BASE_URL` /
    `EVERTOLD_COOKIE_SECURE`, which already exist earlier in the file. A duplicate dotenv
    key is confusing (the file's own house style is one comment directly above one key) and
    whichever definition dotenv parsers honor last silently wins over the other's comment."""
    content = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    lines = content.splitlines()

    for key in ("CLOUDFLARE_TUNNEL_TOKEN", "EVERTOLD_PUBLIC_BASE_URL", "EVERTOLD_COOKIE_SECURE"):
        occurrences = [line for line in lines if line.startswith(f"{key}=")]
        assert len(occurrences) == 1, f"{key} should be defined exactly once, found {occurrences}"


def test_env_example_has_no_inline_comment_on_new_token_line() -> None:
    """House rule (`CLAUDE.md`): no inline `#` comments on `.env` keys — dotenv parsers
    treat everything after `=` as the literal value, so `KEY=value  # comment` would ship
    the comment text as part of the secret."""
    content = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    for line in content.splitlines():
        if line.startswith("CLOUDFLARE_TUNNEL_TOKEN="):
            assert "#" not in line, f"inline comment on a dotenv key line: {line!r}"
