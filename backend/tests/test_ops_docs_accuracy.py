"""Ops docs only name recipes, paths, script flags and env vars that exist.

`just lint-docs` checks links and anchors; this guard checks the *commands and names* an
operator would copy. Commands, paths and flags are only read inside code (fences and inline
code) so English prose ("just the two of them") cannot false-positive; env vars are checked
everywhere because the docs name them in prose. Pure file reads: not ops-marked.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from repo_docs import (
    REPO_ROOT,
    CodeSpan,
    clone_paths,
    code_spans,
    documented,
    headings_at,
    justfile_recipes,
)

SCANNED: list[Path] = [
    *sorted((REPO_ROOT / "docs" / "ops").glob("*.md")),
    REPO_ROOT / "README.md",
    REPO_ROOT / "docs" / "USER-GUIDE.md",
    REPO_ROOT / "docs" / "QUICKSTART.md",
]

_JUST = re.compile(r"(?:^|[\s(;&|])just\s+(?P<name>[a-z][a-z0-9-]*)")
_REPO_PATH = re.compile(
    r"(?<![\w./$~-])"
    r"(?P<path>(?:scripts|ops|docs|backend|frontend|worker|\.github)/[A-Za-z0-9_./-]*[A-Za-z0-9_]"
    r"|docker-compose(?:\.[a-z]+)?\.yml|\.env\.example|justfile|Dockerfile)"
)
_SCRIPT_CALL = re.compile(
    r"(?<![\w./-])(?P<script>scripts/[\w./-]+\.(?:sh|ps1|py))(?P<rest>[^|;&)]*)"
)
_FLAG = re.compile(r"(?<!\S)(?P<flag>--?[A-Za-z][\w-]*)")
_ENV = re.compile(
    r"\b(?:EVERTOLD|RESTIC|LITESTREAM|WHISPER|CLOUDFLARE|UPTIME|COMPOSE)_[A-Z0-9_]*[A-Z0-9]\b"
)
_SCRIPT_DEFAULT = re.compile(r"\b(?P<name>[A-Z][A-Z0-9_]*)=\"?\$\{(?P=name):-")
_SCRIPT_SOURCES = ("scripts/*.sh", "ops/backup/*")

# Names that are neither app config nor a script default, each with the reason. Start empty;
# add only when a doc legitimately names a third-party variable with one of the prefixes above.
_EXTERNAL: dict[str, str] = {}

# Repo paths that exist only at runtime (gitignored), each with the reason a doc names it.
_RUNTIME_PATHS: dict[str, str] = {
    "backend/data/checkpoints": "dev-checkout location of <EVERTOLD_DATA_DIR>/checkpoints",
}


def script_defaults() -> set[str]:
    """Variables scripts read as `NAME="${NAME:-default}"`; documented in script headers."""
    found: set[str] = set()
    for pattern in _SCRIPT_SOURCES:
        for path in REPO_ROOT.glob(pattern):
            if path.is_file():
                found |= {m["name"] for m in _SCRIPT_DEFAULT.finditer(path.read_text("utf-8"))}
    return found


def _rel(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def _spans(path: Path) -> list[CodeSpan]:
    return code_spans(path.read_text(encoding="utf-8"))


def test_every_just_recipe_named_in_docs_exists() -> None:
    recipes = justfile_recipes()
    offenders = [
        f"{_rel(doc)}:{span.line}: {m['name']}"
        for doc in SCANNED
        for span in _spans(doc)
        for m in _JUST.finditer(span.text)
        if m["name"] not in recipes
    ]
    assert offenders == []


def test_runtime_path_allowlist_holds_only_untracked_paths() -> None:
    # An entry that a clone does carry is stale and would mask that path going missing later.
    assert sorted(_RUNTIME_PATHS.keys() & clone_paths()) == []


def test_every_repo_path_named_in_docs_exists() -> None:
    # Checked against what a clone carries, not the working tree: a gitignored path that exists
    # on a dev machine would pass here and fail on a clean CI checkout.
    present = clone_paths()
    offenders: list[str] = []
    for doc in SCANNED:
        for span in _spans(doc):
            for m in _REPO_PATH.finditer(span.text):
                token = m["path"]
                if any(ch in token for ch in "*<{$"):
                    continue
                token = token.rstrip(".:")
                if token not in present and token not in _RUNTIME_PATHS:
                    offenders.append(f"{_rel(doc)}:{span.line}: {token}")
    assert offenders == []


def test_every_script_flag_named_in_docs_exists() -> None:
    offenders: list[str] = []
    for doc in SCANNED:
        for span in _spans(doc):
            for call in _SCRIPT_CALL.finditer(span.text):
                script = REPO_ROOT / call["script"]
                if not script.is_file():
                    continue  # the path test reports a missing script
                body = script.read_text(encoding="utf-8")
                offenders.extend(
                    f"{_rel(doc)}:{span.line}: {call['script']} {f['flag']}"
                    for f in _FLAG.finditer(call["rest"])
                    if f["flag"] not in body
                )
    assert offenders == []


def test_every_env_var_named_in_docs_is_known() -> None:
    known = documented() | script_defaults() | set(_EXTERNAL)
    offenders: list[str] = []
    for doc in SCANNED:
        text = doc.read_text(encoding="utf-8")
        for m in _ENV.finditer(text):
            if m.group(0) not in known:
                line = text.count("\n", 0, m.start()) + 1
                offenders.append(f"{_rel(doc)}:{line}: {m.group(0)}")
    assert offenders == []


def test_code_spans_reads_fences_and_inline() -> None:
    md = "intro `just a` here\n```bash\none\ntwo\n```\nprose\n~~~\nthree\n~~~\n"
    spans = [(s.line, s.text) for s in code_spans(md)]
    assert spans == [(1, "just a"), (3, "one"), (4, "two"), (8, "three")]


def test_code_spans_ignores_prose_just() -> None:
    spans = code_spans("just the two of them")
    assert [m for s in spans for m in _JUST.finditer(s.text)] == []


def test_code_spans_other_fence_char_does_not_close_fence() -> None:
    md = "~~~\n```\ninside\n```\n~~~\n`after`\n"
    assert [(s.line, s.text) for s in code_spans(md)] == [
        (2, "```"),
        (3, "inside"),
        (4, "```"),
        (6, "after"),
    ]


def test_code_spans_double_backtick_inline_keeps_single_backtick() -> None:
    assert [s.text for s in code_spans("see ``a ` b`` ok")] == ["a ` b"]


def test_just_regex_requires_word_boundary_before_just() -> None:
    found = [m["name"] for m in _JUST.finditer("adjust foo; just bar && just baz (just qux")]
    assert found == ["bar", "baz", "qux"]


def test_env_regex_skips_prefix_fragments() -> None:
    found = [m.group(0) for m in _ENV.finditer("EVERTOLD_NAS_* vars and EVERTOLD_NAS_HOST")]
    assert found == ["EVERTOLD_NAS_HOST"]


def test_repo_path_regex_skips_absolute_and_container_paths() -> None:
    # The `/` and `.` lookbehind excludes absolute (`/opt/.../scripts/x.sh`) and `./` forms.
    text = "/opt/evertold/repo/scripts/x.sh ./scripts/y.sh scripts/z.sh"
    assert [m["path"] for m in _REPO_PATH.finditer(text)] == ["scripts/z.sh"]


def test_script_defaults_reads_bash_default_assignments() -> None:
    assert {"REPO_DIR", "DEPLOY_ALERT_URL"} <= script_defaults()


RUNBOOKS: list[Path] = [
    REPO_ROOT / "docs" / "QUICKSTART.md",
    *(
        REPO_ROOT / "docs" / "ops" / name
        for name in (
            "DEPLOY.md",
            "UPDATE.md",
            "BACKUPS.md",
            "RESTORE-DRILL.md",
            "CHECKPOINTS.md",
            "OPS-CHECKS.md",
            "TRANSCRIPTION.md",
            "VPS-MIGRATION.md",
        )
    ),
]
_HEADER_MARKERS = ("**Who this is for:**", "**You need:**", "**Time:**")


def test_every_runbook_opens_with_who_needs_time() -> None:
    offenders: list[str] = []
    for doc in RUNBOOKS:
        lines = doc.read_text(encoding="utf-8").splitlines()
        title = next(i for i, line in enumerate(lines) if line.startswith("# "))
        header = lines[title + 1 : title + 16]
        offenders.extend(
            f"{_rel(doc)}: missing {marker}"
            for marker in _HEADER_MARKERS
            if not any(line.startswith(marker) for line in header)
        )
    assert offenders == []


_SYNOLOGY_TOKEN = re.compile(r"/volume\d+|\bDSM\b|Container Manager")
_ANCHOR_LINK = re.compile(r"\[[^\]]*\]\(#[^)]*\)")  # a pointer to a Synology section is fine
_SYNOLOGY_HEADING = re.compile(r"synology|helper scripts", re.I)


def synology_offenders(rel: str, markdown: str) -> list[str]:
    """Lines naming Synology specifics outside a Synology / helper-scripts section."""
    lines = markdown.splitlines()
    return [
        f"{rel}:{number}: {lines[number - 1].strip()[:80]}"
        for number, chain in headings_at(markdown)
        if _SYNOLOGY_TOKEN.search(_ANCHOR_LINK.sub("", lines[number - 1]))
        and not any(_SYNOLOGY_HEADING.search(h) for h in chain)
    ]


def test_synology_specifics_live_only_in_labelled_sections() -> None:
    docs = [*(REPO_ROOT / "docs" / "ops").glob("*.md"), REPO_ROOT / "docs" / "QUICKSTART.md"]
    offenders = [
        o
        for doc in sorted(docs)
        for o in synology_offenders(_rel(doc), doc.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_headings_at_tracks_nesting() -> None:
    md = "# A\n## B\ntext\n## C\n### D\ntext\n"
    chains = dict(headings_at(md))
    assert chains[3] == ["A", "B"]
    assert chains[6] == ["A", "C", "D"]


def test_headings_at_ignores_hash_lines_in_fences() -> None:
    md = "# A\n## B\n```sh\n# not a heading\n```\ntext\n"
    chains = dict(headings_at(md))
    assert chains[4] == ["A", "B"]
    assert chains[6] == ["A", "B"]


def test_synology_guard_flags_unlabelled_volume_path() -> None:
    assert len(synology_offenders("x.md", "## Backups\n/volume1/x\n")) == 1


def test_synology_guard_allows_helper_scripts_section() -> None:
    md = "## Optional: push-to-NAS helper scripts\n### Setup\nDSM\n"
    assert synology_offenders("x.md", md) == []


@pytest.mark.parametrize("token", ["/volume2/x", "DSM", "Container Manager"])
def test_synology_guard_flags_each_token(token: str) -> None:
    assert len(synology_offenders("x.md", f"## Backups\n{token}\n")) == 1


def test_synology_guard_ignores_anchor_link_text_only() -> None:
    assert synology_offenders("x.md", "## A\n[Example: Synology DSM](#example)\n") == []
    assert len(synology_offenders("x.md", "## A\n[see](#a) then /volume1/x\n")) == 1


# Runbooks are for any Steward: no first-person maintainer setup in public instructions.
_MAINTAINER_VOICE = re.compile(r"\bthe maintainer\b|\bmaintainer's\b", re.I)
VOICE_DOCS: list[Path] = [*RUNBOOKS, REPO_ROOT / "docs" / "CONFIGURATION.md"]


def maintainer_voice_offenders(rel: str, markdown: str) -> list[str]:
    """`rel:line: text` for each line that frames instructions as the maintainer's own setup."""
    return [
        f"{rel}:{number}: {line.strip()[:80]}"
        for number, line in enumerate(markdown.splitlines(), start=1)
        if _MAINTAINER_VOICE.search(line)
    ]


def test_runbooks_are_written_for_any_reader() -> None:
    offenders = [
        o
        for doc in VOICE_DOCS
        for o in maintainer_voice_offenders(_rel(doc), doc.read_text(encoding="utf-8"))
    ]
    assert offenders == []


@pytest.mark.parametrize(
    "s", ["The maintainer runs this", "the maintainer's setup", "THE MAINTAINER"]
)
def test_maintainer_voice_flags_phrase(s: str) -> None:
    found = maintainer_voice_offenders("d.md", f"ok\n{s}\n")
    assert len(found) == 1
    assert found[0].startswith("d.md:2:")


def test_maintainer_voice_ignores_other_words() -> None:
    assert maintainer_voice_offenders("d.md", "maintainers of forks\nmaintenance window\n") == []
