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

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

pytestmark = [
    pytest.mark.ops,
    pytest.mark.skipif(
        shutil.which("docker") is None,
        reason="docker CLI not available in this environment",
    ),
]


@pytest.fixture(autouse=True, scope="module")
def _ensure_repo_root_env_file() -> None:
    """`docker-compose.yml`'s `app` service has `env_file: - .env`, which compose resolves
    relative to the repo root independently of the `--env-file` CLI flag these tests use for
    value isolation — `docker compose config` refuses to even parse the YAML if that file is
    missing. A real dev checkout always has one (gitignored, copied from `.env.example`), but
    CI's fresh checkout does not. Mirrors the non-destructive `cp -n .env.example .env` that
    `scripts/compose-smoke.sh` already does, so a developer's real `.env` is never touched."""
    env_path = REPO_ROOT / ".env"
    if not env_path.exists():
        shutil.copyfile(REPO_ROOT / ".env.example", env_path)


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
    """An env file with every var the prod compose pair requires set — the nominal
    production case. Phase 4 added three more required guards (`LITESTREAM_REPLICA_PATH`,
    `RESTIC_REPOSITORY`, `RESTIC_PASSWORD_FILE`) alongside the phase-1 token; this fixture
    must carry all of them or every test built on "the nominal case parses clean" breaks."""
    f = tmp_path / "token.env"
    f.write_text(
        "CLOUDFLARE_TUNNEL_TOKEN=qa-test-token-value\n"
        "LITESTREAM_REPLICA_PATH=/tmp/qa-litestream-replica\n"
        "RESTIC_REPOSITORY=/tmp/qa-restic-repo\n"
        "RESTIC_PASSWORD_FILE=/tmp/qa-restic-password\n",
        encoding="utf-8",
    )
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
    published = [p for p in app_ports if p.get("published") == "8081"]
    assert published, f"dev override should publish 8081, got ports={app_ports}"
    assert published[0].get("host_ip") == "127.0.0.1", (
        f"dev port must stay off the LAN by default, got {published[0]}"
    )
    assert "cloudflared" not in doc["services"]


def test_dev_bind_override_is_honoured(tmp_path: Path) -> None:
    """`EVERTOLD_DEV_BIND=0.0.0.0` is the explicit opt-in for phone testing over the LAN."""
    env = tmp_path / "bind.env"
    env.write_text("EVERTOLD_DEV_BIND=0.0.0.0\n", encoding="utf-8")
    result = _run_compose(["config", "--format", "json"], env)

    assert result.returncode == 0, result.stderr
    ports = json.loads(result.stdout)["services"]["app"].get("ports", [])
    published = [p for p in ports if p.get("published") == "8081"]
    assert published and published[0].get("host_ip") == "0.0.0.0"


def test_prod_sidecar_images_are_digest_pinned() -> None:
    """A moved tag cannot swap a sidecar under us; Dependabot still reads the tag."""
    lines = (REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8").splitlines()
    images = [ln.split("image:", 1)[1].strip() for ln in lines if ln.lstrip().startswith("image:")]

    assert images
    pinned = re.compile(r"^[^@\s]+:[^@\s]+@sha256:[0-9a-f]{64}$")
    assert [image for image in images if not pinned.match(image)] == []


def test_prod_compose_forces_safe_values(tmp_path: Path) -> None:
    """The prod overlay's `environment:` outranks `env_file`, so a hostile or dev-copied
    `.env` cannot weaken production."""
    env = tmp_path / "proxy.env"
    env.write_text(
        "CLOUDFLARE_TUNNEL_TOKEN=qa-test-token-value\n"
        "LITESTREAM_REPLICA_PATH=/tmp/qa-litestream-replica\n"
        "RESTIC_REPOSITORY=/tmp/qa-restic-repo\n"
        "RESTIC_PASSWORD_FILE=/tmp/qa-restic-password\n"
        "EVERTOLD_TRUSTED_PROXY=0\n"
        "EVERTOLD_COOKIE_SECURE=0\n"
        "EVERTOLD_CSP_REPORT_ONLY=1\n"
        "EVERTOLD_DEV_SEED=1\n"
        "EVERTOLD_DEV_MAILBOX=1\n"
        "EVERTOLD_DEV_MAILBOX_API=1\n"
        "EVERTOLD_DEV_SEED_API=1\n",
        encoding="utf-8",
    )
    result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config", "--format", "json"],
        env,
    )

    assert result.returncode == 0, result.stderr
    app_env = json.loads(result.stdout)["services"]["app"]["environment"]
    assert app_env["EVERTOLD_TRUSTED_PROXY"] == "cloudflare"
    assert app_env["EVERTOLD_COOKIE_SECURE"] == "1"
    for name in (
        "EVERTOLD_CSP_REPORT_ONLY",
        "EVERTOLD_DEV_SEED",
        "EVERTOLD_DEV_MAILBOX",
        "EVERTOLD_DEV_MAILBOX_API",
        "EVERTOLD_DEV_SEED_API",
    ):
        assert app_env[name] == "0", name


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


