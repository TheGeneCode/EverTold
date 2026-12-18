## Phase Context
Phase 1 of 5. Nothing from this strategy exists yet. This phase adds the link guard that every
later phase depends on: a stdlib Markdown link + anchor checker, its tests, a `just lint-docs`
recipe, and fixes for every link that is broken today. Index:
`plans/readme-docs-restructure/strategy-readme-docs-restructure.md`.
Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` —
it resumes from its checkpoint.

# Plan: Markdown link + anchor checker

## Context
Phases 2–5 move ~80 KB of README text into new files, and every move can break a relative link
or a `#anchor`. Today one known link is already dead (`README.md:15` → `plans/mvp/README.md`,
moved to `plans/complete/mvp/`). A checker that runs inside `check-fast` and CI makes every
later move self-verifying.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Stdlib script loaded by a backend test | `scripts/privacy_scan.py`; loader at `backend/tests/test_privacy_scan.py:13-17` (`importlib.util.spec_from_file_location`, `sys.modules[...] = mod` before `exec_module`) |
| Repo root in tests | `REPO_ROOT = Path(__file__).resolve().parents[2]` (`backend/tests/test_env_example.py:9`) |
| Recipe style | `justfile` `secret-scan:` (line ~87) and `test-api-fast:` comments |
| Pytest markers | `backend/pyproject.toml:90` — the new tests are unmarked (no `ops`: they do not shell out to an ops artefact) |

## Approach
One pure module with small functions: list Markdown files, extract links (skipping fenced
code, inline code and HTML comments), extract anchors with GitHub's slug rules, and resolve
each relative target with exact path case. A pytest test runs it over the real repo, so
`check-fast` (via `test-api-fast`) and CI (via `test-api`) both gate links with no workflow
edit. Rejected: a Node tool such as `markdown-link-check` (a new dependency, network by
default) and running the check only from a recipe (CI would not see it).

## Implementation Steps
**Model profile:** 0 opus · 4 sonnet · 0 haiku

### Step 1 — `scripts/check_links.py`
**Model:** sonnet — fully specified below, with a dense test table behind it.

New file `scripts/check_links.py`, stdlib only, typed, module
docstring with usage. Target ≤ ~220 lines.

