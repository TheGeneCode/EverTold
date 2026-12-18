## Phase Context
Phase 1 of 4. Nothing earlier in this strategy (`plans/ops-docs-any-host/strategy-ops-docs-any-host.md`).
This phase adds the accuracy guard every later docs edit runs against: a fast pytest module
that fails when an ops doc names a `just` recipe, script flag, repo path or env var that does not
exist, and fixes whatever it finds in today's docs.
Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it
resumes from its checkpoint.

# Plan: Ops-docs accuracy guard

## Context
The release prompt requires that "every command in `docs/ops/*` exists, every env var named is
in `docs/CONFIGURATION.md`, every file path exists". Today only links and anchors are checked
(`just lint-docs`). Phases 2–4 rewrite most of `docs/ops/`, so the guard lands first and every
rewrite is checked by it.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Recipe-name regex + parser (move, do not copy) | `backend/tests/test_ci_workflow.py:37` `_RECIPE`, `:83` `_justfile_recipes()` |
| Documented config names (move, do not copy) | `backend/tests/test_config_docs.py:12-38` `_DOC`, `_ROW`, `_NAME`, `_read`, `documented_list()`, `documented()` |
| Fence / inline-code / heading patterns to mirror | `scripts/check_links.py:35-38` `_FENCE_RE`, `_INLINE_CODE_RE`, `_HEADING_RE` |
| Test helper import style (rootdir on `sys.path`, no package) | `backend/tests/conftest.py:12` `from factories import SETUP_CODE` |
| Offender-list assertion style | `backend/tests/test_ops_deploy_scripts.py:872-884` (`offenders == []` with `path:line`) |

## Approach
Move the two existing parsers into a new non-test helper module `backend/tests/repo_docs.py`
so the guard and the two current owners share one copy (zero-duplication rule), add a
code-span extractor, then write four offender-list tests. Commands, paths and flags are only
checked inside code (fences and inline code) so English prose ("just the two of them") cannot
false-positive; env vars are checked everywhere because the docs name them in prose. Script-only
variables (read as `NAME="${NAME:-…}"` in `scripts/*.sh` / `ops/backup/*`) count as known: they
are documented in the script header, and `test_config_docs.py` rejects them from
CONFIGURATION.md by design. Not ops-marked: pure file reads, so `just check-fast` runs it.
Rejected: shelling out to `just --summary` (needs `just` on PATH in every test env).

## Implementation Steps
**Model profile:** 0 opus · 4 sonnet · 0 haiku

### Step 1 — `backend/tests/repo_docs.py` (new) and move the shared parsers
**Model:** sonnet — mechanical move plus one small new parser, pinned by existing tests.

Create `backend/tests/repo_docs.py` (module docstring: "Shared readers for repo docs and
config, used by several test modules. Not a test module."):

```python
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
JUSTFILE = REPO_ROOT / "justfile"
CONFIG_DOC = REPO_ROOT / "docs" / "CONFIGURATION.md"

RECIPE = re.compile(...)          # moved verbatim from test_ci_workflow._RECIPE

def justfile_recipes() -> set[str]: ...      # moved verbatim from _justfile_recipes()
def documented_list() -> list[str]: ...      # moved verbatim from test_config_docs
def documented() -> set[str]: ...            # moved verbatim from test_config_docs

@dataclass(frozen=True)
class CodeSpan:
    line: int      # 1-based line number in the markdown file
    text: str      # the code text: one fenced-block line, or one inline span without backticks

def code_spans(markdown: str) -> list[CodeSpan]:
    """Every fenced-block line and every inline code span, in document order.

    Fences open/close on ^ {0,3}(```|~~~) (same rule as scripts/check_links.py); the fence
    lines themselves are not returned. Inline spans use (`+)(?:(?!\\1).)+?\\1 on non-fence lines.
    """
```

Then:
- `backend/tests/test_ci_workflow.py`: delete `_RECIPE` and `_justfile_recipes`; add
  `from repo_docs import RECIPE as _RECIPE, justfile_recipes as _justfile_recipes` so every
  existing call site and the regex unit tests (`test_recipe_regex_*`) keep their names.
  `REPO_ROOT`/`JUSTFILE` there may stay or import from `repo_docs` — prefer import.
- `backend/tests/test_config_docs.py`: delete the moved names; add
  `from repo_docs import documented, documented_list` (keep `_ENV_KEY`, `_COMPOSE_REF`, the
  worker regexes and the other `*_names()` functions where they are).

### Step 2 — `backend/tests/test_ops_docs_accuracy.py` (new)
**Model:** sonnet — new test module modelled on the offender-list pattern named above.

```python
from __future__ import annotations
import re
from pathlib import Path
from repo_docs import REPO_ROOT, code_spans, documented, justfile_recipes

SCANNED: list[Path] = [
    *sorted((REPO_ROOT / "docs" / "ops").glob("*.md")),
    REPO_ROOT / "README.md",
    REPO_ROOT / "docs" / "USER-GUIDE.md",
]   # phase 2 appends docs/QUICKSTART.md

_JUST = re.compile(r"(?:^|[\s(;&|])just\s+(?P<name>[a-z][a-z0-9-]*)")
_REPO_PATH = re.compile(
    r"(?<![\w./$~-])"
    r"(?P<path>(?:scripts|ops|docs|backend|frontend|worker|\.github)/[A-Za-z0-9_./-]*[A-Za-z0-9_]"
    r"|docker-compose(?:\.[a-z]+)?\.yml|\.env\.example|justfile|Dockerfile)"
)
_SCRIPT_CALL = re.compile(r"(?<![\w./-])(?P<script>scripts/[\w./-]+\.(?:sh|ps1|py))(?P<rest>[^|;&]*)")
_FLAG = re.compile(r"(?<!\S)(?P<flag>--?[A-Za-z][\w-]*)")
_ENV = re.compile(r"\b(?:EVERTOLD|RESTIC|LITESTREAM|WHISPER|CLOUDFLARE|UPTIME|COMPOSE)_[A-Z0-9_]*[A-Z0-9]\b")
_SCRIPT_DEFAULT = re.compile(r"\b(?P<name>[A-Z][A-Z0-9_]*)=\"?\$\{(?P=name):-")
_SCRIPT_SOURCES = ("scripts/*.sh", "ops/backup/*")

# Names that are neither app config nor a script default, each with the reason. Start empty;
# add only when a doc legitimately names a third-party variable with one of the prefixes above.
_EXTERNAL: dict[str, str] = {}
```

Helper `script_defaults() -> set[str]`: `_SCRIPT_DEFAULT` over every file matched by
`_SCRIPT_SOURCES` (skip directories/binaries; read utf-8).

Tests (each builds `offenders: list[str]` as `f"{rel}:{line}: {token}"` and asserts `== []`):
1. `test_every_just_recipe_named_in_docs_exists` — `_JUST` over every `CodeSpan.text`; name
   not in `justfile_recipes()` → offender.
2. `test_every_repo_path_named_in_docs_exists` — `_REPO_PATH` over code spans; skip tokens
   containing `*`, `<`, `{`, `$`; strip a trailing `.` or `:`; `(REPO_ROOT / path).exists()`
   is False → offender.
3. `test_every_script_flag_named_in_docs_exists` — `_SCRIPT_CALL` over code spans; for each
   `_FLAG` in `rest`, the flag string must occur in the script's text (script must exist —
   test 2 reports missing scripts, so skip here if absent).