def test_transcriber_is_profile_gated_and_publishes_no_port(token_env_file: Path) -> None:
    """The opt-in NAS worker exists only under `--profile transcribe`, is never published,
    and carries the profile it is gated on."""
    yaml = pytest.importorskip("yaml")
    base = ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml"]

    gated = _run_compose([*base, "--profile", "transcribe", "config"], token_env_file)
    assert gated.returncode == 0, gated.stderr
    service = yaml.safe_load(gated.stdout)["services"]["transcriber"]
    assert "ports" not in service
    assert service["profiles"] == ["transcribe"]

    plain = _run_compose([*base, "config"], token_env_file)
    assert plain.returncode == 0, plain.stderr
    assert "transcriber" not in yaml.safe_load(plain.stdout)["services"]


# The other three required-var guards phase 4 added (LITESTREAM_REPLICA_PATH,
# RESTIC_REPOSITORY, RESTIC_PASSWORD_FILE) so a token-only test can isolate the
# CLOUDFLARE_TUNNEL_TOKEN guard specifically. `docker compose config` reports missing-var
# errors in **file-declaration order** (cloudflared, then litestream, then backup — matching
# their order in `docker-compose.prod.yml`), not alphabetical order — confirmed empirically:
# with everything unset, CLOUDFLARE_TUNNEL_TOKEN's guard fires first even though "backup"
# sorts before "cloudflared" alphabetically. Leaving these unset would make
# LITESTREAM_REPLICA_PATH's guard fire second (after the token) and mask the guard these
# tests exist to check.
_OTHER_REQUIRED_VARS = (
    "LITESTREAM_REPLICA_PATH=/tmp/qa-litestream-replica\n"
    "RESTIC_REPOSITORY=/tmp/qa-restic-repo\n"
    "RESTIC_PASSWORD_FILE=/tmp/qa-restic-password\n"
)

# The three phase-4 required vars, keyed so each can be isolated (set every OTHER required
# var, leave exactly one missing) to prove each guard fires its own message rather than
# merely "some guard fired" — the bundled `_OTHER_REQUIRED_VARS` string above cannot tell
# these apart from each other.
_NEW_REQUIRED_VARS = {
    "LITESTREAM_REPLICA_PATH": "/tmp/qa-litestream-replica",
    "RESTIC_REPOSITORY": "/tmp/qa-restic-repo",
    "RESTIC_PASSWORD_FILE": "/tmp/qa-restic-password",
}


def _env_file_with_all_required_except(tmp_path: Path, name: str, *, missing: str) -> Path:
    """Env file with `CLOUDFLARE_TUNNEL_TOKEN` and every `_NEW_REQUIRED_VARS` key set
    EXCEPT `missing`, isolating exactly one guard."""
    lines = ["CLOUDFLARE_TUNNEL_TOKEN=qa-test-token-value\n"]
    lines += [f"{key}={value}\n" for key, value in _NEW_REQUIRED_VARS.items() if key != missing]
    f = tmp_path / name
    f.write_text("".join(lines), encoding="utf-8")
    return f


def test_prod_compose_token_unset_fails_with_guard_message(tmp_path: Path) -> None:
    """`${CLOUDFLARE_TUNNEL_TOKEN:?...}` must fail at parse time, not let cloudflared
    crash-loop at runtime against an empty token."""
    env_file = tmp_path / "no-token.env"
    env_file.write_text(_OTHER_REQUIRED_VARS, encoding="utf-8")

    result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config", "-q"],
        env_file,
    )

    assert result.returncode != 0
    assert "set CLOUDFLARE_TUNNEL_TOKEN in .env" in result.stderr