```python
"""Check relative links, #anchors and image alt text in the repo's Markdown. Stdlib only.

Usage: python scripts/check_links.py [REPO_ROOT]
Prints `path:line: message` per problem, then `N broken links`; exits 1 if N > 0.
External targets (any URL scheme, or `//host`) are skipped, never fetched.
"""
EXCLUDED_PREFIXES: tuple[str, ...] = ("plans/complete/",)
_FALLBACK_SKIP_DIRS = frozenset({".git", "node_modules", ".venv", "build", ".svelte-kit",
                                 "test-results", "playwright-report", "__pycache__"})

@dataclass(frozen=True)
class Link:
    line: int            # 1-based line in the source file
    target: str          # raw target, angle brackets and title already stripped
    alt: str | None      # alt text for images, None for plain links

@dataclass(frozen=True)
class Problem:
    path: str            # repo-relative, forward slashes
    line: int
    message: str
    def __str__(self) -> str: return f"{self.path}:{self.line}: {self.message}"

def markdown_files(root: Path) -> list[Path]: ...
def github_slug(heading: str) -> str: ...
def anchors(markdown: str) -> set[str]: ...
def links(markdown: str) -> list[Link]: ...
def exists_exact_case(root: Path, rel: PurePosixPath) -> bool: ...
def check_file(root: Path, path: Path, cache: dict[Path, set[str]]) -> list[Problem]: ...
def check_repo(root: Path) -> list[Problem]: ...
def main(argv: Sequence[str] | None = None) -> int: ...
if __name__ == "__main__": sys.exit(main())
```

Rules, each one a test row in the Tests table:
- **`markdown_files`**: `git -C root ls-files -z --cached --others --exclude-standard -- "*.md"`
  (`subprocess.run(..., check=True, capture_output=True)`). Drop paths starting with an
  `EXCLUDED_PREFIXES` entry, and paths that no longer exist on disk (deleted but still in the
  index). If git is missing or fails (`FileNotFoundError`, `CalledProcessError`), fall back to
  `root.rglob("*.md")`, skipping any path with a part in `_FALLBACK_SKIP_DIRS`. Sort the result.
- **Masking**: before extracting anything, blank out fenced blocks (a line starting, after ≤3
  spaces, with ``` or `~~~`, up to the matching closing fence) and `<!-- … -->` comments,
  keeping their newlines so line numbers stay right. In link extraction, also blank inline code
  spans (`` `…` ``, and double-backtick spans).
- **`github_slug`**: strip; drop a trailing closing `#` run (`re.sub(r"\s+#+\s*$", "", s)`);
  replace `[text](url)` with `text`; delete backticks; lowercase; `re.sub(r"[^\w\- ]", "", s)`
  (Unicode `\w`, so `_` and accented letters survive); then replace each space with `-` (no
  collapsing: `a  b` → `a--b`, which is GitHub's behaviour).
- **`anchors`**: ATX headings only (`^ {0,3}(#{1,6})\s+(.*)$`, on masked text). Repeated slugs get
  `-1`, `-2`, … in document order. Also add the `id`/`name` values of `<a id="…">` /
  `<a name="…">` tags.
- **`links`** (on masked text): inline links and images `!?\[([^\]]*)\]\(([^)\s]+|<[^>]+>)(?:\s+"[^"]*")?\)`;
  reference definitions `^ {0,3}\[[^\]]+\]:\s*(\S+)`; HTML `<img … src="…" …>` (alt from its `alt`
  attribute, `""` if the attribute is missing) and `<a … href="…">`. Strip `<…>` around a target.
- **`exists_exact_case`**: walk each component of `rel` from `root`, requiring the name to be in
  `os.listdir(parent)` exactly. `..` and `.` components are resolved with `posixpath.normpath`
  first; a path that leaves the root → `False`.
- **`check_file`**, per link:
  - skip if `re.match(r"[A-Za-z][A-Za-z0-9+.\-]*:", target)` or `target.startswith("//")`;
  - split off `#fragment`; `urllib.parse.unquote` the path part;
  - empty path → the fragment must be in this file's anchors;
  - leading `/` → relative to `root`, else relative to the file's directory;
  - missing (exact case) → `Problem(..., f"broken link: {target}")`;
  - a fragment on a `.md` target → `fragment.lower()` must be in that file's anchors (cache
    anchors per path in `cache`), else `f"missing anchor: {target}"`. A fragment on a non-`.md`
    target (e.g. `#L10`) is not checked;
  - an image (`alt is not None`) with empty or whitespace-only alt →
    `f"image has no alt text: {target}"`.
- **`main`**: root = `Path(argv[0])` if given, else `Path(__file__).resolve().parents[1]`. Print
  each problem, then `f"{len(problems)} broken links"`; return `1 if problems else 0`.

### Step 2 — `backend/tests/test_check_links.py`
**Model:** sonnet — straight from the Tests table, modelled on `test_privacy_scan.py`.

New file `backend/tests/test_check_links.py`. Load the script exactly
as `test_privacy_scan.py:13-17` does (module name `check_links`). Unit rows use `tmp_path` repos
built from small strings, with no `client`/`db_session` fixtures; parametrize the pure
`github_slug` rows. Repo rows call `check_repo(REPO_ROOT)`. For the git-listing row, run
`git init` in `tmp_path` (that is the one subprocess); every other `tmp_path` row passes files
straight to `check_file`, so git is not needed.

### Step 3 — `just lint-docs` recipe
**Model:** sonnet — small edit.

In `justfile`, beside `secret-scan:`, add:

```
# Relative links, #anchors and image alt text in every tracked/untracked *.md outside
# plans/complete/ (scripts/check_links.py, stdlib only). check-fast and CI already run it via
# backend/tests/test_check_links.py; this recipe just prints the readable report.
lint-docs:
    cd backend && uv run python ../scripts/check_links.py ..
```

Do **not** add it to `check-fast` (the pytest test already gates it, so it would run twice).

### Step 4 — Fix every link broken today
**Model:** sonnet — mechanical, driven by the checker's output.

Run `just lint-docs`. For each problem, fix the link in place (smallest change that is true):
- `README.md:15` `plans/mvp/README.md` → `plans/complete/mvp/README.md` (confirm the target
  exists; phase 5 deletes this line anyway).
- `docs/UX-AUDIT.md` and any other `plans/mvp/` links → `plans/complete/mvp/…`.
- Missing anchors: re-point to the real heading's slug.
- If an image fails only on alt text, add alt text that says what the image shows.
Do not edit files under `plans/complete/`. Re-run until `0 broken links`. Then add one line to
`CONTRIBUTING.md` § Before you open a PR: "- Docs: `just lint-docs` checks every relative link
and anchor (also part of `check-fast`)."

## Tests
Shared fixture file: none (a `tmp_path` repo per test). File:
`backend/tests/test_check_links.py`.

| Test | Setup | Expected |
|---|---|---|
| `test_slug_matches_github[...]` (parametrized) | `"Sync API"`, `` "`EVERTOLD_DATA_DIR`" ``, `"Installing it (PWA)"`, `"A  b"`, `"Héllo wörld"`, `"Title ##"`, `"[Link](x.md) text"` | `sync-api`, `evertold_data_dir`, `installing-it-pwa`, `a--b`, `héllo-wörld`, `title`, `link-text` |
| `test_duplicate_headings_get_numbered` | three `## Notes` | `{"notes","notes-1","notes-2"}` ⊆ anchors |
| `test_headings_in_fences_are_not_anchors` | `# real` + fenced `# fake` | `real` in, `fake` not in |
| `test_html_anchor_ids_count` | `<a id="top"></a>` | `top` in anchors |
| `test_ok_relative_link_and_anchor` | `a.md` → `[x](b.md#intro)`, `b.md` has `## Intro` | `[]` |
| `test_broken_file_link` | `[x](missing.md)` | one Problem, line 1, `broken link: missing.md` |
| `test_broken_anchor_same_file` | `[x](#nope)` | `missing anchor: #nope` |
| `test_broken_anchor_other_file` | `[x](b.md#nope)` | `missing anchor: b.md#nope` |
| `test_wrong_case_path_is_broken` | `docs/API.md` exists; link `docs/Api.md` | `broken link` (passes on Windows too) |
| `test_external_and_mailto_skipped` | `https://…`, `mailto:a@b.test`, `//cdn.test/x` | `[]` |
| `test_links_in_code_are_ignored` | link inside a fence and inside `` `[x](nope.md)` `` | `[]` |
| `test_line_numbers_survive_fences` | broken link on line 7 after a 4-line fence | Problem.line == 7 |
| `test_root_relative_and_parent_links` | `docs/x.md` → `[a](/README.md)`, `[b](../README.md)` | `[]` |
| `test_link_escaping_root_is_broken` | `[x](../../outside.md)` | `broken link` |
| `test_percent_encoded_space` | file `my doc.md`, link `my%20doc.md` | `[]` |
| `test_directory_link_ok` | `[x](docs/)` with `docs/` present | `[]` |
| `test_fragment_on_non_markdown_unchecked` | `[x](justfile#L10)` | `[]` |
| `test_reference_definition_checked` | `[x]: missing.md` | `broken link` |
| `test_image_without_alt_flagged` | `![](pic.png)` (file exists) and `<img src="pic.png">` | two `image has no alt text` |
| `test_excluded_prefix_not_scanned` | `git init`; `plans/complete/a.md` with a broken link, `ok.md` clean | `markdown_files` omits it; `check_repo` → `[]` |
| `test_main_exit_codes` | clean repo / one broken | `0` / `1`, last stdout line `1 broken links` |
| `test_repository_markdown_has_no_broken_links` | `check_repo(REPO_ROOT)` | `[]` (message lists each Problem) |

## Verification
- `cd backend && uv run pytest tests/test_check_links.py -q` while iterating (Step 4 of
  `/implement-plan`).
- `just lint-docs` → `0 broken links`.
- `just check-fast` once, at the end (the fast tier: lint at 0 warnings + unit tests).
- Smoke: temporarily change `CONTRIBUTING.md`'s `[Code of Conduct](CODE_OF_CONDUCT.md)` to
  `CODE_OF_CONDUCT.MD`; `just lint-docs` must report `CONTRIBUTING.md:3: broken link:
  CODE_OF_CONDUCT.MD` and exit 1. Revert.
