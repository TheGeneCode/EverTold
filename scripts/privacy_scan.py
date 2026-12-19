"""Scan a git repository for private strings listed in a local, untracked denylist.

Before Evertold goes public, neither HEAD nor the (rewritten) history may contain the
maintainer's private strings: email, LAN IPs/hostnames, NAS account, OS user name in paths,
private sibling repo names, family names, tunnel/backup hostnames. Gitleaks finds secrets, not
these. This script checks a source set against ``<repo>/.publish-denylist`` and reports every
hit with the matched value *masked* -- locations are redacted too, because a path or an email
address *is* the value.

The denylist is local-only and is never committed (see ``plans/complete/public-release/README.md``).
Never ``cat`` it into a log; run this scanner instead.

Denylist format (one entry per line):

- Each line is stripped. Empty lines and lines starting with ``#`` are skipped (comments are
  only allowed on their own line).
- Optional replacement suffix: if a line contains ``==>``, only the text before the **last**
  ``==>`` is used (``git filter-repo --replace-text`` uses the suffix; the scanner ignores it).
- ``regex:PATTERN`` is compiled as written (case-sensitive unless the pattern uses ``(?i)``).
- ``literal:TEXT`` or plain ``TEXT`` is a literal, matched case-insensitively.
- ``glob:`` entries (a filter-repo form) are rejected rather than silently never matching.
- A literal shorter than 3 characters, an empty regex, a regex that fails to compile or a regex
  that matches the empty string raises ``DenylistError``. The error names the entry by its
  1-based line number only, never by its text.

Modes (mutually exclusive; default is tracked):

- tracked: every path in the index and its index blob content.
- ``--staged``: added/copied/modified/renamed paths in the index and their staged content.
- ``--message-file PATH``: a commit message file (git ``#`` comment lines removed).
- ``--history``: every blob, path, commit message, author/committer ident, ref name and
  annotated tag (tagger ident and message) reachable from ``--all``.
- ``--emit-replace-text PATH``: translate the denylist into a ``git filter-repo --replace-text``
  / ``--replace-message`` file at PATH (LF line endings). Plain and ``literal:`` entries become
  ``regex:(?i)<re.escape(literal)>`` because filter-repo matches literals case-sensitively and
  applies them before all regexes. This keeps "the rewrite removes what the scan finds" true and
  makes lines apply in file order. Put a longer entry before a shorter one it contains. A
  missing or empty denylist is exit 2 here, not SKIPPED: an empty replace file would make the
  rewrite a silent no-op.

Exit codes:

- 0: no hits, or the denylist is missing/empty (prints a ``SKIPPED`` line).
- 1: at least one hit.
- 2: invalid denylist, unreadable input, or a git failure.
"""

from __future__ import annotations

import argparse
import contextlib
import re
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO

_MIN_LITERAL_LEN = 3
_SINGLE_LINE_KINDS = frozenset({"path", "author", "committer", "ref"})
_SCISSORS = "# ------------------------ >8 ------------------------"
_GITLINK_MODE = "160000"


@dataclass(frozen=True)
class Entry:
    """One compiled denylist entry; ``line_no`` is the only way hits refer to it."""

    line_no: int
    pattern: re.Pattern[str]


@dataclass(frozen=True)
class Source:
    """A piece of text to scan.

    ``kind`` is one of content, path, message, author, committer, ref, tag.
    """

    kind: str
    location: str
    text: str


@dataclass(frozen=True)
class Hit:
    """One denylist match. ``location`` is already redacted; ``masked`` is the masked value."""

    kind: str
    location: str
    line: int | None
    entry: int
    masked: str


class DenylistError(ValueError):
    """The denylist is malformed. Messages name entry line numbers only, never entry text."""


# --------------------------------------------------------------------------- pure core


