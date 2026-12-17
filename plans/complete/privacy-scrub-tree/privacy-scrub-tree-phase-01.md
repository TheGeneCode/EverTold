## Phase Context
Phase 1 of 3 (strategy: `plans/privacy-scrub-tree/strategy-privacy-scrub-tree.md`; release
context: `plans/public-release/README.md` F2–F7). Nothing is built yet. This phase adds the
local denylist scanner that phases 2 and 3 — and release phase 6's history rewrite — measure
themselves against, and seeds the human's untracked denylist.
Run first. Sized for one `/implement-plan` session; if interrupted, re-run
`/implement-plan <this file>` — it resumes from its checkpoint.

**Never write a private value into a tracked file** (this plan, tests, comments, commit
message). **Never `cat`/Read/grep `.publish-denylist`** — only run the scanner; its output is
masked. Test fixtures use obviously fictional values: `zz-private-sibling`, `198.51.100.7`
(TEST-NET-2), `person@private.invalid`.

# Plan: Local denylist scanner (`just privacy-scan`)

## Context
Before Evertold goes public, HEAD (and later the rewritten history) must contain none of the
maintainer's private strings: email, LAN IPs/hostnames, NAS account, OS user name in paths,
private sibling repo name, family names, tunnel/backup hostnames. Gitleaks finds secrets, not
these. This phase builds a stdlib-only scanner driven by an untracked denylist, so every later
scrub step can be checked with one command and phase 6 can verify its rewrite with the same tool.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Subprocess-module classification guard | `backend/tests/test_pytest_markers.py` (`_OPS_MODULES`, `_NOT_OPS_BY_DESIGN`, `test_every_subprocess_module_is_classified` counts `subprocess.` occurrences) |
| Recipe conventions (comment above recipe, `*args` + `"$@"` with `set positional-arguments`) | `justfile` (`nas-env *args:` recipe) |
| Backend lint scope | `justfile` `lint-api` recipe (`ruff check … src tests alembic`) |
| Ignore file | `.gitignore` (`# Env / secrets` block) |
| Test layering rule (pure cells on pure functions; one wiring test per branch) | `docs/TEST-PERFORMANCE.md` §T6 |

## Approach
A single script `scripts/privacy_scan.py` with a pure core (parse denylist, match, mask) and
thin git readers for four source sets: tracked (index) contents + paths (default), `--staged`,
`--message-file`, and `--history` (all blobs, paths, commit messages, author/committer
name+email, ref names, annotated-tag messages reachable from `--all`). Hits print a location
with the matched span masked — locations themselves are redacted too, because a path or email
*is* the value. Literal entries match case-insensitively (stricter than filter-repo, so the
scan catches case variants a replace missed); `regex:` entries are used as written. Rejected:
putting it in `check-fast` (the denylist is local-only, CI would always skip) and a
`--apply`/replace mode (HEAD fixes are few and reviewed by hand in phase 2; phase 6 uses
`git filter-repo` directly).

## Implementation Steps
**Model profile:** 1 opus · 3 sonnet · 0 haiku

### Step 1 — Scanner core and CLI
**Model:** opus — security tool whose failure mode is silent (a value printed unmasked, or a source set quietly not scanned).

Create `scripts/privacy_scan.py`. Python ≥3.11, **stdlib only**, `from __future__ import
annotations`, type hints on every function, module docstring explaining purpose, the denylist
format and the exit codes, and that the denylist is never committed (release plan
`plans/public-release/README.md`). Must lint clean under the backend's ruff config
(line-length 100).

Denylist format (document in the docstring; parse exactly this):
- Strip each line. Skip empty lines and lines starting with `#` (comments only on their own line).
- Optional replacement suffix: if the line contains `==>`, keep only the text before the
  **last** `==>` (phase 6 uses the suffix for `git filter-repo --replace-text`; the scanner ignores it).
- `regex:PATTERN` → `re.compile(PATTERN)` as written (case-sensitive unless the pattern uses `(?i)`).
- Otherwise literal → `re.compile(re.escape(text), re.IGNORECASE)`.
- Literal shorter than 3 chars, empty regex, or a regex that fails to compile → `DenylistError`
  whose message names the **entry number (1-based line number in the file)** only, never the text.