def test_prod_compose_token_empty_string_fails_same_as_unset(tmp_path: Path) -> None:
    """Boundary: the key present but with an empty value (e.g. a fresh `cp .env.example
    .env` nobody has filled in yet) must be treated the same as fully unset."""
    env_file = tmp_path / "blank.env"
    env_file.write_text("CLOUDFLARE_TUNNEL_TOKEN=\n" + _OTHER_REQUIRED_VARS, encoding="utf-8")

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
    env_file.write_text("CLOUDFLARE_TUNNEL_TOKEN=   \n" + _OTHER_REQUIRED_VARS, encoding="utf-8")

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
    env_file.write_text(
        "CLOUDFLARE_TUNNEL_TOKEN=  abc123  \n"
        "LITESTREAM_REPLICA_PATH=/tmp/qa-litestream-replica\n"
        "RESTIC_REPOSITORY=/tmp/qa-restic-repo\n"
        "RESTIC_PASSWORD_FILE=/tmp/qa-restic-password\n",
        encoding="utf-8",
    )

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


def test_project_name_is_pinned_regardless_of_checkout_directory_name(
    tmp_path: Path,
) -> None:
    """Compose falls back to the project directory's basename whenever no `-p` flag, no
    `COMPOSE_PROJECT_NAME`, and no top-level `name:` are in play — harmless in a checkout
    named after the repo, but the family NAS runs several apps' deploy clones side by side,
    and two of them landing in identically-named directories (both literally `repo`, in the
    incident this regression-protects) silently share one compose project. `docker compose
    down --remove-orphans` on either stack then deletes the other's live containers. Copying
    just `docker-compose.yml` into a directory named `repo` reproduces that basename fallback
    directly, so this test fails the way it failed before `name:` was pinned (see
    docs/BACKLOG.md item 22) rather than merely asserting the YAML contains the key."""
    colliding_dir = tmp_path / "repo"
    colliding_dir.mkdir()
    shutil.copyfile(REPO_ROOT / "docker-compose.yml", colliding_dir / "docker-compose.yml")
    (colliding_dir / ".env").write_text("", encoding="utf-8")

    result = subprocess.run(
        ["docker", "compose", "config", "--format", "json"],
        cwd=colliding_dir,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    doc = json.loads(result.stdout)
    assert doc["name"] == "evertold", (
        f"expected the pinned project name to survive a directory named 'repo', got "
        f"{doc['name']!r} — did the top-level `name:` key get removed from "
        f"docker-compose.yml?"
    )


def test_nas_update_uses_explicit_compose_files() -> None:
    """`scripts/nas-update.sh` must always drive compose through the explicit `-f` pair — a
    bare `docker compose up` auto-merges `docker-compose.override.yml` and publishes port
    8081 on the NAS's LAN address, quietly undoing tunnel-only (the same invariant
    `test_prod_compose_with_token_set_publishes_no_port` guards on the compose-file side)."""
    content = (REPO_ROOT / "scripts" / "nas-update.sh").read_text(encoding="utf-8")

    assert "-f docker-compose.yml" in content
    assert "-f docker-compose.prod.yml" in content
    # Check actual invocations, not the `log "docker compose up --build..."` message lines —
    # every real `up -d` call must go through $COMPOSE (which carries the -f pair), never a
    # bare `docker compose`.
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("#") or stripped.startswith("log "):
            continue
        if "up -d" in stripped:
            assert stripped.startswith("$COMPOSE"), (
                f"compose invocation does not go through $COMPOSE (no -f pair): {line!r}"
            )


def test_nas_update_stamps_only_after_build() -> None:
    """The deploy stamp (`$STAMP_FILE`) must only be written after both the build and the
    health gate succeed — writing it any earlier would let a failed or unhealthy deploy be
    reported as the last-known-good commit, and the next run would wrongly no-op instead of
    retrying."""
    lines = (REPO_ROOT / "scripts" / "nas-update.sh").read_text(encoding="utf-8").splitlines()

    stamp_line = 'echo "$TARGET" > "$STAMP_FILE"'
    build_idx = next(i for i, line in enumerate(lines) if "up -d --build" in line)
    health_gate_idx = next(i for i, line in enumerate(lines) if "health check never passed" in line)
    stamp_write_idx = next(i for i, line in enumerate(lines) if line.strip() == stamp_line)

    assert stamp_write_idx > build_idx, "stamp is written before the build line"
    assert stamp_write_idx > health_gate_idx, "stamp is written before the health-gate block"


def test_nas_update_has_no_crlf() -> None:
    """A CRLF checkout is the classic `bad interpreter: /bin/bash^M` failure on DSM — this
    repo's dev box is Windows, so the LF-only guarantee has to come from `.gitattributes`
    (`*.sh text eol=lf`), not from the checkout tool being trusted blindly."""
    content = (REPO_ROOT / "scripts" / "nas-update.sh").read_bytes()
    assert b"\r\n" not in content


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


# --- Phase 4: backup engines (litestream + restic) ---------------------------------------


@pytest.mark.parametrize("missing_key", sorted(_NEW_REQUIRED_VARS))
def test_prod_compose_each_backup_var_unset_fails_with_its_own_guard_message(
    missing_key: str, tmp_path: Path
) -> None:
    """Isolates each of the three phase-4 required-var guards (`LITESTREAM_REPLICA_PATH`,
    `RESTIC_REPOSITORY`, `RESTIC_PASSWORD_FILE`) individually. Every other test in this file
    that touches these vars sets all three together (`_OTHER_REQUIRED_VARS`) purely to keep
    the CLOUDFLARE_TUNNEL_TOKEN guard isolated — none of them prove that *these* three guards
    fire correctly on their own, or that each produces its own distinct message rather than
    e.g. all three silently sharing one guard's error text via a copy-paste in the compose
    file."""
    env_file = _env_file_with_all_required_except(
        tmp_path, f"missing-{missing_key.lower()}.env", missing=missing_key
    )

    result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config", "-q"],
        env_file,
    )

    assert result.returncode != 0
    assert f"set {missing_key} in .env" in result.stderr, result.stderr


