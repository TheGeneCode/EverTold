# Plan: Split `api/schemas.py` into a per-domain package

## Context

`backend/src/evertold/api/schemas.py` is 1,411 lines and 81 Pydantic models — the largest
file in the backend, over the repo's own ~1000-line modularization rule, and the file that
almost every backend session has to load because every API change edits a schema. This
splits it into `api/schemas/` with one module per router-facing domain, and an `__init__.py`
that re-exports everything so **no import site changes**: routers and tests keep writing
`from evertold.api.schemas import EntryOut`.

This is a pure mechanical move. Every model body, docstring and field comment is relocated
byte-for-byte by a script — nothing is retyped, nothing is reworded, no behavior changes.
The gate is `just lint-api` + `just test-api`, plus a one-off AST-equivalence check that
proves every definition is unchanged.

## Three decisions taken during planning

1. **No `export.py`.** `backend/src/evertold/api/export.py` imports nothing from schemas —
   the archive endpoint streams a `FileResponse` and puts nothing on the wire as JSON. An
   `export.py` schema module would be empty. It is dropped.
2. **`imports.py` added.** Eight symbols for the import-review flow (lines 1243–1411) had no
   home in the original module list. They get `imports.py`, mirroring the real
   `backend/src/evertold/api/imports.py` router.
3. **`common.py` added** for `normalize_optional_email`, the one helper used across domains
   (`auth`'s `BootstrapIn`/`MePatch` and `admin`'s `AdminContactPatch`). The single-domain
   helpers `_strip_required_text` (prompts) and `_strip_required_name` (facts) stay with
   their models.

Final module set: `common`, `auth`, `admin`, `journals`, `entries`, `prompts`, `facts`,
`reactions`, `notifications`, `search`, `sync`, `imports` — 12 modules + `__init__.py`.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The file being split | `backend/src/evertold/api/schemas.py` (1,411 lines, 81 models) |
| Re-export precedent (absolute imports + explicit `__all__`) | `backend/src/evertold/export/__init__.py`, `backend/src/evertold/checkpoint/__init__.py` |
| Ruff config (`select = ["E","F","W","I","UP","B","SIM"]`, line-length 100) | `backend/pyproject.toml` |
| Lint gate | `just lint-api` → `ruff check src tests alembic` + `ruff format --check src tests alembic` |
| Test gate | `just test-api` → `cd backend && uv run pytest -x -q -n auto` (2,933 tests, ~2m08) |
| Only test importing a private helper | `backend/tests/test_import_api.py` → `_conflict_title` |
| Improvement-log entry being closed | `docs/ENGINEERING-IMPROVEMENTS.md` item 3 |

## Approach

The split is driven by a **throwaway extraction script** in the scratchpad, not by hand.
The script holds a `GROUPS` map of `module -> [(start_line, end_line), ...]` and a `HEADERS`
map of `module -> import header`, slices the original file by line range, and concatenates
each module's runs **in original source order**. Slicing rather than retyping is what makes
"keep every docstring and field comment intact" a guarantee instead of a hope.

Why line ranges and not per-class extraction: two top-level comment blocks in the file
(lines 1169–1175, the sync verb table; lines 1272–1274, the `#:` note on
`_CONFLICT_TITLE_FIELD`) sit *between* definitions. Contiguous slicing carries them along
with their neighbours; per-class extraction would orphan them. Both blocks happen to fall
inside a single target module, so no comment crosses a module boundary.

Preserving source order within each module also preserves name resolution: every
same-module dependency (`PersonJournalOut` → `AdminPersonOut`, `IssuedLinkOut` →
`NewPersonOut`, `SearchSnippetOut` → `SearchHitOut` → `SearchGroupOut` → `SearchOut`,
`PromptOut` → `FanoutComposeOut`, `SyncOpResult` → `SyncPushOut`, `ImportCountsOut` →
`ImportPlanOut`) already appears in dependency order in the original file.

