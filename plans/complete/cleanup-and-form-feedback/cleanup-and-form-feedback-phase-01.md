# Plan: Split the sync service into pull and push modules

## Phase Context
Phase 1 of 5. Independent of the other phases. This phase splits
`backend/src/evertold/sync/service.py` (1,013 lines) into `sync/pull.py` and `sync/push.py` and
deletes `service.py`. Strategy: `plans/cleanup-and-form-feedback/strategy-cleanup-and-form-feedback.md`.
Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it
resumes from its checkpoint.

## Context
Every sync change loads one 1,013-line file whose two halves share almost nothing. An agent editing
push reads the 370-line pull query for no reason, and the reverse. This is a pure move: no
behaviour change. The existing sync tests are the backstop.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Source being split | `backend/src/evertold/sync/service.py` |
| Only production importer | `backend/src/evertold/api/sync.py:27` (`from evertold.sync import service as sync_service`; uses `sync_service.pull` at :55 and `sync_service.push` at :88) |
| Test importers | `backend/tests/test_large_journal_perf.py:42` (`pull`), `backend/tests/test_sync_push_bulk.py:21` (`OpOutcome, push`) |
| Shared reach helpers (unchanged) | `evertold.sync.reach`: `reachable_journal_ids`, `reachable_journals_select`, `resync_rev_of` |

## Approach
Cut at the existing seam. Lines 1–410 (module docstring, `_reachable_journal_ids`,
`_prompt_visible_to`, `Tombstone`, `PullPage`, `pull`) become `pull.py`. Lines 412–1013 (from the
`# Payload keys create accepts` comment through `push`) become `push.py`. Verified during
planning: the push half calls none of the pull half's private helpers (`_prompt_visible_to` and
`_reachable_journal_ids` are only used inside `pull`), and `logger` is only used by push. So
nothing needs to move to `reach.py`, despite the original suggestion. A re-export shim in
`service.py` was rejected: it would leave two import paths and keep 22 comment references pointing
at a file with no code. Each importer switches to the new module.

## Implementation Steps
**Model profile:** 0 opus · 3 sonnet · 0 haiku

### Step 1 — Create `sync/pull.py` and `sync/push.py`, delete `service.py`
**Model:** sonnet — mechanical move, but import partitioning needs care; ruff F401/F821 catches mistakes.
- `backend/src/evertold/sync/pull.py`: move lines 45–410 verbatim. New module docstring:
  `"""The sync protocol's pull half: one cursor-paged sweep over entries, prompts, facts and
  reactions. Reads compose `visible_entry_filter`, exactly as list/get/export do; push lives in
  `sync/push.py`."""` Imports: only what the moved code uses, from the current block
  (`sqlalchemy as sa`, `Session`, `dataclass`/`field`, `Sequence` if used,
  `journals_written_by`, `visible_entry_filter`, the model names it uses, and
  `reachable_journal_ids`, `reachable_journals_select`, `resync_rev_of` from `evertold.sync.reach`).
  No `logging`/`logger`.
- `backend/src/evertold/sync/push.py`: move lines 412–1013 verbatim, plus
  `logger = logging.getLogger(__name__)`. New module docstring: keep the existing paragraph
  "Every write goes through `evertold.journals.service` or `evertold.prompts.service`, never the ORM
  directly, so the push path inherits the journaler-only rule, the trash guard, and share
  validation rather than restating them." and add one line naming `sync/pull.py` as the other half.
  Imports: what the moved code uses (`logging`, `date`, `datetime`, `StrEnum` if used, `Any`,
  `dataclass`, `sa`, `Session`, `facts_service`, `service` (journals), `prompts_service`,
  `reactions_service`, `OpEnvelope`, models).
- Inside the moved code, intra-file comment references stay valid. Replace a comment that says
  "`pull`" meaning the other file with `sync/pull.py::pull` (e.g. the `_visible_prompt_or_none`
  docstring "what `pull` means by it").
- `git rm backend/src/evertold/sync/service.py`.
- Run `uv run ruff check --fix src/evertold/sync` then `uv run ruff check src/evertold/sync` (0
  warnings), from `backend/`.

### Step 2 — Repoint importers
**Model:** sonnet — three small edits.
- `backend/src/evertold/api/sync.py`: replace `from evertold.sync import service as sync_service`
  with `from evertold.sync.pull import pull` and `from evertold.sync.push import push` (plus any
  other names the module referenced through `sync_service.`: grep `sync_service\.` first and import
  each). Replace `sync_service.pull(` → `pull(` and `sync_service.push(` → `push(`. If a local
  name collides, use `from evertold.sync import pull as sync_pull, push as sync_push` and call
  `sync_pull.pull(...)`.
- `backend/tests/test_large_journal_perf.py:42` → `from evertold.sync.pull import pull`.
- `backend/tests/test_sync_push_bulk.py:21` → `from evertold.sync.push import OpOutcome, push`.

### Step 3 — Update comment and doc references to the old path
**Model:** sonnet — about 22 one-line edits across ~17 files; needs per-site judgment (pull or push).
`grep -rn "sync/service.py" backend/src backend/tests docs/ARCHITECTURE.md docs/plan-notes.md frontend/src`
and rewrite each reference to the new home:
- `::pull`, `_prompt_visible_to`, `_reachable_journal_ids`, `Tombstone`, "the pull sweep" → `sync/pull.py`.
- `::push`, `_apply_one`, `_REJECTABLE`, `_coerce`, `_coerce_fact`, `_ENTRY_ACTIONS`, "the dispatcher" → `sync/push.py`.
- A bare `sync/service.py` meaning both halves (e.g. `prompts/service.py:33`,
  `test_prompts_facade.py:6`, `attachments/service.py:4`, `sync/ops.py:4`) → `sync/pull.py` /
  `sync/push.py` or "the sync modules", whichever reads correctly.
Do not touch `plans/complete/**` (history) or the gitignored private docs.

## Tests
No new behaviour, so no new tests. The existing suites are the backstop:

| Test | Setup | Expected |
|---|---|---|
| `backend/tests/test_sync_*.py` (all) | existing fixtures in `backend/tests/conftest.py` | all pass unchanged |
| `backend/tests/test_sync_push_bulk.py` | imports `OpOutcome, push` from `evertold.sync.push` | passes |
| `backend/tests/test_large_journal_perf.py` | imports `pull` from `evertold.sync.pull` | passes (or stays deselected per its marker) |
| Import guard (inline check, not a test file) | `uv run python -c "import evertold.sync.service"` from `backend/` | `ModuleNotFoundError`, confirming no stale importer survives |

QA mode: review (mechanical move; the QA agent checks no symbol was dropped or duplicated and that
`grep -rn "sync.service\|sync import service" backend` returns nothing).

## Verification
- `just check-fast`
- `grep -rn "sync/service.py\|sync\.service\|sync import service" backend/src backend/tests docs/ARCHITECTURE.md frontend/src`
  returns nothing.
- `wc -l backend/src/evertold/sync/pull.py backend/src/evertold/sync/push.py`: both under 1,000.
