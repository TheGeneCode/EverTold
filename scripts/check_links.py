"""Check relative links, #anchors and image alt text in the repo's Markdown. Stdlib only.

Usage: python scripts/check_links.py [REPO_ROOT]
Prints `path:line: message` per problem, then `N broken links`; exits 1 if N > 0.
External targets (any URL scheme, or `//host`) are skipped, never fetched.
"""

from __future__ import annotations

import posixpath
import re
import subprocess
import sys
import urllib.parse
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

# plans/complete/ is archived history. plans/readme-docs-restructure/ describes files that its
# own phases have yet to create, so its links cannot resolve until the work lands.
EXCLUDED_PREFIXES: tuple[str, ...] = ("plans/complete/", "plans/readme-docs-restructure/")
_FALLBACK_SKIP_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "build",
        ".svelte-kit",
        "test-results",
        "playwright-report",
        "__pycache__",
    }
)

_FENCE_RE = re.compile(r"^ {0,3}(```|~~~)")
_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"(`+)(?:(?!\1).)+?\1")
_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})\s+(.*)$", re.MULTILINE)
_HTML_ANCHOR_RE = re.compile(r"""<a\s[^>]*?\b(?:id|name)\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_URL = r"""((?:[^()\s]|\([^()\s]*\))+|<[^>]+>)(?:\s+"[^"]*")?"""
# Link text may hold one nested image (`[![alt](p.png)](page.md)`); the image is matched on its own.
_INLINE_LINK_RE = re.compile(r"(?<!!)\[((?:[^\[\]]|!\[[^\]]*\]\([^)]*\))*)\]\(" + _URL + r"\)")
_INLINE_IMG_RE = re.compile(r"!\[([^\]]*)\]\(" + _URL + r"\)")
_REF_DEF_RE = re.compile(r"^ {0,3}\[[^\]]+\]:\s*(\S+)", re.MULTILINE)
_IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
_A_TAG_RE = re.compile(r"<a\b[^>]*>", re.IGNORECASE)
_SCHEME_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*:")


@dataclass(frozen=True)
class Link:
    line: int  # 1-based line in the source file
    target: str  # raw target, angle brackets and title already stripped
    alt: str | None  # alt text for images, None for plain links


@dataclass(frozen=True)
class Problem:
    path: str  # repo-relative, forward slashes
    line: int
    message: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.message}"


def published_files(root: Path) -> list[str] | None:
    """Repo-relative files a clean clone carries: tracked + untracked, never gitignored.

    None when git is missing or `root` is not a work tree. Links are resolved against this,
    not the working tree: a gitignored file (runtime data, build output) exists on a dev
    machine but not in a CI checkout, so a disk check passes locally and fails in CI.
    """
    try:
        out = subprocess.run(
            [
                *("git", "-C", str(root), "ls-files", "-z"),
                *("--cached", "--others", "--exclude-standard"),
            ],
            check=True,
            capture_output=True,
        ).stdout.decode("utf-8")
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None
    return sorted(rel for rel in out.split("\0") if rel and (root / rel).is_file())


def clone_paths(files: Sequence[str]) -> frozenset[str]:
    """`files` plus every directory above one, so a link to a directory resolves too."""
    return frozenset(
        {*files, *(str(d) for f in files for d in PurePosixPath(f).parents if str(d) != ".")}
    )


def _select_markdown(root: Path, published: Sequence[str] | None) -> list[Path]:
    if published is None:
        rels = [
            p.relative_to(root).as_posix()
            for p in root.rglob("*.md")
            if not _FALLBACK_SKIP_DIRS.intersection(p.relative_to(root).parts)
        ]
    else:
        rels = [r for r in published if r.endswith(".md")]
    kept = [r for r in rels if not r.startswith(EXCLUDED_PREFIXES) and (root / r).is_file()]
    return sorted(root / r for r in set(kept))


def markdown_files(root: Path) -> list[Path]:
    """Published *.md files (see `published_files`), minus EXCLUDED_PREFIXES."""
    return _select_markdown(root, published_files(root))


def _blank(match: re.Match[str]) -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


def _mask_fences_and_comments(markdown: str) -> str:
    lines = markdown.split("\n")
    fence: str | None = None
    for i, line in enumerate(lines):
        m = _FENCE_RE.match(line)
        if fence is None:
            if m:
                fence = m.group(1)
                lines[i] = ""
        else:
            if m and m.group(1) == fence:
                fence = None
            lines[i] = ""
    return _COMMENT_RE.sub(_blank, "\n".join(lines))


def github_slug(heading: str) -> str:
    """GitHub's heading anchor: `"Sync API"` -> `"sync-api"`."""
    s = heading.strip()
    s = re.sub(r"\s+#+\s*$", "", s)
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = s.replace("`", "").lower()
    s = re.sub(r"[^\w\- ]", "", s)
    return s.replace(" ", "-")


