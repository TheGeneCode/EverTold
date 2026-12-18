"""The quickstart's contract with `scripts/quickstart-smoke.sh`: the smoke reads the doc, so
the markers, the README copy and the User Guide reset block must stay where it looks."""

from __future__ import annotations

import re

from repo_docs import ENV_END, ENV_START, REPO_ROOT, env_block

QS = REPO_ROOT / "docs" / "QUICKSTART.md"
UG = REPO_ROOT / "docs" / "USER-GUIDE.md"
README = REPO_ROOT / "README.md"
SMOKE = REPO_ROOT / "scripts" / "quickstart-smoke.sh"
_RESET_START = 'docker compose exec -u evertold app python -c "'
_CLONE = re.compile(r"^\s*git clone (\S+)", re.MULTILINE)


def _readme_quickstart_section() -> str:
    text = README.read_text(encoding="utf-8")
    start = text.index("## Quickstart")
    nxt = text.find("\n## ", start + 1)
    return text[start : nxt if nxt != -1 else len(text)]


def test_quickstart_env_block_present_once() -> None:
    text = QS.read_text(encoding="utf-8")
    assert text.count(ENV_START) == 1
    assert text.count(ENV_END) == 1
    block = env_block(text)
    assert len(block) >= 2
    assert {"EVERTOLD_COOKIE_SECURE", "EVERTOLD_PUBLIC_BASE_URL"} <= block.keys()


def test_readme_quickstart_env_matches_quickstart_doc() -> None:
    fenced = re.findall(r"```env\n(.*?)```", _readme_quickstart_section(), re.DOTALL)
    wrapped = f"{ENV_START}\n{''.join(fenced)}\n{ENV_END}"
    assert env_block(wrapped) == env_block(QS.read_text(encoding="utf-8"))


def test_readme_and_quickstart_clone_the_same_url() -> None:
    readme = _CLONE.findall(_readme_quickstart_section())
    quick = _CLONE.findall(QS.read_text(encoding="utf-8"))
    assert readme
    assert quick
    assert set(readme) == set(quick)


def test_user_guide_reset_block_found_once() -> None:
    lines = UG.read_text(encoding="utf-8").splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith(_RESET_START)]
    assert len(starts) == 1
    end = next(i for i in range(starts[0] + 1, len(lines)) if lines[i] == '"')
    block = "\n".join(lines[starts[0] : end + 1])
    assert "'Sam'" in block
    assert "YOUR_NEW_PASSWORD" in block


def test_quickstart_smoke_reads_the_doc() -> None:
    text = SMOKE.read_text(encoding="utf-8")
    for needle in ("quickstart-env:start", "quickstart-env:end", "docs/USER-GUIDE.md"):
        assert needle in text
    assert "COMPOSE_PROJECT_NAME=" in text


def test_env_block_ignores_lines_outside_markers() -> None:
    md = f"FOO=1\n{ENV_START}\n```env\nBAR=2\n```\n{ENV_END}\nBAZ=3\n"
    assert env_block(md) == {"BAR": "2"}