def parse_denylist(text: str) -> list[Entry]:
    """Parse denylist text into compiled entries (see the module docstring for the format)."""
    entries: list[Entry] = []
    for line_no, raw in enumerate(text.split("\n"), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "==>" in line:
            line = line.rsplit("==>", 1)[0].strip()
        entries.append(Entry(line_no=line_no, pattern=_compile_entry(line, line_no)))
    return entries


def to_replace_text(text: str) -> str:
    """Denylist text -> filter-repo expressions file content (see module docstring)."""
    parse_denylist(text)  # same validation and line-numbered errors as the scanner
    out: list[str] = []
    for raw in text.split("\n"):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        body, sep, replacement = line.rpartition("==>") if "==>" in line else (line, "", "")
        body, replacement = body.strip(), replacement.strip()
        if body.startswith("regex:"):
            out.append(body + (f"==>{replacement}" if sep else ""))  # same re semantics both sides
            continue
        literal = body.removeprefix("literal:")
        suffix = f"==>{replacement.replace(chr(92), chr(92) * 2)}" if sep else ""  # re.sub template
        out.append(f"regex:(?i){re.escape(literal)}{suffix}")
    return "".join(f"{line}\n" for line in out)


def _compile_entry(line: str, line_no: int) -> re.Pattern[str]:
    """Compile one stripped denylist entry; errors name ``line_no`` only."""
    if line.startswith("regex:"):
        source = line[len("regex:") :]
        if not source:
            raise DenylistError(f"denylist entry #{line_no}: empty regex")
        try:
            pattern = re.compile(source)
        except re.error:
            raise DenylistError(f"denylist entry #{line_no}: regex does not compile") from None
        if pattern.fullmatch("") is not None:
            raise DenylistError(f"denylist entry #{line_no}: regex matches the empty string")
        return pattern
    if line.startswith("glob:"):
        raise DenylistError(f"denylist entry #{line_no}: glob: entries are not supported")
    literal = line.removeprefix("literal:")
    if len(literal) < _MIN_LITERAL_LEN:
        raise DenylistError(
            f"denylist entry #{line_no}: literal shorter than {_MIN_LITERAL_LEN} characters"
        )
    return re.compile(re.escape(literal), re.IGNORECASE)


def mask(value: str) -> str:
    """Mask a matched value: ``""`` -> ``""``, one char -> ``"*"``, else first char + ``***``."""
    if not value:
        return ""
    if len(value) == 1:
        return "*"
    return value[0] + "***"


def redact(text: str, entries: Sequence[Entry]) -> str:
    """Replace every match of every entry in ``text`` with its mask.

    Spans are collected on the original text and overlapping spans merged first, so one
    entry's replacement can never hide (and leave visible) part of another entry's match.
    """
    spans = sorted(
        (m.start(), m.end())
        for entry in entries
        for m in entry.pattern.finditer(text)
        if m.end() > m.start()
    )
    if not spans:
        return text
    merged: list[list[int]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    parts: list[str] = []
    cursor = 0
    for start, end in merged:
        parts.append(text[cursor:start])
        parts.append(mask(text[start:end]))
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


def scan_source(source: Source, entries: Sequence[Entry]) -> list[Hit]:
    """Return one Hit per non-empty match of every entry on every ``\\n``-separated line."""
    location = redact(source.location, entries)
    single_line = source.kind in _SINGLE_LINE_KINDS
    return [
        Hit(
            kind=source.kind,
            location=location,
            line=None if single_line else line_no,
            entry=entry.line_no,
            masked=mask(match.group()),
        )
        for line_no, line in enumerate(source.text.split("\n"), start=1)
        for entry in entries
        for match in entry.pattern.finditer(line)
        if match.end() > match.start()
    ]


def format_hit(hit: Hit) -> str:
    """Render a hit as ``<kind> <location>[:<line>]: denylist entry #<n> (<masked>)``."""
    where = hit.location if hit.line is None else f"{hit.location}:{hit.line}"
    return f"{hit.kind} {where}: denylist entry #{hit.entry} ({hit.masked})"


# --------------------------------------------------------------------------- git readers


def _decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def _git(repo: Path, *args: str, stdin: bytes | None = None) -> bytes:
    """Run ``git -C <repo> <args>`` and return stdout; raises CalledProcessError on failure."""
    result = subprocess.run([*_git_base(repo), *args], input=stdin, capture_output=True, check=True)
    return result.stdout


def _git_base(repo: Path) -> list[str]:
    # Config that could inject extra lines into machine-parsed output is pinned off.
    return [
        "git",
        "-C",
        str(repo),
        "-c",
        "color.ui=false",
        "-c",
        "log.showSignature=false",
    ]


def _feed(stream: IO[bytes], shas: Iterable[str]) -> None:
    """Writer thread: send one sha per line to ``cat-file --batch`` then close its stdin."""
    try:
        for sha in shas:
            stream.write(f"{sha}\n".encode("ascii"))
    except (BrokenPipeError, OSError):
        pass  # git exited early; the reader reports the failure via the return code.
    finally:
        with contextlib.suppress(OSError):
            stream.close()


def _read_blobs(repo: Path, shas: Sequence[str]) -> Iterator[tuple[str, bytes]]:
    """Yield ``(sha, content)`` for each sha from a single ``git cat-file --batch`` process.

    Stdin is written from a thread and stdout read here, so neither pipe can fill up and
    deadlock on a large repo. A missing object is an error, never a silent skip.
    """
    if not shas:
        return
    cmd = [*_git_base(repo), "cat-file", "--batch"]
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err)
        assert proc.stdin is not None and proc.stdout is not None
        writer = threading.Thread(target=_feed, args=(proc.stdin, list(shas)), daemon=True)
        writer.start()
        finished = False
        try:
            for expected in shas:
                header = proc.stdout.readline()
                fields = header.decode("ascii", errors="replace").split()
                if len(fields) != 3 or fields[0] != expected:
                    raise subprocess.CalledProcessError(
                        proc.poll() or 1,
                        cmd,
                        stderr=b"cat-file: missing or unreadable object",
                    )
                size = int(fields[2])
                data = proc.stdout.read(size)
                proc.stdout.read(1)  # trailing LF
                if len(data) != size:
                    raise subprocess.CalledProcessError(
                        proc.poll() or 1, cmd, stderr=b"cat-file: truncated object"
                    )
                yield expected, data
            finished = True
        finally:
            if not finished:
                proc.kill()
            writer.join()
            proc.stdout.close()
            code = proc.wait()
            if finished and code != 0:
                err.seek(0)
                raise subprocess.CalledProcessError(code, cmd, stderr=err.read())


def _index_sources(repo: Path, wanted: set[str] | None) -> Iterator[Source]:
    """Path + content sources for index entries (all, or only paths in ``wanted``)."""
    out = _git(repo, "ls-files", "-s", "-z")
    blobs: list[tuple[str, str]] = []
    seen_paths: set[str] = set()
    for record in out.split(b"\0"):
        if not record:
            continue
        meta, _, raw_path = record.partition(b"\t")
        mode, sha, _stage = meta.decode("ascii").split(" ")
        path = _decode(raw_path)
        if mode == _GITLINK_MODE or (wanted is not None and path not in wanted):
            continue
        if path not in seen_paths:
            seen_paths.add(path)
            yield Source("path", path, path)
        blobs.append((sha, path))
    contents = _read_blobs(repo, [sha for sha, _ in blobs])
    for (_, path), (_, data) in zip(blobs, contents, strict=True):
        yield Source("content", path, _decode(data))


def tracked_sources(repo: Path) -> Iterator[Source]:
    """Every index path and its index blob (gitlinks skipped)."""
    yield from _index_sources(repo, None)


def staged_sources(repo: Path) -> Iterator[Source]:
    """Added/copied/modified/renamed staged paths and their staged (index) blobs."""
    out = _git(repo, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR")
    wanted = {_decode(p) for p in out.split(b"\0") if p}
    if not wanted:
        return
    yield from _index_sources(repo, wanted)


def message_file_sources(path: Path) -> Iterator[Source]:
    """One message source from a commit message file, minus git's ``#`` comment lines."""
    text = _decode(path.read_bytes())
    kept: list[str] = []
    for line in text.split("\n"):
        if line.rstrip("\r") == _SCISSORS:
            break  # git drops everything below the scissors line (commit -v diff).
        if not line.startswith("#"):
            kept.append(line)
    yield Source("message", str(path), "\n".join(kept))


def history_sources(repo: Path) -> Iterator[Source]:
    """Blobs, paths, commit messages/idents, ref names and annotated tags from ``--all``."""
    yield from _history_blobs(repo)
    yield from _history_paths(repo)
    yield from _history_commits(repo)
    yield from _history_refs(repo)


def _history_blobs(repo: Path) -> Iterator[Source]:
    first_path: dict[str, str] = {}
    for line in _decode(_git(repo, "rev-list", "--all", "--objects")).split("\n"):
        if not line:
            continue
        sha, _, path = line.partition(" ")
        first_path.setdefault(sha, path)
    if not first_path:
        return
    check = _git(
        repo,
        "cat-file",
        "--batch-check=%(objectname) %(objecttype)",
        stdin="".join(f"{sha}\n" for sha in first_path).encode("ascii"),
    )
    blobs = [
        fields[0]
        for fields in (line.split(" ") for line in _decode(check).split("\n") if line)
        if len(fields) == 2 and fields[1] == "blob"
    ]
    for sha, data in _read_blobs(repo, blobs):
        yield Source("content", f"blob {sha[:7]} {first_path[sha]}", _decode(data))


def _history_paths(repo: Path) -> Iterator[Source]:
    out = _git(repo, "log", "--all", "--format=", "--name-only", "--no-renames", "-z")
    seen: set[str] = set()
    for raw in out.split(b"\0"):
        path = _decode(raw).strip("\n")
        if path and path not in seen:
            seen.add(path)
            yield Source("path", path, path)


def _history_commits(repo: Path) -> Iterator[Source]:
    out = _git(repo, "log", "--all", "--format=%H%x00%an <%ae>%x00%cn <%ce>%x00%B%x1e")
    for record in _decode(out).split("\x1e"):
        record = record.lstrip("\n")
        if not record:
            continue
        sha, author, committer, message = record.split("\x00", 3)
        location = f"commit {sha[:7]}"
        yield Source("message", location, message)
        yield Source("author", location, author)
        yield Source("committer", location, committer)


def _history_refs(repo: Path) -> Iterator[Source]:
    for ref in _decode(_git(repo, "for-each-ref", "--format=%(refname)")).split("\n"):
        if ref:
            yield Source("ref", ref, ref)
    fmt = "--format=%(refname)%00%(objecttype)%00%(taggername) %(taggeremail)%00%(contents)%1e"
    out = _git(repo, "for-each-ref", "refs/tags", fmt)
    for record in _decode(out).split("\x1e"):
        record = record.lstrip("\n")
        if not record:
            continue
        ref, objtype, tagger, contents = record.split("\x00", 3)
        if objtype != "tag":
            continue  # lightweight tag: %(contents) is the commit message, scanned already.
        yield Source("tag", f"{ref} tagger", tagger)
        if contents:
            yield Source("tag", ref, contents)


# --------------------------------------------------------------------------- CLI


def _toplevel(cwd: Path) -> Path:
    out = subprocess.run(
        ["git", "-C", str(cwd), "rev-parse", "--show-toplevel"],
        capture_output=True,
        check=True,
    ).stdout
    return Path(_decode(out).strip())


def _repo(args: argparse.Namespace) -> Path:
    return args.repo if args.repo is not None else _toplevel(Path.cwd())


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="privacy-scan",
        description="Scan a git repo for strings listed in the local .publish-denylist.",
    )
    parser.add_argument("--repo", type=Path, help="repository root (default: current repo)")
    parser.add_argument(
        "--denylist", type=Path, help="denylist (default: <repo>/.publish-denylist)"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--history", action="store_true", help="scan everything reachable")
    mode.add_argument("--staged", action="store_true", help="scan staged paths and content")
    mode.add_argument("--message-file", type=Path, help="scan a commit message file")
    mode.add_argument(
        "--emit-replace-text",
        type=Path,
        metavar="PATH",
        help="write a filter-repo replace-text file",
    )
    return parser


def _error(message: str, entries: Sequence[Entry]) -> int:
    print(f"privacy-scan: ERROR - {redact(message, entries)}", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Returns 0 (clean or skipped), 1 (hits) or 2 (error)."""
    args = _build_parser().parse_args(argv)
    entries: list[Entry] = []
    text = ""
    try:
        # The repo is resolved lazily: --message-file with --denylist needs no repository.
        denylist: Path = (
            args.denylist if args.denylist is not None else _repo(args) / ".publish-denylist"
        )
        if denylist.is_file():
            text = denylist.read_text(encoding="utf-8-sig", errors="replace")
            entries = parse_denylist(text)
        if args.emit_replace_text is not None:
            if not entries:
                return _error(
                    f"no denylist entries at {denylist}: "
                    "refusing to emit an empty replace-text file",
                    entries,
                )
            args.emit_replace_text.write_text(to_replace_text(text), encoding="utf-8", newline="\n")
            print(f"privacy-scan: wrote {len(entries)} expression(s)")
            return 0
        if not entries:
            print(
                f"privacy-scan: SKIPPED - no denylist entries at {denylist} "
                "(local-only file; see plans/privacy-scrub-tree)"
            )
            return 0
        if args.history:
            mode, sources = "history", history_sources(_repo(args))
        elif args.staged:
            mode, sources = "staged", staged_sources(_repo(args))
        elif args.message_file is not None:
            mode, sources = "message-file", message_file_sources(args.message_file)
        else:
            mode, sources = "tracked", tracked_sources(_repo(args))
        hit_count = 0
        source_count = 0
        locations: set[tuple[str, str]] = set()
        for source in sources:
            source_count += 1
            for hit in scan_source(source, entries):
                print(format_hit(hit))
                hit_count += 1
                locations.add((hit.kind, hit.location))
    except DenylistError as exc:
        return _error(str(exc), entries)
    except subprocess.CalledProcessError as exc:
        detail = _decode(exc.stderr or b"").strip() if isinstance(exc.stderr, bytes) else ""
        return _error(f"git failed (exit {exc.returncode}): {detail}", entries)
    except OSError as exc:
        return _error(f"{type(exc).__name__}: {exc}", entries)
    if hit_count:
        print(f"privacy-scan: {hit_count} hit(s) across {len(locations)} location(s)")
        return 1
    print(f"privacy-scan: 0 hits ({mode}, {source_count} sources)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
