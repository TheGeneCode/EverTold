"""Guard: Dependabot must cover every uv project and honour its deliberate upper bounds.

Dependabot's default uv `versioning-strategy` treats an upper bound as something to *widen*
(`pytest>=8.4,<9.2` became `<9.3` in PR #11), so a cap that exists because the next release
breaks the suite gets silently lifted by the very PR it was meant to block. `lockfile-only`
keeps pyproject the single source of truth: Dependabot moves `uv.lock` within the declared
ranges and never edits them.

Text-based like `test_ci_workflow.py`, for the same reason: no YAML parser in the dev group.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPENDABOT = REPO_ROOT / ".github" / "dependabot.yml"
UV_PROJECTS = ["backend", "worker/transcriber"]

# Each `updates:` entry starts at a `  - package-ecosystem:` line.
_ENTRY_START = re.compile(r"^  - package-ecosystem:", re.MULTILINE)


def _blocks(ecosystem: str) -> list[str]:
    """Every `updates:` entry for one ecosystem, verbatim, each up to the next entry."""
    text = DEPENDABOT.read_text(encoding="utf-8")
    starts = [match.start() for match in _ENTRY_START.finditer(text)] + [len(text)]
    blocks = [text[a:b] for a, b in zip(starts, starts[1:], strict=False)]
    return [block for block in blocks if f'package-ecosystem: "{ecosystem}"' in block]


def _uv_block(project: str) -> str:
    """The one uv entry whose `directory` is this project."""
    matches = [block for block in _blocks("uv") if f'directory: "/{project}"' in block]
    assert len(matches) == 1, f"expected one uv entry for /{project}, got {len(matches)}"
    return matches[0]


def _capped_requirements(project: str) -> list[str]:
    """Every runtime, extra and dev requirement in pyproject that carries an upper bound."""
    data = tomllib.loads((REPO_ROOT / project / "pyproject.toml").read_text(encoding="utf-8"))
    groups = [
        data["project"]["dependencies"],
        *data["project"].get("optional-dependencies", {}).values(),
        *data["dependency-groups"].values(),
    ]
    return [req for group in groups for req in group if isinstance(req, str) and "<" in req]


@pytest.mark.parametrize("project", UV_PROJECTS)
def test_uv_block_is_isolated_from_its_neighbours(project: str) -> None:
    """Anti-vacuity: the block must not bleed into a neighbouring entry, whose own settings
    would otherwise satisfy (or trip) the assertion below."""
    assert _uv_block(project).count("package-ecosystem:") == 1


@pytest.mark.parametrize("project", UV_PROJECTS)
def test_dependabot_never_widens_a_pyproject_cap(project: str) -> None:
    """While pyproject declares any upper bound, its uv entry must be `lockfile-only`; any
    other strategy lets a grouped PR rewrite the cap and re-admit the release it excludes."""
    caps = _capped_requirements(project)
    assert caps, "no capped requirement found — the pyproject parse has stopped matching"

    strategy = re.search(r"^\s*versioning-strategy:\s*(\S+)\s*$", _uv_block(project), re.M)
    assert strategy is not None and strategy[1] == "lockfile-only", (
        f"{project} caps {caps} would be widened by Dependabot; set "
        "`versioning-strategy: lockfile-only` on its uv entry in .github/dependabot.yml"
    )


def test_dependabot_updates_the_worker_base_image() -> None:
    """The worker shares the app's pinned base; unlisted, it silently falls behind."""
    [block] = _blocks("docker")
    assert '"/worker/transcriber"' in block
