# Strategy: Prompt Engine (MVP phase 6)

## Overview

The prompt engine is the product's heart: a seeded **Reservoir** of curated questions, a
per-journal **Pile** where custom prompts float above reservoir draws, a **cadence** that
surfaces "Today's question" in the journal's timezone, and the **prompt→entry link** that
turns a question into a memory. This build is phased because it spans eight layers — model +
migration, a data fixture, a pure domain service, a new scheduler process, a *generalization
of the entry-only sync stack to carry prompts*, new REST endpoints, the client mirror, and
three screens — and because that sync generalization is a load-bearing change that every
later phase rides on. Each phase below is sized to finish in a single `/implement-plan`
session (≈ ≤8 steps, ≤400 new production lines) so a token/time-limit kill loses at most one
phase; `/implement-plan` checkpoints per step and resumes cleanly at a phase boundary. This
mirrors the phased build already used for `plans/complete/05 - offline-pwa-sync/`.

Personalization variables + fan-out (phase 7), viewer-authored prompts (phase 8), and email
nudges (phase 11) are **out of scope**; `template_text`/`rendered_text` are designed now so
phase 7 slots in without a reshape.

## Product decisions locked with the owner

- **Shuffle ("a different question, please") returns the current question to the pile** — the
  replaced prompt drops to `state=pile` (offered_at cleared) and can resurface on a later
  draw, rather than being skipped away. The replacing draw excludes the just-returned id so
  "different" is honoured that turn.
- **A cadence tick keeps an existing unanswered question** — if a current `offered` prompt is
  still unanswered, the tick does nothing (never stacks unanswered questions on an elder).

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Scheduler | **APScheduler 3.x `BackgroundScheduler`** (`apscheduler>=3.10,<4`) | The app is entirely **sync** SQLAlchemy sessions; a thread-based `BackgroundScheduler` opens its own `db.session_scope()` per tick and starts/stops in the FastAPI lifespan. APScheduler 4.x is async-first with a data-store layer we don't need and is still beta — deliberately not adopted. |
| Timezone data | add **`tzdata`** dependency | `zoneinfo.ZoneInfo("America/New_York")` has no system tz database on Windows/slim containers; `tzdata` guarantees cadence math works everywhere. |
| No-repeat tracking | new column **`prompt.reservoir_prompt_id`** (real FK) | Lets the draw exclude reservoir prompts already used in a journal without fragile text matching; also feeds phase-7 era math. `reservoir_prompt` closes no reference cycle, so a real FK is legal (unlike `answered_prompt_id`). |
| Drawing a new question | **server-only REST**, result syncs down | `reservoir_prompt` is deliberately *not* mirrored to clients (see `models/prompt.py`), so a draw must run server-side; the created `offered` prompt then reaches the device through the normal pull. |
| Answer / skip / snooze / compose / reorder | **through the phase-5 sync outbox** | These act on prompts already in the mirror, so they queue offline exactly like entry edits. |
| Prompt sync audience (v1) | **Journaler only** | Viewers get prompts in phase 8; for now `pull` mirrors prompts only to the journal's own Journaler. |
| Personalization now | `rendered_text = template_text` verbatim; **draw skips variable-bearing prompts** | Phase 7 owns the template engine. Reservoir prompts whose text contains an unresolved `{…}` token or a non-empty `requires_facts` are excluded from the draw until then; the seed is authored so the large majority are self-contained and usable immediately. |

## Architecture Overview