There are **no quoted model forward references and no `model_rebuild()` calls** in the file
— verified by AST scan; every quoted annotation is a `Literal[...]` of plain strings, and
the nine `TYPE_CHECKING` names appear only in quoted classmethod signatures
(`def from_hit(cls, hit: "SearchHit") -> "SearchHitOut"`). Pydantic never resolves those,
so splitting the namespace cannot break anything at class-build time.

The cross-module dependency graph is acyclic — `auth`/`admin` → `common`;
`sync` → `entries`, `facts`, `prompts`, `reactions`; everything else is a leaf.

## Implementation Steps

**Model profile:** 0 opus · 5 sonnet · 2 haiku — assumes `/implement-plan` runs on Sonnet.
No escalation needed: every failure mode here is an `ImportError` or a ruff `F821`
(undefined name) / `F401` (unused import), all loud and all caught by the gate.

---

### Step 1 — Write and run the extraction script

**Model:** sonnet — mechanical, but the `GROUPS` map must be transcribed exactly.

Create `<scratchpad>/split_schemas.py` and run it from the repo root with
`uv run --project backend python <scratchpad>/split_schemas.py`.

The script reads `backend/src/evertold/api/schemas.py` and writes 13 files. Do **not**
delete `schemas.py` in this step — a package directory and a module of the same name cannot
coexist, so the script writes to a staging directory (`<scratchpad>/schemas_pkg/`) and
Step 2 moves it into place.

Replace `<scratchpad>` below with the real scratchpad path in both the script body and the
commands.

