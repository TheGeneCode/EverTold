"""Shared helpers for the tests that shell out to `docker compose config` (no daemon needed)."""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BASE: tuple[str, ...] = ("-f", "docker-compose.yml")
PROD: tuple[str, ...] = (*BASE, "-f", "docker-compose.prod.yml")
# Throwaway values for the backup sidecars' `:?` guards in docker-compose.prod.yml.
BACKUP_VARS: dict[str, str] = {
    "LITESTREAM_REPLICA_PATH": "/tmp/qa-litestream-replica",
    "RESTIC_REPOSITORY": "/tmp/qa-restic-repo",
    "RESTIC_PASSWORD_FILE": "/tmp/qa-restic-password",
}


def prod_with(ingress: str) -> tuple[str, ...]:
    """`-f` args for base + prod + `docker-compose.<ingress>.yml`."""
    return (*PROD, "-f", f"docker-compose.{ingress}.yml")


CLOUDFLARE_PROD: tuple[str, ...] = prod_with("cloudflare")


def ingress_overlays() -> set[str]:
    """Ingress names with an overlay file: every docker-compose.<name>.yml bar prod/override."""
    prefix, suffix = "docker-compose.", ".yml"
    names = {p.name[len(prefix) : -len(suffix)] for p in REPO_ROOT.glob(f"{prefix}*{suffix}")}
    return names - {"prod", "override"}


def ensure_repo_root_env_file() -> None:
    """`docker-compose.yml`'s `app` service has `env_file: - .env`, which compose resolves
    relative to the repo root independently of the `--env-file` CLI flag these tests use for
    value isolation — `docker compose config` refuses to even parse the YAML if that file is
    missing. A real dev checkout always has one (gitignored, copied from `.env.example`), but
    CI's fresh checkout does not. Mirrors the non-destructive `cp -n .env.example .env` that
    `scripts/compose-smoke.sh` already does, so a developer's real `.env` is never touched."""
    env_path = REPO_ROOT / ".env"
    if not env_path.exists():
        shutil.copyfile(REPO_ROOT / ".env.example", env_path)


def run_compose(args: Sequence[str], env_file: Path) -> subprocess.CompletedProcess[str]:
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


def write_env(path: Path, values: Mapping[str, str]) -> Path:
    """Write `KEY=VALUE` lines to `path` and return it."""
    path.write_text("".join(f"{key}={value}\n" for key, value in values.items()), encoding="utf-8")
    return path