```
backend/src/evertold/
  models/prompt.py              (+ reservoir_prompt_id column)
  prompts/                      NEW package — the prompt domain
    __init__.py
    categories.py               canonical category slugs (single source of truth)
    reservoir_seed.json         ~200 authored reservoir prompts (product content)
    reservoir.py                idempotent seed loader (runs on boot)
    service.py                  pile ordering, offer_next, draw, state transitions
    cadence.py                  pure due-date math (timezone/DST correct)
  jobs/cadence.py               run_cadence_tick(session, now) — iterates journals
  api/prompts.py                journaler REST: today / draw (give-me + different)
  api/schemas.py                (+ PromptOut, DrawOut, CadenceUpdate, prompt sync shapes)
  api/admin.py                  (+ compose custom prompt, set cadence, manage pile)
  sync/service.py               pull sweeps entry+prompt by rev; push dispatches on entity
  journals/service.py           create_entry gains answered_prompt_id + marks prompt answered
  main.py                       lifespan: seed reservoir + start/stop BackgroundScheduler
  config.py                     (+ cadence_enabled, cadence_tick_minutes)
backend/alembic/versions/*      NEW migration: add prompt.reservoir_prompt_id

frontend/src/lib/
  api/prompts.ts                Prompt type + REST client (today, draw)
  sync/db.ts                    Dexie version(2): prompts store + MirrorPrompt
  sync/mirror.ts                applyPull handles prompts + prompt tombstones; putPrompt
  sync/outbox.ts                enqueue/claim parametrized by entity (entry|prompt)
  sync/prompts.ts               NEW — mirror-only reads + optimistic prompt writes
  sync/api.ts                   PullResponse gains prompts; OpResult gains prompt
  components/
    TodaysQuestion.svelte       NEW — the Home hero card
    PromptComposer.svelte       NEW — simple "add a question" box
  strings.ts                    (+ strings.prompts.*)
frontend/src/routes/
  (journaler)/home/+page.svelte           fill the reserved question-slot
  (journaler)/write/+page.svelte          accept ?prompt=<id> to pre-link
  (journaler)/questions/+page.svelte      NEW — "My questions" (what's waiting)
  admin/journals/[id]/prompts/+page.svelte NEW — Steward pile management
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `models/base.py` | `SyncMixin` (rev/created/updated/deleted), `enum_type`, `new_id`, `utcnow`, `UTCDateTime` |
| `sync/revision.py` | `soft_delete` / `restore` (retire a prompt = soft delete); the `before_flush` rev stamper stamps prompt writes automatically |
| `journals/service.py` | `_require_journaler` guard pattern; `create_conflict_copy` shows the "add a row, never overwrite" discipline |
| `sync/service.py` | `pull` cursor-honesty pattern (one rev-ordered query), `push` per-op transaction + `sync_op` ledger, `_REJECTABLE` handling |
| `sync/outbox.ts`, `sync/mirror.ts`, `sync/engine.ts` | the whole offline outbox/mirror machinery — extend, don't fork |
| `components/EntryEditor.svelte` | lazy-create-on-first-change (`ensureEntryId`); pre-linking threads `answered_prompt_id` through this |
| `components/ConflictNotice.svelte` | model for a Home card that reads the mirror and renders a dismissible/actionable notice |
| `api/admin.py` | router-level `Depends(get_current_steward)`; partial-apply ordering discipline |
| `tests/factories.py` | add `make_prompt` / `make_reservoir_prompt` beside `make_entry`; `login_as`, `steward_client` |
| `db.session_scope()` | already used in `main.py` lifespan — the scheduler tick reuses it |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | prompt-system-phase-01.md | Reservoir content, loader, schema, lint | ~200 authored prompts as a linted fixture; idempotent boot loader; `reservoir_prompt_id` migration | — |
| 2 | prompt-system-phase-02.md | Prompt service (pile, draw, transitions) | Pure domain: pile ordering, `offer_next`, reservoir draw with no-repeat + category rotation, skip/snooze/answer/compose/reorder/retire | 1 |
| 3 | prompt-system-phase-03.md | Cadence math + scheduler + REST | DST-correct due math, `BackgroundScheduler` tick, journaler `today`/`draw` endpoints, Steward cadence-set endpoint | 2 |
| 4 | prompt-system-phase-04.md | Backend multi-entity sync | `pull` sweeps entry+prompt by rev; `push` dispatches on entity; entry `create` marks prompt answered atomically | 2 |
| 5 | prompt-system-phase-05.md | Frontend prompt mirror + sync module | Dexie version(2) prompts store; `applyPull`/outbox generalized; `sync/prompts.ts` optimistic writes | 4 |
| 6 | prompt-system-phase-06.md | Home "Today's question" + answer flow | Home hero card; Answer opens the editor pre-linked; skip / save-for-later / a-different-question | 3, 5 |
| 7 | prompt-system-phase-07.md | Pile management + full-loop e2e | Journaler "My questions"; Steward admin pile (compose/reorder/retire/cadence); Playwright full loop | 6 |

Each phase is sized to finish in one `/implement-plan` session; phase 4 is the heaviest
(sync invariants) and phase 1 is content-heavy but low-risk (lint-guarded). None exceeds the
≈8-step / ≤400-line budget.

## Deferred / Out of Scope for v1

- **Personalization variables + `age_in()` era rendering + fan-out** — phase 7. Designed for:
  `template_text` vs `rendered_text` split exists; `reservoir_prompt_id` + `era_min_age`/
  `era_max_age` carried through the draw.
- **Viewer-authored prompts + follow-ups UI** — phase 8. `prompt.source=followup`,
  `author_person_id`, `about_entry_id`, `parent_prompt_id` already modelled; not surfaced now.
- **Email nudges / digests** — phase 11. Cadence surfaces **in-app only**; no `email_job`
  rows are written here.
- **Notifying the asker when their question is answered** — depends on viewer prompts (phase
  8); the `notification` write is deferred with it.

## End-to-End Verification

After all phases:

1. `cd backend && uv run alembic upgrade head` — clean migrate; `uv run pytest -x -q` green.
2. `cd backend && uv run ruff check src tests && uv run ruff format --check src tests` — 0 issues.
3. `cd frontend && npm run test:unit -- --run && npm run lint && npm run check` — green, 0 type errors.
4. `just test-e2e` — the full-loop Playwright spec passes on desktop **and** iPhone projects:
   cadence offers a question → Journaler answers → an entry lands linked (`answered_prompt_id`
   set, prompt heading shown) → the next question differs; plus the offline variant (answer
   offline, reconnect, entry + prompt-answered both sync).
5. Manual smoke (`just serve-prod`, `EVERTOLD_DEV_SEED=1`): set a journal to daily cadence,
   confirm "Today's question" appears, answer it, confirm My Journal shows the linked entry
   and Home rotates to a different question; toggle "a different question" and confirm the old
   one can reappear later.