```python
"""One-off: slice api/schemas.py into api/schemas/. Delete after the refactor lands."""

import ast
import pathlib

SRC = pathlib.Path("backend/src/evertold/api/schemas.py")
OUT = pathlib.Path(r"<scratchpad>/schemas_pkg")

# module -> [(first_line, last_line), ...] into SRC, 1-indexed and inclusive.
# Runs are concatenated in the order given, which is original source order.
GROUPS = {
    "common": [(39, 52)],
    "auth": [(55, 107), (130, 147), (470, 488)],
    "admin": [(150, 416), (466, 467)],
    "journals": [(419, 463), (575, 588), (1113, 1129)],
    "entries": [(491, 572)],
    "prompts": [(591, 673), (713, 749), (911, 1003), (1107, 1110)],
    "facts": [(1006, 1104)],
    "reactions": [(676, 710)],
    "notifications": [(110, 127), (752, 793)],
    "search": [(796, 908)],
    "sync": [(1132, 1240)],
    "imports": [(1243, 1411)],
}

TYPE_ONLY = (
    "    # Type-only: schemas describe the wire, and importing a domain service at runtime"
    " would\n"
    "    # invert that layering (every router imports schemas, not the other way round).\n"
)

HEADERS = {
    "common": (
        '"""Shared validators used by more than one schema module.\n'
        "\n"
        "Anything here is needed by two or more domain modules; a helper used by exactly one\n"
        "belongs next to the models that use it (see `_strip_required_text` in `prompts.py`).\n"
        '"""\n'
    ),
    "auth": (
        '"""Schemas for auth, claim, and the signed-in person\'s own record."""\n'
        "\n"
        "from typing import Literal\n"
        "\n"
        "from pydantic import BaseModel, ConfigDict, Field, field_validator\n"
        "\n"
        "from evertold.api.schemas.common import normalize_optional_email\n"
        "from evertold.auth.passwords import MIN_PASSWORD_LENGTH\n"
    ),
    "admin": (
        '"""Schemas for the Steward\'s admin surface: people, grants, links, email, backups."""\n'
        "\n"
        "from datetime import datetime\n"
        "from typing import Literal\n"
        "\n"
        "from pydantic import BaseModel, Field, field_validator\n"
        "\n"
        "from evertold.api.schemas.common import normalize_optional_email\n"
        "from evertold.models import LinkPurpose\n"
    ),
    "journals": (
        '"""Schemas for journals, their audiences and their cadence."""\n'
        "\n"
        "from datetime import datetime\n"
        "from typing import Self\n"
        "from zoneinfo import ZoneInfo, ZoneInfoNotFoundError\n"
        "\n"
        "from pydantic import BaseModel, ConfigDict, Field, model_validator\n"
        "\n"
        "from evertold.models import Cadence\n"
    ),
    "entries": (
        '"""Schemas for entries: creating one, patching one, and reading one back."""\n'
        "\n"
        "from datetime import date, datetime\n"
        "from typing import Self\n"
        "\n"
        "from pydantic import BaseModel, ConfigDict, model_validator\n"
        "\n"
        "from evertold.models import EntryStatus, OccurredPrecision, Visibility\n"
    ),
    "prompts": (
        '"""Schemas for prompts: the pile, composing, template fan-out and Viewer asks."""\n'
        "\n"
        "from collections.abc import Sequence\n"
        "from datetime import datetime\n"
        "from typing import TYPE_CHECKING, Any\n"
        "\n"
        "from pydantic import BaseModel, ConfigDict, Field, field_validator\n"
        "\n"
        "from evertold.models import PromptSource, PromptState, PromptVisibility\n"
        "\n"
        "if TYPE_CHECKING:\n"
        + TYPE_ONLY
        + "    from evertold.models import Prompt\n"
        "    from evertold.prompts.service import Ask, FanoutPreview\n"
    ),
    "facts": (
        '"""Schemas for Life Facts: the personalization record behind template prompts."""\n'
        "\n"
        "from datetime import datetime\n"
        "from typing import Any, Self\n"
        "\n"
        "from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator\n"
        "\n"
        "from evertold.models import LifeFactKind, LifeFactStatus, Relation\n"
    ),
    "reactions": (
        '"""Schemas for entry reactions."""\n'
        "\n"
        "from datetime import datetime\n"
        "\n"
        "from pydantic import BaseModel, ConfigDict, Field\n"
    ),
    "notifications": (
        '"""Schemas for the notification bell and per-person email preferences."""\n'
        "\n"
        "from datetime import datetime\n"
        "from typing import TYPE_CHECKING\n"
        "\n"
        "from pydantic import BaseModel\n"
        "\n"
        "if TYPE_CHECKING:\n"
        + TYPE_ONLY
        + "    from evertold.notifications.service import NotificationView\n"
    ),
    "search": (
        '"""Schemas for search results."""\n'
        "\n"
        "from datetime import date, datetime\n"
        "from typing import TYPE_CHECKING, Literal\n"
        "\n"
        "from pydantic import BaseModel\n"
        "\n"
        "from evertold.models import EntryStatus, OccurredPrecision\n"
        "\n"
        "if TYPE_CHECKING:\n"
        + TYPE_ONLY
        + "    from evertold.search.service import SearchHit, SearchResults\n"
    ),
    "sync": (
        '"""Schemas for the offline mirror\'s pull/push sync protocol."""\n'
        "\n"
        "from typing import Any, Literal\n"
        "\n"
        "from pydantic import BaseModel, Field\n"
        "\n"
        "from evertold.api.schemas.entries import EntryOut\n"
        "from evertold.api.schemas.facts import LifeFactOut\n"
        "from evertold.api.schemas.prompts import PromptOut\n"
        "from evertold.api.schemas.reactions import ReactionOut\n"
    ),
    "imports": (
        '"""Schemas for importing an archive back into an instance."""\n'
        "\n"
        "from datetime import datetime\n"
        "from typing import TYPE_CHECKING, Any, Literal, Self\n"
        "\n"
        "from pydantic import BaseModel\n"
        "\n"
        "from evertold.importer.plan import Disposition\n"
        "from evertold.importer.reader import key_of\n"
        "\n"
        "if TYPE_CHECKING:\n"
        + TYPE_ONLY
        + "    from evertold.importer.apply import ImportResult\n"
        "    from evertold.importer.plan import ImportPlan\n"
        "    from evertold.importer.reader import Archive\n"
    ),
}

PACKAGE_DOC = (
    '"""Request and response schemas for the JSON API, split by domain.\n'
    "\n"
    "One module per router-facing domain -- `auth`, `admin`, `entries`, `journals`,\n"
    "`prompts`, `facts`, `reactions`, `notifications`, `search`, `sync`, `imports` -- plus\n"
    "`common` for the validators more than one of them needs. Every public name is\n"
    "re-exported here, so routers and tests keep importing from `evertold.api.schemas` and\n"
    "never need to know which module a model lives in.\n"
    "\n"
    "Two absences are deliberate. `export` has no module: the archive endpoint streams a\n"
    "`FileResponse` and puts nothing on the wire as JSON. And `_`-prefixed helpers stay\n"
    "inside their own module -- except `_conflict_title`, which `tests/test_import_api.py`\n"
    "exercises directly and so is re-exported below.\n"
    '"""\n'
)

# Names that stay module-private (not re-exported from the package).
PRIVATE = {"_CONFLICT_TITLE_FIELD", "_strip_required_text", "_strip_required_name"}


def top_level_name(node: ast.stmt) -> str | None:
    if isinstance(node, ast.ClassDef | ast.FunctionDef):
        return node.name
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return node.target.id
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        target = node.targets[0]
        if isinstance(target, ast.Name):
            return target.id
    return None


def main() -> None:
    lines = SRC.read_text(encoding="utf-8").splitlines()
    tree = ast.parse("\n".join(lines))
    OUT.mkdir(parents=True, exist_ok=True)

    exported: dict[str, list[str]] = {}
    for module, runs in GROUPS.items():
        chunks = ["\n".join(lines[first - 1 : last]).rstrip("\n") for first, last in runs]
        (OUT / f"{module}.py").write_text(
            HEADERS[module] + "\n\n" + "\n\n\n".join(chunks) + "\n", encoding="utf-8"
        )
        names = []
        for node in tree.body:
            name = top_level_name(node)
            if name is None or name in PRIVATE:
                continue
            if any(first <= node.lineno <= last for first, last in runs):
                names.append(name)
        exported[module] = names

    init = [PACKAGE_DOC, "\n"]
    for module in sorted(GROUPS):
        init.append(f"from evertold.api.schemas.{module} import (\n")
        init.extend(f"    {n},\n" for n in sorted(exported[module]))
        init.append(")\n")
    init.append("\n__all__ = [\n")
    for module in sorted(GROUPS):
        init.append(f"    # {module}\n")
        init.extend(f'    "{n}",\n' for n in exported[module])
    init.append("]\n")
    (OUT / "__init__.py").write_text("".join(init), encoding="utf-8")

    print(f"wrote {len(GROUPS) + 1} files, {sum(len(v) for v in exported.values())} names")
```