@pytest.mark.parametrize("missing_key", sorted(_NEW_REQUIRED_VARS))
def test_prod_compose_each_backup_var_empty_string_fails_same_as_unset(
    missing_key: str, tmp_path: Path
) -> None:
    """Boundary companion to the unset case: a key present but with an empty value (e.g. a
    fresh `cp .env.example .env` nobody has filled in yet) must trip the same `:?` guard as
    fully-unset, for each of the three new vars individually."""
    lines = ["CLOUDFLARE_TUNNEL_TOKEN=qa-test-token-value\n", f"{missing_key}=\n"]
    lines += [f"{key}={value}\n" for key, value in _NEW_REQUIRED_VARS.items() if key != missing_key]
    env_file = tmp_path / f"empty-{missing_key.lower()}.env"
    env_file.write_text("".join(lines), encoding="utf-8")

    result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config", "-q"],
        env_file,
    )

    assert result.returncode != 0
    assert f"set {missing_key} in .env" in result.stderr, result.stderr


def test_restic_repository_label_defaults_to_desktop_when_unset(token_env_file: Path) -> None:
    """`${RESTIC_REPOSITORY_LABEL:-desktop}` is the only optional (non-`:?`) var phase 4
    added. `token_env_file` never sets it, so the nominal-case fixture doubles as the
    unset-boundary case."""
    result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config"],
        token_env_file,
    )

    assert result.returncode == 0, result.stderr
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load(result.stdout)
    assert doc["services"]["backup"]["environment"]["RESTIC_REPOSITORY_LABEL"] == "desktop"


def test_restic_repository_label_empty_string_falls_back_to_default(tmp_path: Path) -> None:
    """Boundary on the `:-` (not `:?`) default operator: an empty value must also trigger
    the default, the same way `:-` behaves for every other optional var in this file — a
    present-but-blank label must not ship as a literal blank string on the Steward's
    screen."""
    env_file = tmp_path / "blank-label.env"
    env_file.write_text(
        "CLOUDFLARE_TUNNEL_TOKEN=qa-test-token-value\n"
        "RESTIC_REPOSITORY_LABEL=\n"
        + "".join(f"{key}={value}\n" for key, value in _NEW_REQUIRED_VARS.items()),
        encoding="utf-8",
    )

    result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config"],
        env_file,
    )

    assert result.returncode == 0, result.stderr
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load(result.stdout)
    assert doc["services"]["backup"]["environment"]["RESTIC_REPOSITORY_LABEL"] == "desktop"


