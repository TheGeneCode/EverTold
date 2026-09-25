"""Static invariants on the app `Dockerfile` that the compose-level tests cannot see.

`uv sync` resolves a `source = { git = ... }` lock entry by shelling out to `git`, and the
slim uv base image ships without it — so a git-sourced dependency builds fine on every dev
box and CI runner (which all have git) and fails only inside `docker build` on the NAS.
These tests read the files directly; no docker daemon is needed. Deliberately not marked
`ops`: the change that breaks this invariant is a `pyproject.toml`/`uv.lock` edit, i.e.
Python-side work, so it must run in `check-fast`, which deselects `ops`.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _stages(dockerfile: str) -> list[str]:
    """Split a Dockerfile into its build stages, each starting at a `FROM` line.

    Comment lines are dropped first: a stage's header comment sits above its `FROM` and
    would otherwise be attributed to the previous stage.
    """
    instructions = re.sub(r"(?m)^\s*#.*\n?", "", dockerfile)
    return [s for s in re.split(r"(?m)^(?=FROM\s)", instructions) if s.startswith("FROM")]


def _installs_git(stage: str) -> bool:
    return re.search(r"apt-get install\b[^\n]*\bgit\b", stage) is not None


def test_every_uv_sync_stage_has_git_when_lock_has_git_sources() -> None:
    lock = (REPO_ROOT / "backend" / "uv.lock").read_text(encoding="utf-8")
    if "source = { git = " not in lock:
        pytest.skip("uv.lock has no git-sourced packages")

    stages = _stages((REPO_ROOT / "Dockerfile").read_text(encoding="utf-8"))
    syncing = [s for s in stages if "uv sync" in s]
    assert syncing, "no Dockerfile stage runs `uv sync`"
    for stage in syncing:
        assert _installs_git(stage), (
            f"stage `{stage.splitlines()[0]}` runs `uv sync` against a lock with git "
            "sources but never installs git"
        )


def test_runtime_stage_does_not_ship_git() -> None:
    """git is a build tool only; the final image is what runs on the NAS."""
    runtime = _stages((REPO_ROOT / "Dockerfile").read_text(encoding="utf-8"))[-1]
    assert not _installs_git(runtime)
    assert "uv sync" not in runtime