Add `if __name__ == "__main__": main()` at the end.

**Expected output:** `wrote 13 files, 84 names` — 81 models plus `normalize_optional_email`,
`SyncAction` and `_conflict_title`. If the count is not 84, a line range is wrong; stop and
fix `GROUPS` before continuing.

Per-module model counts, for a quick sanity check of the staged files: admin 23, prompts 11,
auth 9, journals 8, sync 7 (+ the `SyncAction` alias), imports 6, entries 4, facts 4,
search 4, notifications 3, reactions 2, common 0 (one function).

---

### Step 2 — Swap the package in and let ruff normalize it

**Model:** sonnet — a delete plus a formatter run; needs judgment only if ruff reports something.

From the repo root:

1. `git rm backend/src/evertold/api/schemas.py`
2. Delete `backend/src/evertold/api/__pycache__/schemas.*.pyc` if present — a leftover
   `.pyc` will not shadow a package, but it makes tracebacks confusing.
3. Move the staged directory into place: `<scratchpad>/schemas_pkg/` →
   `backend/src/evertold/api/schemas/`.
4. `cd backend && uv run ruff check --fix src && uv run ruff format src`

Ruff will collapse single-name parenthesized imports (`from evertold.api.schemas.common
import (\n    normalize_optional_email,\n)` → one line) and sort the import blocks. That is
expected and desirable; the result must be `ruff format --check` clean, because
`just lint-api` runs that check.

