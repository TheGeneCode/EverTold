"""Pure, docker-free hygiene checks for `.env.example`."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
_KEY_LINE = re.compile(r"^([A-Z][A-Z0-9_]*)=(.*)$")


def _assignments() -> list[tuple[str, str]]:
    lines = (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    return [(m[1], m[2]) for line in lines if (m := _KEY_LINE.match(line))]


def test_env_example_has_no_duplicate_keys() -> None:
    """A repeated key lets the last definition silently win (BACKLOG #40)."""
    dupes = [k for k, n in Counter(k for k, _ in _assignments()).items() if n > 1]
    assert dupes == []


def test_env_example_has_no_inline_comments() -> None:
    """dotenv parsers treat everything after `=` as the value, ` # ...` included."""
    offenders = [k for k, v in _assignments() if " #" in v]
    assert offenders == []


def test_env_example_trusted_proxy_defaults_off() -> None:
    """Production gets 1 from docker-compose.prod.yml; the template must stay 0 (BACKLOG #40)."""
    assert dict(_assignments())["EVERTOLD_TRUSTED_PROXY"] == "0"


def test_every_workflow_action_is_sha_pinned() -> None:
    """A floating `uses: x@v5` tag can change under us; every action pins a 40-hex commit."""
    unpinned = [
        f"{path.name}: {line.strip()}"
        for path in sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if "uses:" in line
        and not line.strip().startswith("#")
        and not re.search(r"@[0-9a-f]{40}\b", line)
    ]
    assert unpinned == []
