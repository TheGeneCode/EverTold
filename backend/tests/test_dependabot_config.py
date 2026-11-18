"""Guard: Dependabot must honour the deliberate upper bounds in `backend/pyproject.toml`.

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

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPENDABOT = REPO_ROOT / ".github" / "dependabot.yml"
PYPROJECT = REPO_ROOT / "backend" / "pyproject.toml"

# Each `updates:` entry starts at a `  - package-ecosystem:` line.
_ENTRY_START = re.compile(r"^  - package-ecosystem:", re.MULTILINE)


def _ecosystem_block(ecosystem: str) -> str:
    """The `updates:` entry for one ecosystem, verbatim, up to the next entry."""
    text = DEPENDABOT.read_text(encoding="utf-8")
    starts = [match.start() for match in _ENTRY_START.finditer(text)] + [len(text)]
    blocks = [text[a:b] for a, b in zip(starts, starts[1:], strict=False)]
    matches = [block for block in blocks if f'package-ecosystem: "{ecosystem}"' in block]
    assert len(matches) == 1, f"expected one {ecosystem!r} entry, got {len(matches)}"
    return matches[0]


def _capped_requirements() -> list[str]:
    """Every runtime and dev requirement in pyproject that carries an upper bound."""
    project = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    requirements = [
        *project["project"]["dependencies"],
        *(req for group in project["dependency-groups"].values() for req in group),
    ]
    return [req for req in requirements if isinstance(req, str) and "<" in req]


def test_uv_block_is_isolated_from_its_neighbours() -> None:
    """Anti-vacuity: the block must not bleed into the npm entry, whose own settings would
    otherwise satisfy (or trip) the assertion below."""
    block = _ecosystem_block("uv")
    assert 'directory: "/backend"' in block
    assert "npm" not in block


def test_dependabot_never_widens_a_pyproject_cap() -> None:
    """While pyproject declares any upper bound, the uv entry must be `lockfile-only`; any
    other strategy lets a grouped PR rewrite the cap and re-admit the release it excludes."""
    caps = _capped_requirements()
    assert caps, "no capped requirement found — the pyproject parse has stopped matching"

    strategy = re.search(r"^\s*versioning-strategy:\s*(\S+)\s*$", _ecosystem_block("uv"), re.M)
    assert strategy is not None and strategy[1] == "lockfile-only", (
        f"pyproject caps {caps} would be widened by Dependabot; set "
        "`versioning-strategy: lockfile-only` on the uv entry in .github/dependabot.yml"
    )