def anchors(markdown: str) -> set[str]:
    masked = _mask_fences_and_comments(markdown)
    found: set[str] = set()
    seen: dict[str, int] = {}
    for m in _HEADING_RE.finditer(masked):
        slug = github_slug(m.group(2))
        n = seen.get(slug, 0)
        seen[slug] = n + 1
        found.add(slug if n == 0 else f"{slug}-{n}")
    found.update(m.group(1) for m in _HTML_ANCHOR_RE.finditer(masked))
    return found


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _attr(tag: str, name: str) -> str | None:
    m = re.search(rf"""\b{name}\s*=\s*(?:"([^"]*)"|'([^']*)')""", tag, re.IGNORECASE)
    return None if m is None else (m.group(1) if m.group(1) is not None else m.group(2))


def links(markdown: str) -> list[Link]:
    masked = _INLINE_CODE_RE.sub(_blank, _mask_fences_and_comments(markdown))
    found: list[Link] = []
    for regex, is_image in ((_INLINE_LINK_RE, False), (_INLINE_IMG_RE, True)):
        for m in regex.finditer(masked):
            target = m.group(2)
            if target.startswith("<") and target.endswith(">"):
                target = target[1:-1]
            alt = m.group(1) if is_image else None
            found.append(Link(_line_of(masked, m.start()), target, alt))
    for m in _REF_DEF_RE.finditer(masked):
        target = m.group(1)
        if target.startswith("<") and target.endswith(">"):
            target = target[1:-1]
        found.append(Link(_line_of(masked, m.start()), target, None))
    for m in _IMG_TAG_RE.finditer(masked):
        src = _attr(m.group(0), "src")
        if src:
            found.append(Link(_line_of(masked, m.start()), src, _attr(m.group(0), "alt") or ""))
    for m in _A_TAG_RE.finditer(masked):
        href = _attr(m.group(0), "href")
        if href:
            found.append(Link(_line_of(masked, m.start()), href, None))
    return sorted(found, key=lambda link: link.line)


def _inside_root(rel: PurePosixPath) -> str | None:
    """`rel` normalised, or None if it climbs out of the repo root."""
    norm = posixpath.normpath(str(rel))
    if norm == ".." or norm.startswith("../") or norm.startswith("/"):
        return None
    return norm


def exists_exact_case(root: Path, rel: PurePosixPath) -> bool:
    """True if `rel` exists under `root` with every component matching case exactly."""
    norm = _inside_root(rel)
    if norm is None:
        return False
    if norm == ".":
        return True
    cur = root
    for part in norm.split("/"):
        try:
            if part not in {c.name for c in cur.iterdir()}:
                return False
        except OSError:
            return False
        cur = cur / part
    return True


def _resolves(root: Path, rel: PurePosixPath, published: frozenset[str] | None) -> bool:
    """Against the clone's paths when known (exact case for free), else the disk."""
    if published is None:
        return exists_exact_case(root, rel)
    norm = _inside_root(rel)
    return norm is not None and (norm == "." or norm in published)


def _anchors_of(path: Path, cache: dict[Path, set[str]]) -> set[str]:
    if path not in cache:
        cache[path] = anchors(path.read_text(encoding="utf-8"))
    return cache[path]


def check_file(
    root: Path,
    path: Path,
    cache: dict[Path, set[str]],
    published: frozenset[str] | None = None,
) -> list[Problem]:
    """Problems in `path`. `published` is `clone_paths(...)`; None checks targets on disk."""
    rel_self = path.relative_to(root).as_posix()
    problems: list[Problem] = []
    for link in links(path.read_text(encoding="utf-8")):
        target = link.target
        if _SCHEME_RE.match(target) or target.startswith("//"):
            continue
        raw_path, _, fragment = target.partition("#")
        file_part = urllib.parse.unquote(raw_path)
        if not file_part:
            if fragment.lower() not in _anchors_of(path, cache):
                problems.append(Problem(rel_self, link.line, f"missing anchor: {target}"))
            dest: Path | None = path
        else:
            base = (
                PurePosixPath(file_part.lstrip("/"))
                if file_part.startswith("/")
                else PurePosixPath(posixpath.dirname(rel_self)) / file_part
            )
            if not _resolves(root, base, published):
                problems.append(Problem(rel_self, link.line, f"broken link: {target}"))
                dest = None
            else:
                dest = root / posixpath.normpath(str(base))
                if (
                    fragment
                    and dest.suffix == ".md"
                    and dest.is_file()
                    and fragment.lower() not in _anchors_of(dest, cache)
                ):
                    problems.append(Problem(rel_self, link.line, f"missing anchor: {target}"))
        if link.alt is not None and not link.alt.strip():
            problems.append(Problem(rel_self, link.line, f"image has no alt text: {target}"))
    return problems


def check_repo(root: Path) -> list[Problem]:
    cache: dict[Path, set[str]] = {}
    files = published_files(root)
    index = None if files is None else clone_paths(files)
    return [p for f in _select_markdown(root, files) for p in check_file(root, f, cache, index)]


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root = Path(args[0]).resolve() if args else Path(__file__).resolve().parents[1]
    problems = check_repo(root)
    for p in problems:
        print(p)
    print(f"{len(problems)} broken links")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