Then read whatever ruff still reports and fix it by hand:

- **`F401` unused import** in a domain module → that name is not actually used there; delete
  it from the header. (The headers above were derived by AST scan, but a stray is possible.)
- **`F821` undefined name** in a domain module → a name is missing from that header; add it,
  matching the original import line in `git show HEAD:backend/src/evertold/api/schemas.py`.
- **`F401` in `__init__.py`** must **not** appear — the explicit `__all__` suppresses it. If
  it does, `__all__` is missing an entry.

Do not "fix" anything inside a model body. If ruff wants to change a model body, a line
range in `GROUPS` is wrong — go back to Step 1.

---

### Step 3 — Prove the move changed nothing

**Model:** sonnet — the equivalence check is the real gate on "pure mechanical move".

Write `<scratchpad>/verify_split.py` and run it with
`uv run --project backend python <scratchpad>/verify_split.py` from the repo root. It parses
the pre-split file out of git and compares each definition's AST against the new package:

```python
"""One-off: prove every schema definition survived the split unchanged."""

import ast
import pathlib
import subprocess

import evertold.api.schemas as pkg

old_src = subprocess.run(
    ["git", "show", "HEAD:backend/src/evertold/api/schemas.py"],
    capture_output=True,
    text=True,
    check=True,
).stdout
old = {
    node.name: node
    for node in ast.parse(old_src).body
    if isinstance(node, ast.ClassDef | ast.FunctionDef)
}

root = pathlib.Path("backend/src")
cache: dict[str, dict[str, ast.stmt]] = {}
problems = []
for name in pkg.__all__:
    module = getattr(getattr(pkg, name), "__module__", None)
    if module is None or name not in old:
        continue  # SyncAction is a Literal alias, not a class or function
    if module not in cache:
        path = root / (module.replace(".", "/") + ".py")
        cache[module] = {
            node.name: node
            for node in ast.parse(path.read_text(encoding="utf-8")).body
            if isinstance(node, ast.ClassDef | ast.FunctionDef)
        }
    match = cache[module].get(name)
    if match is None:
        problems.append(f"{name}: not found in {module}")
    elif ast.dump(match) != ast.dump(old[name]):
        problems.append(f"{name}: definition changed in {module}")

print("\n".join(problems) if problems else f"OK: {len(pkg.__all__)} names, all identical")
```

`ast.dump` compares docstrings and field defaults (both are `ast.Constant` nodes), so this
catches any reworded docstring or altered default. Formatting-only changes from
`ruff format` are correctly ignored. **Expected: `OK: 84 names, all identical`.**

Then confirm the working tree is clean of surprises: `git status --short` should show
`D backend/src/evertold/api/schemas.py` plus 13 new files under `api/schemas/`, and no
modification anywhere else under `backend/src/`.

Delete both scratchpad scripts once this passes — they are one-offs, not repo files.

---

### Step 4 — Add the structural regression test

**Model:** haiku — fully specified, and any mistake fails as a red test.

Create `backend/tests/test_schemas_package.py`:

```python
"""The schemas package promises one thing: every model is importable from the package root.

Routers and the frontend both address models by name only, never by module, so a model added
to a domain module but forgotten in `__init__.py` would be an import error at the first
route that used it. This catches it at test time instead.
"""

import importlib
import pathlib
import pkgutil

import evertold.api.schemas as pkg


def _domain_modules():
    return [
        importlib.import_module(f"evertold.api.schemas.{info.name}")
        for info in pkgutil.iter_modules(pkg.__path__)
    ]


def test_every_public_name_is_re_exported():
    missing = []
    for module in _domain_modules():
        for name, value in vars(module).items():
            if name.startswith("_") or getattr(value, "__module__", None) != module.__name__:
                continue
            if name not in pkg.__all__:
                missing.append(f"{module.__name__}.{name}")
    assert not missing, f"not re-exported from evertold.api.schemas: {sorted(missing)}"


def test_all_entries_resolve():
    unresolved = [name for name in pkg.__all__ if not hasattr(pkg, name)]
    assert not unresolved, f"__all__ names with nothing behind them: {unresolved}"


def test_no_duplicate_exports():
    assert len(pkg.__all__) == len(set(pkg.__all__))


def test_every_domain_module_stays_under_the_modularization_limit():
    oversized = {}
    for path in pathlib.Path(pkg.__path__[0]).glob("*.py"):
        count = len(path.read_text(encoding="utf-8").splitlines())
        if count > 1000:
            oversized[path.name] = count
    assert not oversized, f"past the ~1000-line rule this split exists to honor: {oversized}"
```