def test_restic_repository_label_override_is_used_verbatim(tmp_path: Path) -> None:
    """Companion to the default-fallback tests: a real label must pass through unchanged,
    including embedded spaces (the `.env.example` example value is `desktop PC
    (rest-server)`, which has both)."""
    env_file = tmp_path / "custom-label.env"
    env_file.write_text(
        "CLOUDFLARE_TUNNEL_TOKEN=qa-test-token-value\n"
        "RESTIC_REPOSITORY_LABEL=desktop PC (rest-server)\n"
        + "".join(f"{key}={value}\n" for key, value in _NEW_REQUIRED_VARS.items()),
        encoding="utf-8",
    )

    result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config"],
        env_file,
    )

    assert result.returncode == 0, result.stderr
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load(result.stdout)
    assert (
        doc["services"]["backup"]["environment"]["RESTIC_REPOSITORY_LABEL"]
        == "desktop PC (rest-server)"
    )


def test_backup_container_timezone_defaults_to_utc_and_honors_override(
    tmp_path: Path,
) -> None:
    """`TZ=${EVERTOLD_INSTANCE_TIMEZONE:-UTC}` controls what the crontab's `03:15` means.
    Both boundaries in one test: unset falls back to UTC, set is passed through — a wrong
    default here silently shifts the nightly backup window by however many hours the NAS's
    local time differs from UTC."""
    unset_file = tmp_path / "no-tz.env"
    unset_file.write_text(
        "CLOUDFLARE_TUNNEL_TOKEN=qa-test-token-value\n"
        + "".join(f"{key}={value}\n" for key, value in _NEW_REQUIRED_VARS.items()),
        encoding="utf-8",
    )
    set_file = tmp_path / "with-tz.env"
    set_file.write_text(
        "CLOUDFLARE_TUNNEL_TOKEN=qa-test-token-value\n"
        "EVERTOLD_INSTANCE_TIMEZONE=America/Chicago\n"
        + "".join(f"{key}={value}\n" for key, value in _NEW_REQUIRED_VARS.items()),
        encoding="utf-8",
    )
    yaml = pytest.importorskip("yaml")

    unset_result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config"], unset_file
    )
    assert unset_result.returncode == 0, unset_result.stderr
    assert yaml.safe_load(unset_result.stdout)["services"]["backup"]["environment"]["TZ"] == "UTC"

    set_result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config"], set_file
    )
    assert set_result.returncode == 0, set_result.stderr
    assert (
        yaml.safe_load(set_result.stdout)["services"]["backup"]["environment"]["TZ"]
        == "America/Chicago"
    )


def test_litestream_and_backup_publish_no_ports(token_env_file: Path) -> None:
    """Extends the phase-1 tunnel-only invariant to the two phase-4 sidecars: neither
    replicates nor backs up over a published port, so nothing about them should ever be
    reachable except through the app container they read from."""
    result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config"],
        token_env_file,
    )

    assert result.returncode == 0, result.stderr
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load(result.stdout)
    assert "ports" not in doc["services"]["litestream"]
    assert "ports" not in doc["services"]["backup"]


def test_litestream_and_backup_read_only_mounts_match_documented_intent(
    token_env_file: Path,
) -> None:
    """Structural regression for the ownership boundary the compose file's own comments
    document: `litestream`'s `/data` mount is read-write (it holds a read lock and needs the
    file open writable), while `backup`'s `/backup/litestream` and restic-password mounts are
    both read-only (that container only ever reports on / snapshots them). A flipped
    `:ro` here is exactly the kind of one-character regression a code review can miss but a
    structural test catches."""
    result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config"],
        token_env_file,
    )
    assert result.returncode == 0, result.stderr
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load(result.stdout)

    def _mount(service: str, target: str) -> dict:
        for vol in doc["services"][service]["volumes"]:
            if vol["target"] == target:
                return vol
        raise AssertionError(f"{service} has no mount targeting {target}")

    assert not _mount("litestream", "/data").get("read_only", False), (
        "litestream's /data mount must stay read-write"
    )
    assert _mount("backup", "/backup/litestream").get("read_only") is True
    assert _mount("backup", "/run/secrets/restic-password").get("read_only") is True