4. `test_every_env_var_named_in_docs_is_known` — `_ENV` over the whole file text (prose
   included), line numbers from the match offset; unknown = not in
   `documented() | script_defaults() | set(_EXTERNAL)`.

### Step 3 — Run the guard and fix the docs it flags
**Model:** sonnet — judgment per offender, but each is a one-line doc fix.

Run only the new module: `cd backend && uv run pytest -q tests/test_ops_docs_accuracy.py`.
For each offender, fix the **doc** (never the code) so it names what really exists: the
recipe or script the text meant, the current path, the current flag, the current variable.
If the right fix is unclear, or an offender shows real code is missing (a documented feature
that does not exist), stop and ask the user — do not invent a recipe/flag to satisfy the test.
If a pattern produces a false positive (e.g. a container path like `ops/...` inside an image),
tighten the regex and add a unit cell in Step 4 rather than an `_EXTERNAL` entry. Record the
fix count in the phase report.

### Step 4 — Unit cells for the helpers
**Model:** sonnet — small, from the Tests table.

Add to `backend/tests/test_ops_docs_accuracy.py` (pure, no fixtures) the helper cells listed
in the Tests table below.

## Tests
Shared helper file: `backend/tests/repo_docs.py`. All in `backend/tests/test_ops_docs_accuracy.py`
unless noted; none uses `client`/`db_session`.

| Test | Setup | Expected |
|---|---|---|
| `test_every_just_recipe_named_in_docs_exists` | real docs | `[]` |
| `test_every_repo_path_named_in_docs_exists` | real docs | `[]` |
| `test_every_script_flag_named_in_docs_exists` | real docs | `[]` |
| `test_every_env_var_named_in_docs_is_known` | real docs | `[]` |
| `test_code_spans_reads_fences_and_inline` | md string: prose with `` `just a` ``, a ``` fence with two lines, a `~~~` fence | 1 inline span + 3 fence lines, correct 1-based line numbers, fence markers excluded |
| `test_code_spans_ignores_prose_just` | `"just the two of them"` outside code | `_JUST` finds nothing in `code_spans()` output |
| `test_env_regex_skips_prefix_fragments` | `"EVERTOLD_NAS_* vars and EVERTOLD_NAS_HOST"` | matches only `EVERTOLD_NAS_HOST` |
| `test_repo_path_regex_skips_absolute_and_container_paths` | `"/opt/evertold/repo/scripts/x.sh ./scripts/y.sh scripts/z.sh"` | matches only `scripts/z.sh` (and `./` form is excluded by the `.`/`/` lookbehind — assert whichever the regex does, and document it) |
| `test_script_defaults_reads_bash_default_assignments` | real `scripts/nas-update.sh` | contains `REPO_DIR` and `DEPLOY_ALERT_URL` |
| existing `test_ci_workflow.py` + `test_config_docs.py` | unchanged | still green after the move |

## Verification
- `just check-fast` (lint at 0 warnings + unit tests, both stacks).
- `just lint-docs` (Step 3 edits docs; links and anchors stay green).
- Smoke: rename one recipe reference in a scratch copy of `docs/ops/UPDATE.md` to `just no-such-recipe`,
  run `cd backend && uv run pytest -q tests/test_ops_docs_accuracy.py` → one offender
  `docs/ops/UPDATE.md:<n>: no-such-recipe`; revert.
