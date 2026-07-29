## Notes for future plans (from phase 6)

- `sync/prompts.ts` gained `markAnswered(id)` (mirror-only `state='answered'`, deliberately no
  outbox op — the entry's own `create` op carries the truth). Not needed by phase 7's
  compose/reorder/retire flows, but it's there if a future screen needs to optimistically hide
  an answered question.
- **Engine boot-race, watch for it in any new write-then-read-back flow**: `engine.start()`
  fires an initial `/sync/pull` immediately on `/join`, before the claim flow's cookie is
  reliably set, drawing a transient 401 on nearly every freshly claimed session — which arms
  ~1s of exponential backoff. `engine.state()` reads `'idle'` throughout that backoff window
  (nothing distinguishes "idle, ready" from "idle, backing off"), so a single
  `await engine.syncNow()` right after `enqueue()` can be a same-tick no-op. If phase 7's
  Journaler composer (`composePrompt`/`reorderPrompt`/`retirePrompt`) ever needs to confirm a
  write reached the server before doing something else (e.g. an online re-fetch), poll with
  real delays instead of a single await — see `pushAndWait` in
  `frontend/src/lib/components/TodaysQuestion.svelte`. The underlying boot-race itself was
  deliberately left unfixed (out of scope, has its own passing tests).
- Home now renders two full-width primary-styled CTAs when a question is offered ("Answer it"
  in the question card, plus the pre-existing "Write something" below it) — a UX-PRINCIPLES §7
  ("one primary action per screen") tension flagged in phase 6 but not resolved, because fixing
  it would touch several already-passing e2e specs that depend on `home-write` always being
  present. If phase 7's Journaler "My questions" screen adds its own composer CTA, keep this in
  mind rather than compounding the pattern.
- `write/+page.svelte` normalizes its `?prompt=` query param with `|| null`, not `??`, because
  `URLSearchParams.get` returns `''` (not `null`) for a bare `?prompt=` with no value. Apply the
  same normalization to any new query-param-driven link phase 7 introduces.

# Plan: Prompt Engine — Phase 7: Pile management + full-loop e2e

## Phase Context

Phase 7 of 7. Everything upstream works: reservoir + draw + cadence (1–3), prompts sync
offline (4–5), Home surfaces and answers questions (6). This final phase adds the two
management surfaces the spec asks for — a Journaler-facing **"My questions"** (simple: what's
waiting, and who it's from) and a Steward **admin pile view** (full state, compose, reorder,
retire, and cadence settings) — and lands the end-to-end Playwright spec that proves the whole
loop. Run after `prompt-system-phase-06.md`. See `strategy-prompt-system.md` (composer split:
Journaler composes through sync; Steward composes through admin REST). Sized for one
`/implement-plan` session; re-run on interrupt.

## Context

The Journaler needs a calm list of questions waiting for them; the Steward needs the full
control panel (they curate cadence and custom questions so the elder never manages anything).
The composer lives in **both**, but by different paths: the Journaler owns their journal, so
their composer writes through the offline sync outbox; the Steward writes into someone else's
journal, which the journaler-only sync push forbids, so the Steward composer is an online admin
REST call.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Journaler route group + tab bar | `frontend/src/routes/(journaler)/+layout.svelte`, `journal/+page.svelte` (list pattern) |
| Prompt mirror reads + writes | `frontend/src/lib/sync/prompts.ts` (`listPile`, `composePrompt`, `reorderPrompt`, `retirePrompt`) |
| Admin route group + layout | `frontend/src/routes/admin/+layout.svelte`, `admin/audiences/+page.svelte` (admin list/edit pattern) |
| Admin router (Steward-gated) | `backend/src/evertold/api/admin.py` (router-level `get_current_steward`) |
| Prompt service (admin ops) | `backend/src/evertold/prompts/service.py` (`compose_custom`, `reorder_custom`, `retire_prompt`, `list_pile`) |
| Cadence set endpoint (phase 3) | `PATCH /admin/journals/{id}/cadence` |
| Central copy | `frontend/src/lib/strings.ts` |
| e2e harness | `frontend/e2e/journaler.ts`, `frontend/e2e/journaler-write.spec.ts`, `playwright.config` projects |

## Approach

The Journaler "My questions" screen is a thin mirror read (`listPile`) plus a simple composer
that calls `composePrompt` (offline-capable). The Steward admin screen is a full-state table
backed by new admin REST endpoints that wrap the phase-2 service; it shows every state
(pile/offered/answered/skipped/snoozed), and offers compose/reorder/retire + the cadence
control. Then one Playwright spec drives the whole loop end to end, plus its offline variant.

## Implementation Steps

### Step 1 — Admin prompt endpoints (Steward)
**Model:** sonnet — guarded REST wrapping existing service fns, modelled on admin audiences.
Add to `backend/src/evertold/api/admin.py`:
- `GET /admin/journals/{journal_id}/prompts` → `list[PromptOut]` — full pile incl. offered/
  answered/skipped/snoozed (a Steward-only `service.list_all_prompts(journal_id)` that returns
  every non-deleted prompt ordered custom-first then by state/position; add it in phase-2
  service style).
- `POST /admin/journals/{journal_id}/prompts` `{text}` → `PromptOut` — `compose_custom(...,
  author_person_id=current.person.id)`. (Steward writes into the journal via admin path, not
  sync.)
- `PATCH /admin/prompts/{prompt_id}` `{position?}` → reorder; `POST /admin/prompts/{id}/retire`
  → retire. Each resolves the prompt's journal, then calls the service.
- Schemas: `PromptComposeIn {text: str = Field(min_length=1, max_length=280)}`,
  `PromptReorderIn {position: int = Field(ge=0)}` in `api/schemas.py`.

### Step 2 — Admin prompts REST client
**Model:** haiku — mechanical fetch wrappers mirroring `api/entries.ts`.
Create `frontend/src/lib/api/adminPrompts.ts`: `listJournalPrompts(journalId)`,
`composeJournalPrompt(journalId, text)`, `reorderPrompt(id, position)`, `retirePrompt(id)`,
plus `setCadence(journalId, {cadence, cadence_n, timezone})` → `PATCH .../cadence`.

### Step 3 — PromptComposer component
**Model:** sonnet — one small reusable input, two callers.
Create `frontend/src/lib/components/PromptComposer.svelte`: a labelled textarea + "Add
question" button (≥48px), prop `onsubmit(text)`. Used by both the Journaler screen (wired to
`sync/prompts.ts composePrompt`) and the Steward screen (wired to
`api/adminPrompts.ts composeJournalPrompt`). Clears on submit; trims empty.