def test_litestream_and_backup_wait_for_app_healthy_not_just_started(
    token_env_file: Path,
) -> None:
    """Both sidecars read files the app's entrypoint creates during migration
    (`/data/evertold.db`). `depends_on: condition: service_started` would let them race the
    migration; only `service_healthy` is safe."""
    result = _run_compose(
        ["-f", "docker-compose.yml", "-f", "docker-compose.prod.yml", "config"],
        token_env_file,
    )
    assert result.returncode == 0, result.stderr
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load(result.stdout)
    for service in ("litestream", "backup"):
        assert doc["services"][service]["depends_on"]["app"]["condition"] == "service_healthy"


def test_backup_scripts_are_syntactically_valid() -> None:
    """Same rationale as `test_nas_update_script_and_smoke_script_are_syntactically_valid`:
    these run unattended in a cron job nobody watches — a syntax error is only discovered
    when the 3am backup silently never happened."""
    for script in ("ops/backup/restic-backup.sh", "ops/backup/litestream-status.sh"):
        result = subprocess.run(
            ["bash", "-n", script],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert result.returncode == 0, f"{script}: {result.stderr}"


def test_litestream_status_does_not_use_gnu_only_find_flags() -> None:
    """Regression for the real bug the phase-4 handoff found and fixed: GNU find's
    `-newermt` is not supported by Alpine/BusyBox find. Under `set -eu` inside a command
    substitution it fails *silently* (empty output, no error surfaced) rather than raising,
    which would make the script report `ok:false` for every replica, healthy or not — a
    failure mode with no stack trace and no log line, only a wrong status forever. `bash -n`
    cannot catch this (the flag is syntactically valid); this is a literal text guard against
    the exact regression class, not a general GNU-vs-BusyBox audit."""
    content = (REPO_ROOT / "ops" / "backup" / "litestream-status.sh").read_text(encoding="utf-8")
    # Strip comment lines first: the script's own header deliberately mentions "-newermt" by
    # name to explain why it isn't used, which would false-positive a naive substring check.
    code_lines = [line for line in content.splitlines() if not line.strip().startswith("#")]
    code = "\n".join(code_lines)
    assert "-newermt" not in code, "GNU-only find flag reintroduced into an executable line"
    assert "-mmin" in code, "expected the BusyBox-compatible replacement to still be present"


def test_litestream_yml_uses_singular_replica_block_not_list() -> None:
    """Pinned to litestream 0.5.0's schema. The file's own header comment warns that 0.3.x
    used a `replicas:` LIST and that a schema mismatch is accepted *silently*, replicating
    nothing — this promotes that comment into a structural assertion instead of relying on
    the next editor reading it."""
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load((REPO_ROOT / "ops" / "litestream.yml").read_text(encoding="utf-8"))

    assert len(doc["dbs"]) == 1
    db = doc["dbs"][0]
    assert db["path"] == "/data/evertold.db"
    assert isinstance(db["replica"], dict), "replica must be a singular block, not a list"
    assert "replicas" not in db, "the old 0.3.x plural key must not reappear"
    assert db["replica"]["type"] == "file"


def test_litestream_replica_path_is_consistent_across_config_and_scripts() -> None:
    """The replica subdirectory name (`evertold`) must agree between `litestream.yml` (what
    litestream writes), `litestream-status.sh` (what it polls), and `restic-backup.sh` (what
    it snapshots) — a typo'd path in any one file breaks replication, status reporting, or
    the off-site backup's validity, respectively, with no error at startup since each file
    only ever reads/writes its own copy of the path string."""
    litestream_yml = (REPO_ROOT / "ops" / "litestream.yml").read_text(encoding="utf-8")
    status_sh = (REPO_ROOT / "ops" / "backup" / "litestream-status.sh").read_text(encoding="utf-8")
    backup_sh = (REPO_ROOT / "ops" / "backup" / "restic-backup.sh").read_text(encoding="utf-8")
    compose = (REPO_ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")

    assert "/backup/litestream/evertold" in litestream_yml
    assert "/backup/litestream/evertold" in status_sh
    assert "/backup/litestream" in backup_sh
    assert compose.count("/backup/litestream") >= 2, (
        "expected the mount target to appear in both the litestream and backup service blocks"
    )


def test_crontab_entries_reference_existing_backup_scripts() -> None:
    """`ops/backup/crontab` is mounted verbatim into `/etc/crontabs/root`; a typo'd script
    name here fails silently at 3am (busybox crond just logs "not found" and moves on, it
    does not crash the container), so this is worth catching statically."""
    content = (REPO_ROOT / "ops" / "backup" / "crontab").read_text(encoding="utf-8")
    entries = [
        line for line in content.splitlines() if line.strip() and not line.strip().startswith("#")
    ]
    assert entries, "crontab defines no scheduled jobs"

    for line in entries:
        fields = line.split()
        assert len(fields) >= 6, f"cron line missing schedule/command fields: {line!r}"
        script_path = fields[5]
        script_name = Path(script_path).name
        assert (REPO_ROOT / "ops" / "backup" / script_name).is_file(), (
            f"crontab references {script_path!r} but ops/backup/{script_name} does not exist"
        )


def test_dockerfile_backup_chmod_covers_every_shipped_script() -> None:
    """`RUN chmod +x /opt/backup/*.sh` relies on the glob matching every script actually
    present. Not a fixed enumeration on the Dockerfile side, so the risk is a script that
    doesn't end in `.sh` (or lives in a subdirectory the `COPY` doesn't reach) silently
    shipping non-executable — this pins that every backup script both exists under the
    copied directory and matches the glob the chmod uses."""
    dockerfile = (REPO_ROOT / "ops" / "Dockerfile.backup").read_text(encoding="utf-8")
    assert "COPY ops/backup/ /opt/backup/" in dockerfile
    assert "chmod +x /opt/backup/*.sh" in dockerfile

    scripts = sorted((REPO_ROOT / "ops" / "backup").glob("*"))
    assert scripts, "ops/backup/ is empty"
    for path in scripts:
        if path.is_file() and path.name != "crontab":
            assert path.suffix == ".sh", (
                f"{path.name} is copied into the image but chmod +x /opt/backup/*.sh "
                "won't match it — it will ship non-executable"
            )


def test_compose_mounts_data_volume_only(empty_env_file: Path) -> None:
    """The substrate's whole deployment story is "no compose change": attachment blobs live
    under `data/attachments/`, inside the same `./data:/data` bind mount the app already had,
    so a family gets the substrate for free with no compose edit. This pins that the `app`
    service still mounts only `./data:/data` and that no separate attachments volume was
    introduced — a second mount would mean blobs live outside the restic/compose story this
    plan documents."""
    result = _run_compose(["-f", "docker-compose.yml", "config"], empty_env_file)

    assert result.returncode == 0, result.stderr
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load(result.stdout)
    volumes = doc["services"]["app"]["volumes"]
    # `docker compose config` resolves `./data` to an absolute host path, so this checks the
    # resolved source ends in the repo's data dir rather than matching the relative string.
    assert any(v["target"] == "/data" and Path(v["source"]).name == "data" for v in volumes), (
        f"expected app to mount ./data:/data, got volumes={volumes}"
    )
    assert len(volumes) == 1, f"a separate mount was introduced on app: {volumes}"


def test_restic_excludes_checkpoints() -> None:
    """Test-state checkpoints (`nas-testing-checkpoints` phase 4) live under `/data/checkpoints`
    and must never ride into off-site backup storage -- they are a testing tool, disposable and
    locally-reproducible, not a memory. See `docs/ops/CHECKPOINTS.md` §6."""
    content = (REPO_ROOT / "ops" / "backup" / "restic-backup.sh").read_text(encoding="utf-8")
    assert "--exclude '/data/checkpoints'" in content


def test_env_example_backup_keys_have_no_inline_comments_and_appear_once() -> None:
    """Same two house rules as the existing CLOUDFLARE_TUNNEL_TOKEN tests
    (`CLAUDE.md`: no inline `#` comments on dotenv keys; comment goes on the line above),
    extended to the four phase-4 keys."""
    content = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    lines = content.splitlines()

    for key in (
        "LITESTREAM_REPLICA_PATH",
        "RESTIC_REPOSITORY",
        "RESTIC_REPOSITORY_LABEL",
        "RESTIC_PASSWORD_FILE",
    ):
        occurrences = [line for line in lines if line.startswith(f"{key}=")]
        assert len(occurrences) == 1, f"{key} should be defined exactly once, found {occurrences}"
        assert "#" not in occurrences[0], f"inline comment on a dotenv key line: {occurrences[0]!r}"