Note the `__module__` guard in the first test: it skips names a module *imported* (e.g.
`EntryOut` inside `sync.py`) and checks only what that module *defines*.

---

### Step 5 — Fix the stale `schemas.py` paths left around the tree

**Model:** haiku — 15 one-line path edits, no judgment; batches with Step 4.

`backend/src/evertold/api/schemas.py` no longer exists, so 15 doc comments now point at a
dead path. In each, replace `backend/src/evertold/api/schemas.py` with the module that
comment's model actually lives in. Comment text is otherwise unchanged — only the path
moves, and no TypeScript behavior changes.

| File | Line | Model named | New path |
|---|---|---|---|
| `frontend/src/lib/api/admin.ts` | 14 | `AdminPersonOut` | `backend/src/evertold/api/schemas/admin.py` |
| `frontend/src/lib/api/asks.ts` | 4 | `AskOut` | `backend/src/evertold/api/schemas/prompts.py` |
| `frontend/src/lib/api/auth.ts` | 3 | `AuthStatusOut` | `backend/src/evertold/api/schemas/auth.py` |
| `frontend/src/lib/api/auth.ts` | 9 | `PersonOut` | `backend/src/evertold/api/schemas/auth.py` |
| `frontend/src/lib/api/auth.ts` | 20 | `ClaimOut` | `backend/src/evertold/api/schemas/auth.py` |
| `frontend/src/lib/api/entries.ts` | 7 | `EntryOut` | `backend/src/evertold/api/schemas/entries.py` |
| `frontend/src/lib/api/facts.ts` | 7 | `LifeFactOut` | `backend/src/evertold/api/schemas/facts.py` |
| `frontend/src/lib/api/journals.ts` | 3 | `JournalOut` | `backend/src/evertold/api/schemas/journals.py` |
| `frontend/src/lib/api/notifications.ts` | 3 | `NotificationOut` | `backend/src/evertold/api/schemas/notifications.py` |
| `frontend/src/lib/api/prefs.ts` | 3 | `NotificationPrefsOut` | `backend/src/evertold/api/schemas/notifications.py` |
| `frontend/src/lib/api/prompts.ts` | 10 | `PromptOut` | `backend/src/evertold/api/schemas/prompts.py` |
| `frontend/src/lib/api/reactions.ts` | 3 | `ReactionOut` | `backend/src/evertold/api/schemas/reactions.py` |
| `frontend/src/lib/search/types.ts` | 4 | `SearchOut` | `backend/src/evertold/api/schemas/search.py` |
| `frontend/src/lib/sync/api.ts` | 11 | `SyncOpResult` | `backend/src/evertold/api/schemas/sync.py` |
| `FUTURE-IDEAS.md` | 6 | `EntryOut` | `backend/src/evertold/api/schemas/entries.py` |

---

### Step 6 — Close out the improvement-log entry

**Model:** sonnet — a retrospective paragraph has to be written in the file's established voice.

Edit `docs/ENGINEERING-IMPROVEMENTS.md`. Retitle item 3 to
``## 3. Split `api/schemas.py` into a per-domain package — DONE (2026-08-25)`` and insert a
short retrospective paragraph **between the heading and the existing `**Prompt:**` block**,
matching the format items 1 and 2 already use (see lines 21–35 and 74–81).