Types and pure functions:
```python
@dataclass(frozen=True)
class Entry:
    line_no: int            # 1-based line in the denylist file; the only way hits refer to an entry
    pattern: re.Pattern[str]

@dataclass(frozen=True)
class Source:
    kind: str               # "content" | "path" | "message" | "author" | "committer" | "ref" | "tag"
    location: str           # e.g. "backend/x.py", "commit 1a2b3c4", "refs/heads/main"
    text: str

@dataclass(frozen=True)
class Hit:
    kind: str
    location: str           # already redacted
    line: int | None        # 1-based line within text for content/message/tag; None for single-line fields
    entry: int              # Entry.line_no
    masked: str

class DenylistError(ValueError): ...

def parse_denylist(text: str) -> list[Entry]: ...
def mask(value: str) -> str: ...            # "" -> "", 1 char -> "*", else value[0] + "***"
def redact(text: str, entries: Sequence[Entry]) -> str: ...  # every match of every entry -> mask(match)
def scan_source(source: Source, entries: Sequence[Entry]) -> list[Hit]: ...
def format_hit(hit: Hit) -> str: ...        # "<kind> <location>[:<line>]: denylist entry #<n> (<masked>)"
```
`scan_source`: split `text` on `\n`; for each line and entry, every `finditer` match → one Hit
(`line=None` when the source kind is `path`/`author`/`committer`/`ref`). `location` is passed
through `redact` before it is stored. A hit's string form must never contain the matched value
(tests assert this).

Git readers (each returns `Iterator[Source]`; all run `git -C <repo>` via
`subprocess.run([...], capture_output=True, check=True)`; decode bytes as UTF-8 with
`errors="replace"`):
- `tracked_sources(repo)`: `git ls-files -s -z` → for each entry (mode, blob sha, path): a
  `path` source and a `content` source with the **index** blob (read in one
  `git cat-file --batch` process; write `sha\n` per blob, parse `<sha> <type> <size>\n<bytes>\n`).
  Skip gitlinks (mode `160000`).
- `staged_sources(repo)`: paths from `git diff --cached --name-only -z --diff-filter=ACMR`;
  blob shas via `git ls-files -s -z -- <paths>`; same `path` + `content` sources.