### Step 4 — Journaler "My questions" screen
**Model:** sonnet — mirror-read list + composer + tab entry, elder-first.
- Create `frontend/src/routes/(journaler)/questions/+page.svelte`: read `listPile(journalId)`
  from the mirror; render each waiting question with its source label ("from the questions
  library" / "from {author}" when `author_person_id` resolves — for now custom-vs-reservoir
  copy; viewer attribution is phase 8). Include `<PromptComposer onsubmit={composePrompt}>`.
  Mirror-only, offline-safe.
- Add a **"Questions"** tab to `frontend/src/routes/(journaler)/+layout.svelte` nav (4th item;
  keep ≥48px targets and the bottom-bar rule). Add `strings.journaler.tabQuestions` +
  `strings.prompts.*` for this screen.

### Step 5 — Steward admin pile screen
**Model:** sonnet — admin table with reorder/retire/compose/cadence, modelled on audiences page.
Create `frontend/src/routes/admin/journals/[id]/prompts/+page.svelte`:
- Load `listJournalPrompts(id)`; group by state; show reservoir vs custom.
- Custom pile rows: up/down reorder (calls `reorderPrompt`) and Retire (calls `retirePrompt`,
  confirm — soft-delete, recoverable). Composer at top via `composeJournalPrompt`.
- A cadence control (off / daily / every N days / weekly + timezone) calling `setCadence`.
- Link to it from the admin people/journal view (add a "Questions & cadence" link on the
  journal's admin surface).

### Step 6 — Full-loop Playwright spec
**Model:** opus — the acceptance test that proves the whole feature; timing/offline care.
Create `frontend/e2e/prompt-loop.spec.ts` (both desktop + iPhone projects via config):
- Seed (through the API/dev fixture) a journal with daily cadence and a reservoir; ensure one
  question is offered (call the tick or the draw endpoint).
- **Online loop:** open Home → a question shows → "Answer it" → editor pre-linked → type a
  memory → autosave → navigate to My Journal → the entry is present and linked
  (`answered_prompt_id` set; prompt context shown) → return to Home → "A different question" →
  the shown question differs.
- **Offline variant:** go offline (`context.setOffline(true)`), answer the offered question,
  confirm the entry is saved locally and Home advances; go online, confirm the entry + the
  prompt's `answered` state both reach the server (poll `/sync/pull` or assert the chip flips
  to "Shared").

### Step 7 — Docs + seed-lint gate in CI copy
**Model:** haiku — doc/config edits, no logic.
- Update `docs/ARCHITECTURE.md` §Prompts pipeline only if a decision changed (it did not — the
  design matches; add a one-line note that reservoir drawing is server-only and prompts sync to
  the Journaler). Update `README.md` feature list + `.env.example` with
  `EVERTOLD_CADENCE_ENABLED` / `EVERTOLD_CADENCE_TICK_MINUTES` (comment on the line **above**
  the key, per the .env rule). Note the new `plans/complete/` archive step is handled by
  `/implement-queue`.

## Tests

Backend: extend `backend/tests/test_admin_api.py` (or new `test_admin_prompts.py`). Frontend:
component/unit for the composer + `prompt-loop.spec.ts`.

| Test | Setup | Expected result |
|---|---|---|
| `admin_list_prompts_steward_only` | journaler GET admin prompts | 403; Steward 200 with full states |
| `admin_compose_custom` | Steward POST `{text}` | new custom pile prompt authored by the Steward |
| `admin_reorder_and_retire` | two custom prompts | reorder changes `position`; retire soft-deletes (still queryable) |
| `admin_compose_rejects_blank` | POST `{text:"  "}` | 422 |
| `my_questions_lists_pile` (unit) | mirror with custom+reservoir pile | screen lists them, custom first |
| `journaler_composer_offline` (unit) | offline `composePrompt` | mirror + outbox get the op; no throw |
| `prompt_loop_online` (e2e) | seeded offered question | full loop passes; next question differs |
| `prompt_loop_offline` (e2e) | answer offline then reconnect | entry + prompt-answered both sync |

## Verification

```
cd backend && uv run pytest tests/test_admin_prompts.py -x -q && cd backend && uv run pytest -x -q
cd backend && uv run ruff check src tests && uv run ruff format --check src tests
cd frontend && npm run test:unit -- --run && npm run lint && npm run check
just test-e2e
```
Then the full pre-commit gate: `just check` (lint-api, test-api, lint-web, test-web, test-e2e)
must pass before requesting a commit. Hand verification to the qa-boundary-tester agent per the
user-global workflow before committing.