The paragraph should state: the 12 modules that landed and where the plan lives
(`plans/22 - schemas-package-split/`); that `export.py` was dropped because the archive
endpoint puts nothing on the wire as JSON, with `imports.py` and `common.py` added in its
place; the resulting largest module (`admin.py`) against the 1,411-line original; and that
`backend/tests/test_schemas_package.py` now fails the build if a model is added to a domain
module without being re-exported. Leave the `**Prompt:**` and `**Why:**` blocks untouched,
exactly as items 1 and 2 do.

Do not touch item 7 (`prompts/service.py`, 1,038 lines) — that is separate work.

---

### Step 7 — Run the gate

**Model:** sonnet — reads and triages whatever the suite says.

From the repo root, in this order:

1. `just lint-api` — `ruff check` **and** `ruff format --check` over `src tests alembic`, 0 findings.
2. `just test-api` — full backend suite, `-x -q -n auto`.
3. `just lint-web` — Step 5 touched 14 TypeScript files; confirm Prettier is still happy.

`just test-api` inherits `-x`, so it stops at the first failure. If a test fails, read the
`ImportError` or `AttributeError` before changing anything: the near-certain cause is a name
missing from `__init__.py`'s `__all__`, not a broken model.

## Tests

Fixtures live in `backend/tests/conftest.py`; no new fixture is needed. The existing 2,933
tests **are** the primary regression suite for this refactor — every router test exercises
the re-export path on import. The new file adds the structural guard:

| Test | Setup | Expected result |
|---|---|---|
| `test_every_public_name_is_re_exported` | Walk every module in `evertold.api.schemas` via `pkgutil.iter_modules`; collect the names each module *defines* (`__module__` matches) that do not start with `_` | Every such name appears in `pkg.__all__`; the assertion message lists any that don't |
| `test_all_entries_resolve` | Iterate `pkg.__all__` | `hasattr(pkg, name)` for all 84 — catches an `__all__` entry whose import line was dropped |
| `test_no_duplicate_exports` | `len(__all__)` vs `len(set(__all__))` | Equal — catches a model assigned to two `GROUPS` ranges |
| `test_every_domain_module_stays_under_the_modularization_limit` | Count lines of every `*.py` in the package dir | None over 1,000 — the rule this refactor exists to honor; `admin.py` is the largest at ~270 lines, so there is wide headroom |
| Existing: `backend/tests/test_import_api.py` | Imports `_conflict_title` from `evertold.api.schemas` | Still passes — this is why `_conflict_title` is the one private name in `__all__` |
| Existing: `test_sync_push_bulk.py`, `test_facts_api.py`, `test_prompt_fanout.py` | Import `SyncOpIn`, `LifeFactOut`, `FanoutComposeOut` from `evertold.api.schemas` | Still pass unchanged — the "no import site changes" promise |

## Verification

```bash
# Step 1 — extraction (expect: "wrote 13 files, 84 names")
uv run --project backend python <scratchpad>/split_schemas.py

# Step 3 — equivalence (expect: "OK: 84 names, all identical")
uv run --project backend python <scratchpad>/verify_split.py

# Step 7 — the gate
just lint-api            # ruff check + ruff format --check, 0 findings
just test-api            # cd backend && uv run pytest -x -q -n auto  (2,933 tests)
just lint-web            # ESLint + Prettier over the 14 edited .ts files
```

Targeted runs while iterating:

```bash
cd backend && uv run pytest tests/test_schemas_package.py -x -q
cd backend && uv run pytest tests/test_import_api.py tests/test_sync_push_bulk.py -x -q
cd backend && uv run ruff check src/evertold/api/schemas
```

Manual smoke test — the app must still start and produce an OpenAPI document with every
component schema present under its original name:

```bash
cd backend && uv run python -c "from evertold.main import create_app; s = create_app().openapi(); print(len(s['components']['schemas']), 'component schemas')"
```

Model **names** are unchanged by this refactor, so every `$ref` in the OpenAPI document and
every mirrored TypeScript interface in `frontend/src/lib/` stays valid. If a component name
changed, something was renamed — which this refactor must not do.