- `message_file_sources(path)`: one `message` source from the file, with lines starting with
  `#` removed first (git's comment lines).
- `history_sources(repo)`:
  - blobs: `git rev-list --all --objects` → `sha [path]`; type-filter with
    `git cat-file --batch-check='%(objectname) %(objecttype)'`; `content` sources from
    `--batch` for blobs, location `"blob <sha7> <first-seen path>"`.
  - paths: distinct names from `git log --all --format= --name-only --no-renames -z`
    (includes deleted files) → `path` sources.
  - commits: `git log --all --format=%H%x00%an <%ae>%x00%cn <%ce>%x00%B%x1e` → per commit a
    `message`, `author`, `committer` source, location `"commit <sha7>"`.
  - refs: `git for-each-ref --format=%(refname)` → `ref` sources; annotated tags:
    `git for-each-ref refs/tags --format=%(refname)%00%(contents)%1e` where contents non-empty → `tag`.

CLI `main(argv: list[str] | None = None) -> int` (argparse):
- `--repo PATH` (default: `git rev-parse --show-toplevel` of cwd), `--denylist PATH`
  (default `<repo>/.publish-denylist`), mutually exclusive `--history` / `--staged` /
  `--message-file PATH`.
- Denylist missing, or parses to zero entries → print
  `privacy-scan: SKIPPED - no denylist entries at <path> (local-only file; see plans/privacy-scrub-tree)`
  to stdout, return 0.
- `DenylistError` or `git` failure (`CalledProcessError`, not a repo) → message to stderr, return 2.
- Otherwise print each `format_hit`, then `privacy-scan: <n> hit(s) across <m> location(s)`
  (or `privacy-scan: 0 hits (<mode>, <k> sources)`), return 1 if any hit else 0.
- `if __name__ == "__main__": raise SystemExit(main())`.

### Step 2 — Tests
**Model:** sonnet — rows fully specified in the Tests table.

Create `backend/tests/test_privacy_scan.py`. Load the script without making `scripts/` a
package:
```python
import importlib.util, sys
_PATH = Path(__file__).resolve().parents[2] / "scripts" / "privacy_scan.py"
_spec = importlib.util.spec_from_file_location("privacy_scan", _PATH)
assert _spec is not None and _spec.loader is not None
privacy_scan = importlib.util.module_from_spec(_spec)
sys.modules["privacy_scan"] = privacy_scan  # dataclasses resolve cls.__module__ via sys.modules
_spec.loader.exec_module(privacy_scan)
```
Pure-function cells (no git) per the Tests table, then git-fixture tests using a local
`git_repo(tmp_path)` fixture: `git init -q -b main`, `git config user.name "Fixture"`,
`git config user.email fixture@example.test`, `git config commit.gpgsign false`; helper
`commit(repo, files: dict[str, str], message: str, env: dict | None = None)`. Denylist files are
written to `tmp_path / "denylist"` and passed via `--denylist`. Call `privacy_scan.main([...])`
and assert on the return code plus `capsys` output.

Then classify the module in `backend/tests/test_pytest_markers.py`: add to
`_NOT_OPS_BY_DESIGN`:
`"test_privacy_scan.py": "subject is scripts/privacy_scan.py, imported as Python; the only subprocess is native git (no bash/powershell/docker), fast enough for check-fast"`.

### Step 3 — Ignore rule, recipe, lint scope
**Model:** sonnet — small edits with a named check.

- `.gitignore`, in the `# Env / secrets` block add (comment on its own line above):
  `# Release-privacy inputs: denylist (scripts/privacy_scan.py) and phase-6 filter-repo inputs. Local only, never commit.`
  then `.publish-*`. Confirm with `git check-ignore -v .publish-denylist`.
- `justfile`, near the other ops recipes (after `nas-drift-accept`), add:
  ```
  # Scan for the maintainer's private strings (untracked .publish-denylist; format in
  # scripts/privacy_scan.py). Default: tracked files + paths. `--history`: every blob, path,
  # commit message, author/committer and ref reachable from all refs (release phase 6).
  # No denylist (CI, contributors) -> prints SKIPPED and exits 0, so this is not in check-fast.
  privacy-scan *args:
      uv run --no-project --python 3.13 python scripts/privacy_scan.py "$@"
  ```
- `justfile` `lint-api`: add `../scripts` to both the `ruff check` and `ruff format --check`
  path lists. Confirm the backend config applies with
  `cd backend && uv run ruff check --show-settings ../scripts/privacy_scan.py` (look for
  `line_length = 100`); if it does not, add `--config pyproject.toml` to both invocations.
  `backend/tests/test_ci_workflow.py` asserts on recipe *names* invoked by `ci.yml`, not
  `lint-api`'s body — still run that file afterwards.

### Step 4 — Seed the denylist with the human; baseline report
**Model:** sonnet — interactive gate, no code.

1. Glob for `.publish-denylist`. If absent, Write it with this template (comments only, no values):
   ```
   # .publish-denylist - LOCAL ONLY (gitignored). Never commit, paste or share this file.
   # One entry per line. Blank lines and lines starting with # are ignored.
   #   literal              matched case-insensitively anywhere (min 3 chars)
   #   regex:PATTERN        Python regex as written; add (?i) / \b yourself
   #   ...==>REPLACEMENT    optional; ignored by the scanner, used by phase 6 (git filter-repo)
   # Fill one line per value, for each category:
   # - personal email address(es)
   # - OS user name as it appears in absolute paths (C:\Users\<name>)
   # - NAS LAN IP(s) and hostname(s); the NAS ssh account name; non-standard ssh port if private
   # - private sibling repo name(s) and their env-var prefix
   # - real family names (relatives who use or are written about in the app)
   # - Cloudflare tunnel hostname/domain; Tailscale tailnet name
   # - Backblaze B2 bucket / restic repository host
   ```
   If it exists, do not open it.
2. Ask the human (AskUserQuestion) to fill it in their editor and confirm. Do not ask them to
   paste values into chat. Mention that the author's first name is deliberately **not** listed
   (decision recorded in the strategy).
3. Run `just privacy-scan` and `just privacy-scan --history`. Expect non-zero (HEAD still
   unscrubbed). Prepend to `plans/privacy-scrub-tree/privacy-scrub-tree-phase-02.md`, directly
   under its `## Phase Context` block, a `### Baseline from phase 1` list: per tracked file, the
   hit count and entry numbers (e.g. `docs/archive/BACKLOG-2026.md — 4 hits, entry #7`), plus
   history totals by kind. Paths and counts only; locations are already redacted by the scanner.

## Tests
File: `backend/tests/test_privacy_scan.py` (fixtures local to the file).

| Test | Setup | Expected |
|---|---|---|
| `test_parse_skips_blank_and_comment_lines` | `"\n# x\n  # y\nzz-private-sibling\n"` | 1 entry, `line_no == 4` |
| `test_parse_literal_is_case_insensitive` | literal `zz-private-sibling` | matches `ZZ-Private-Sibling` |
| `test_parse_regex_is_used_as_written` | `regex:\bFixture\b` | matches `Fixture`, not `fixture` nor `Fixtures` |
| `test_parse_strips_replacement_suffix` | `198.51.100.7==>nas.local` | matches the IP; does not match `nas.local` |
| `test_parse_rejects_short_literal_by_entry_number` | line 3 = `ab` | `DenylistError`; message contains `3`, not `ab` |
| `test_parse_rejects_bad_regex_by_entry_number` | `regex:(unclosed` | `DenylistError` naming the entry number only |
| `test_mask_cells` (parametrize) | `""`, `"x"`, `"secret"` | `""`, `"*"`, `"s***"` |
| `test_scan_source_reports_line_and_entry` | content source, hit on line 2, twice on one line | 2 hits on line 2, correct `entry` |
| `test_hit_text_never_contains_value` | path source `docs/zz-private-sibling.md` | `format_hit` output lacks the value; location shows `z***` |
| `test_tracked_content_hit_exits_1` | repo with committed file containing the IP | `main` returns 1; stdout has `content <path>:<line>`; value absent |
| `test_tracked_path_hit_exits_1` | committed file named after the sibling entry | 1; redacted path |
| `test_clean_repo_exits_0` | no matching content | 0; `0 hits` |
| `test_history_finds_deleted_blob_head_does_not` | add file with value, commit, `git rm`, commit | default mode 0; `--history` 1 (`blob` + `path` hits) |
| `test_history_finds_commit_message` | value only in a commit message | `--history` 1, kind `message` |
| `test_history_finds_author_and_committer` (parametrize env `GIT_AUTHOR_EMAIL` / `GIT_COMMITTER_EMAIL` = `person@private.invalid`) | denylist has that email | 1, kind `author` / `committer`, email masked |
| `test_staged_scans_index_not_worktree` | stage clean file, then edit worktree to add value | `--staged` 0; stage the edit → 1 |
| `test_message_file_ignores_git_comment_lines` | message file: value only on a `# ` line; then on a body line | 0, then 1 |
| `test_missing_or_empty_denylist_skips` (parametrize missing / comments-only) | — | 0; stdout contains `SKIPPED` |
| `test_bad_denylist_exits_2` | `regex:(` | 2; stderr names the entry number |
| `test_repo_and_denylist_flags_target_another_clone` | scan `--repo <second repo> --denylist <file outside it>` | hits reported for the second repo (phase 6 contract) |

## Verification
- `just check-fast` (runs `test_privacy_scan.py`, `test_pytest_markers.py`, and the widened `lint-api`).
- `cd backend && uv run pytest tests/test_ci_workflow.py -q` (recipe parse guard after the justfile edit; also inside check-fast — skip if already green there).
- Smoke: `just privacy-scan --denylist does-not-exist` → `SKIPPED`, exit 0.
- Smoke (after Step 4): `just privacy-scan` → non-zero with masked hits, no raw value in the output; `just privacy-scan --history` completes (expect it to take seconds, not minutes) and reports hits by kind.
- `git status --short` shows no `.publish-denylist` (ignored).
