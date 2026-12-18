"""Structural guards on the public docs: README budget, docs index, image budget."""

from __future__ import annotations

import importlib.util
import posixpath
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "check_links", REPO_ROOT / "scripts" / "check_links.py"
)
assert _spec is not None and _spec.loader is not None
check_links = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("check_links", check_links)  # dataclasses resolve cls.__module__
_spec.loader.exec_module(check_links)

README = REPO_ROOT / "README.md"
DOCS_INDEX = REPO_ROOT / "docs" / "README.md"
README_MAX_BYTES = 14_000
STALE_README_PHRASES = ("Working title", "scaffolding", "plans/mvp")
REQUIRED_README_LINKS = {
    "docs/README.md",
    "LICENSE",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "docs/USER-GUIDE.md",
    "docs/ops/DEPLOY.md",
}
IMAGES = REPO_ROOT / "docs" / "images"
MAX_IMAGE_BYTES = 200 * 1024
EXPECTED_SHOTS = {"journaler-today", "journaler-write", "viewer-reading", "steward-people"}
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
# The maintainer's tracking docs are gitignored and never published (see .gitignore). They
# exist on the maintainer's disk, so a public link to one passes locally and breaks for
# everyone else.
PRIVATE_DOCS = (
    "docs/BACKLOG.md",
    "docs/ENGINEERING-IMPROVEMENTS.md",
    "docs/FUTURE-IDEAS.md",
    "docs/archive",
)
# Naming a private tracking doc is fine only where it describes the maintainer's local
# workflow or drops those files from history. Anywhere else the reader meets a pointer
# they cannot follow (the docs are gitignored and absent from the public history).
_PRIVATE_DOC_NAME = re.compile(r"\b(?:BACKLOG|ENGINEERING-IMPROVEMENTS|FUTURE-IDEAS)\b")
_MENTION_ALLOWED = frozenset(
    {
        ".gitignore",
        "CLAUDE.md",
        "backend/tests/test_docs_structure.py",
        "scripts/publish_rewrite.sh",
    }
)
_MENTION_ALLOWED_PREFIXES = ("plans/", ".claude/")


def private_doc_mentions(rel: str, text: str) -> list[str]:
    """`rel:line` per line of `text` naming a private tracking doc; [] when `rel` is allowed.

    >>> private_doc_mentions("docs/x.md", "see docs/BACKLOG.md\\nfine")
    ['docs/x.md:1']
    """
    if rel in _MENTION_ALLOWED or rel.startswith(_MENTION_ALLOWED_PREFIXES):
        return []
    return [
        f"{rel}:{number}"
        for number, line in enumerate(text.splitlines(), start=1)
        if _PRIVATE_DOC_NAME.search(line)
    ]


