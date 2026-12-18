"""Shared readers for repo docs and config, used by several test modules. Not a test module."""

from __future__ import annotations

import importlib.util
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[2]
JUSTFILE = REPO_ROOT / "justfile"
CONFIG_DOC = REPO_ROOT / "docs" / "CONFIGURATION.md"


def _load_check_links() -> ModuleType:
    """scripts/check_links.py as a module (scripts/ is not a package), loaded once."""
    if "check_links" in sys.modules:
        return sys.modules["check_links"]
    spec = importlib.util.spec_from_file_location(
        "check_links", REPO_ROOT / "scripts" / "check_links.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_links"] = module  # dataclasses resolve cls.__module__ via sys.modules
    spec.loader.exec_module(module)
    return module


check_links = _load_check_links()

# Recipe declarations sit at column 0: a name, optional parameters, then a colon. `set`
# lines (`set positional-arguments := true`) match the same shape, so they are excluded by
# name rather than by a more fragile pattern.
RECIPE = re.compile(r"^(?P<name>[a-z][a-z0-9-]*)(?:\s+[^:\n]*)?:", re.MULTILINE)

_ROW = re.compile(r"^\|([^|]*)\|")  # first cell of a table row
_NAME = re.compile(r"`([A-Z][A-Z0-9_]*)`")  # a row may name two: `A` / `B`

# Same fence rule as scripts/check_links.py.
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_INLINE = re.compile(r"(`+)((?:(?!\1).)+?)\1")


def justfile_recipes() -> set[str]:
    """Every recipe name declared in the repo-root `justfile`."""
    text = JUSTFILE.read_text(encoding="utf-8")
    return {match["name"] for match in RECIPE.finditer(text)} - {"set"}


def published_files() -> list[str]:
    """Repo-relative files a clone carries; see `check_links.published_files`.

    Docs guards check names against this, not the working tree, for the reason given there.
    """
    files = check_links.published_files(REPO_ROOT)
    assert files is not None, "docs guards need git and a work tree"
    return files


def clone_paths() -> frozenset[str]:
    """Every file a clone carries, plus every directory above one."""
    return check_links.clone_paths(published_files())


def documented_list() -> list[str]:
    """Every name in the first cell of a table row, both names of an `A` / `B` cell."""
    names: list[str] = []
    for line in CONFIG_DOC.read_text(encoding="utf-8").splitlines():
        m = _ROW.match(line)
        if m:
            names.extend(_NAME.findall(m.group(1)))
    return names


def documented() -> set[str]:
    return set(documented_list())


@dataclass(frozen=True)
class CodeSpan:
    line: int  # 1-based line number in the markdown file
    text: str  # one fenced-block line, or one inline span without backticks


def code_spans(markdown: str) -> list[CodeSpan]:
    """Every fenced-block line and every inline code span, in document order.

    Fences open/close on ``^ {0,3}(```|~~~)`` (same rule as scripts/check_links.py); the fence
    lines themselves are not returned. Inline spans are read from non-fence lines.
    """
    spans: list[CodeSpan] = []
    fence: str | None = None
    for number, line in enumerate(markdown.splitlines(), start=1):
        m = _FENCE.match(line)
        if fence is None:
            if m:
                fence = m.group(1)[0]
                continue
            spans.extend(CodeSpan(number, s.group(2)) for s in _INLINE.finditer(line))
        elif m and m.group(1)[0] == fence:
            fence = None
        else:
            spans.append(CodeSpan(number, line))
    return spans


_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


def headings_at(markdown: str) -> list[tuple[int, list[str]]]:
    """For each 1-based line, the chain of enclosing heading texts (h1 outermost).

    A deeper heading pops same-or-deeper levels; `#` lines inside fences are not headings.
    A heading line's own chain includes itself.

    >>> headings_at("# A\\n## B\\ntext")[-1]
    (3, ['A', 'B'])
    """
    chain: list[tuple[int, str]] = []
    out: list[tuple[int, list[str]]] = []
    fence: str | None = None
    for number, line in enumerate(markdown.splitlines(), start=1):
        m = _FENCE.match(line)
        if fence is not None:
            if m and m.group(1)[0] == fence:
                fence = None
        elif m:
            fence = m.group(1)[0]
        elif h := _HEADING.match(line):
            level = len(h.group(1))
            while chain and chain[-1][0] >= level:
                chain.pop()
            chain.append((level, h.group(2)))
        out.append((number, [text for _, text in chain]))
    return out


_ENV_LINE = re.compile(r"^([A-Z][A-Z0-9_]*)=(.*)$")
ENV_START = "<!-- quickstart-env:start -->"
ENV_END = "<!-- quickstart-env:end -->"


def env_block(markdown: str) -> dict[str, str]:
    """`KEY=VALUE` lines between the quickstart-env markers; lines outside them are ignored."""
    start = markdown.find(ENV_START)
    end = markdown.find(ENV_END)
    if start == -1 or end == -1 or end < start:
        return {}
    pairs = (_ENV_LINE.match(line.strip()) for line in markdown[start:end].splitlines())
    return {m[1]: m[2] for m in pairs if m}