def _published_files() -> list[str]:
    """Repo-relative paths a clone would carry: tracked + untracked, never gitignored."""
    out = subprocess.run(
        [
            *("git", "-C", str(REPO_ROOT), "ls-files", "-z"),
            *("--cached", "--others", "--exclude-standard"),
        ],
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8")
    return sorted(rel for rel in out.split("\0") if rel and (REPO_ROOT / rel).is_file())


def _pngs() -> list[Path]:
    return sorted(IMAGES.glob("*.png"))


def _public_docs() -> list[Path]:
    """Published docs/*.md: tracked or addable, never gitignored private files."""
    docs = REPO_ROOT / "docs"
    return [p for p in check_links.markdown_files(REPO_ROOT) if p.is_relative_to(docs)]


def _markdown_text() -> str:
    files = [REPO_ROOT / "README.md", REPO_ROOT / "CONTRIBUTING.md", *_public_docs()]
    return "\n".join(f.read_text(encoding="utf-8") for f in files if f.is_file())


def _targets(md_path: Path) -> set[str]:
    """Link targets of a Markdown file, normalised to repo-relative POSIX paths."""
    base = md_path.parent.relative_to(REPO_ROOT).as_posix()
    out: set[str] = set()
    for link in check_links.links(md_path.read_text(encoding="utf-8")):
        target = link.target.split("#", 1)[0].split("?", 1)[0]
        if not target or ":" in target.split("/", 1)[0]:
            continue  # same-page anchor or external URL
        out.add(posixpath.normpath(posixpath.join(base, target)))
    return out


def test_readme_within_budget() -> None:
    size = README.stat().st_size
    assert size <= README_MAX_BYTES, f"README.md is {size} bytes (max {README_MAX_BYTES})"


def test_readme_has_no_stale_phrases() -> None:
    text = README.read_text(encoding="utf-8")
    assert [p for p in STALE_README_PHRASES if p in text] == []


def test_readme_links_docs_index_and_policies() -> None:
    missing = REQUIRED_README_LINKS - _targets(README)
    assert missing == set()


def test_readme_names_source_url_setting() -> None:
    assert "EVERTOLD_SOURCE_URL" in README.read_text(encoding="utf-8")


def test_docs_index_lists_every_doc() -> None:
    listed = _targets(DOCS_INDEX)
    unlisted = [
        rel
        for p in _public_docs()
        if p != DOCS_INDEX and (rel := p.relative_to(REPO_ROOT).as_posix()) not in listed
    ]
    assert unlisted == [], f"not linked from docs/README.md: {unlisted}"


def test_private_docs_are_ignored_and_unlinked() -> None:
    published = check_links.markdown_files(REPO_ROOT)
    leaked = [p for p in published if p.relative_to(REPO_ROOT).as_posix().startswith(PRIVATE_DOCS)]
    assert leaked == [], f"private docs not gitignored: {leaked}"
    linking = {
        p.relative_to(REPO_ROOT).as_posix(): hits
        for p in published
        if (hits := sorted(t for t in _targets(p) if t.startswith(PRIVATE_DOCS)))
    }
    assert linking == {}, f"public docs link to private tracking docs: {linking}"


def test_no_public_file_names_a_private_tracking_doc() -> None:
    hits: list[str] = []
    for rel in _published_files():
        try:
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # binary (images, fonts)
        hits.extend(private_doc_mentions(rel, text))
    assert hits == [], f"name a private tracking doc (drop the pointer, keep the reasoning): {hits}"


@pytest.mark.parametrize("name", ["BACKLOG", "ENGINEERING-IMPROVEMENTS", "FUTURE-IDEAS"])
def test_private_doc_mentions_flags_each_name(name: str) -> None:
    assert private_doc_mentions("src/a.py", f"x\n# see {name} #3\n") == ["src/a.py:2"]


def test_private_doc_mentions_ignores_lowercase_word() -> None:
    assert private_doc_mentions("docs/a.md", "the backlog of work") == []


@pytest.mark.parametrize(
    "rel",
    [".gitignore", "CLAUDE.md", "plans/x.md", ".claude/CLAUDE.md", "scripts/publish_rewrite.sh"],
)
def test_private_doc_mentions_allows_workflow_paths(rel: str) -> None:
    assert private_doc_mentions(rel, "docs/BACKLOG.md") == []


def test_private_doc_mentions_needs_word_boundary() -> None:
    assert private_doc_mentions("a.md", "XBACKLOGS") == []


def test_doc_images_fit_budget() -> None:
    oversized = [
        f"{p.name}: {p.stat().st_size} bytes" for p in _pngs() if p.stat().st_size > MAX_IMAGE_BYTES
    ]
    assert oversized == [], f"over {MAX_IMAGE_BYTES} bytes: {oversized}"


def test_expected_screenshots_exist() -> None:
    assert {p.stem for p in _pngs()} >= EXPECTED_SHOTS


def test_no_orphan_images() -> None:
    text = _markdown_text()
    orphans = [p.name for p in _pngs() if f"images/{p.name}" not in text]
    assert orphans == []


@pytest.mark.parametrize("png", _pngs(), ids=lambda p: p.name)
def test_images_are_png(png: Path) -> None:
    assert png.read_bytes()[:8] == PNG_MAGIC
