# Strategy: Life facts & deterministic prompt personalization

## Overview

Phase 6 shipped the prompt pipeline but deliberately left every variable-bearing reservoir
prompt out of the draw (`prompts/service.py::_is_variable_bearing`), and `compose_custom`
copies `template_text` into `rendered_text` verbatim. This phase builds the missing half: a
pure, deterministic template engine (no LLM, ever), the life-fact data it reads, and the
composer/reservoir wiring that turns "What was 1972 like?" into "What was 1972 like? You were
30 that year, living in Dayton." and expands "a memory of each sibling" into one queued
question per sibling.

It is phased because the engine, the fact domain, the sync surface, the pipeline rewiring and
the UI are five genuinely independent slices with a strict dependency order, and because the
schema work lands in three separate reversible migrations. Each phase is sized to finish in a
single `/implement-plan` session (≈ ≤8 steps, ≤400 new production lines) so a token/time-limit
kill loses at most one phase — the same rhythm as the seven-phase `plans/complete/06 -
prompt-system/` build.

The engine ships **twice on purpose** — once in Python, once in TypeScript — because the
Journaler's composer must preview offline. A single checked-in golden fixture
(`shared/template-cases.json`) is executed by both pytest and Vitest, so the two
implementations cannot drift without a named test failing.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Journaler's own facts + singleton places | New nullable `life_fact.role` column (`self` \| `hometown`) | Additive nullable migration is reversible with no SQLite CHECK-constraint table rebuild (which extending `Relation` would force). Explicit and indexable, unlike a `details` JSON key that a typo silently breaks. Doubles as the guided form's slot key. `relation` keeps its existing job: collections. |
| Live preview / fan-out count offline | Port the engine to TypeScript, pin both to `shared/template-cases.json` | The Journaler's composer is offline-capable today (`sync/prompts.ts::composePrompt`); a server preview endpoint would break that. Cross-language duplication is unavoidable, so it is made *safe* rather than avoided: one fixture, two runners, drift = red test. |
| Fan-out parent | New `PromptState.template` row | ARCHITECTURE's `parent_prompt_id? (fan-out)` column exists for exactly this. A real parent row is what lets a later re-fan-out pick up siblings added since, and keeps children's provenance a real FK rather than a loose group id. Costs one CHECK rebuild via `batch_alter_table`. |
| Era clause delivery | `{era}` token + `[[…]]` optional-clause syntax in seed text | Injecting "— around 1956–1962 —" positionally into 56 hand-written sentences is fragile. Making it an opt-in token lets the copy stay authored, and untouched seed rows keep their exact current behaviour. |
| Graceful degradation | `[[ optional clause ]]` delimiters | "Renders without the enrichment clause, never with a blank" needs a unit of text to drop. A bare unresolved `{token}` outside a clause instead marks the whole render unresolvable, which is what excludes that prompt from the journal's draw. |
| Fan-out queueing | Online-only REST (both Journaler and Steward) | The offline invariant protects an *elder's words*; `PromptComposer` already never clears the textarea on failure, so nothing is lost. One sync op cannot mint N rows, and widening the `prompt.create` verb to carry pre-rendered fan-out children is a large, risky change for a deliberate, considered act. Recorded in `docs/FUTURE-IDEAS.md`. |
| Property tests | `hypothesis` (new dev dependency) | The age math is the one piece of pure arithmetic in the codebase where round-trip and monotonicity laws are cheaper and stronger than examples. |

## Architecture Overview

```
backend/src/evertold/
  prompts/
    agemath.py            NEW  age_in / year_when_age / era_range — no I/O, no clock
    facts.py              NEW  FactContext + build_context(list[LifeFact])
    template.py           NEW  tokenizer, render(), expand() fan-out, RenderResult/FanoutPlan
    service.py            MOD  personalized draw, era eligibility, compose_fanout/preview
    reservoir_seed.json   MOD  ~12 era-tagged rows opt into `[[ — around {era} — ]]`
  facts/
    __init__.py           NEW
    service.py            NEW  life-fact CRUD, suggest/confirm, journaler+steward guards
  models/
    misc.py               MOD  LifeFact.role / status / suggested_by_person_id
    prompt.py             MOD  Prompt.source_fact_id / render_context, PromptState.template
  api/
    facts.py              NEW  Journaler fact routes + Viewer suggest
    admin.py              MOD  Steward fact routes, fan-out preview/queue
    prompts.py            MOD  Journaler fan-out preview/queue
    schemas.py            MOD  LifeFactOut/Create/Patch/Suggest, PreviewIn/Out, FanoutOut
    sync.py               MOD  facts in pull/push envelopes
  sync/service.py         MOD  `fact` entity: pull page, tombstones, _apply_fact_op
backend/alembic/versions/
  *_add_life_fact_role_status.py      NEW  (phase 3)
  *_add_prompt_fanout_provenance.py   NEW  (phase 5)

shared/
  template-cases.json     NEW  golden conformance fixture — pytest AND vitest both run it

frontend/src/lib/
  prompts/
    agemath.ts            NEW  TS twin of agemath.py
    facts.ts              NEW  TS twin of facts.py (buildContext)
    template.ts           NEW  TS twin of template.py (render/expand)
    template.conformance.test.ts  NEW  runs shared/template-cases.json
  sync/
    db.ts                 MOD  Dexie v3: `facts` store, MirrorFact, `template` state
    mirror.ts             MOD  facts in applyPull/wipeMirror, listMirrorFacts
    facts.ts              NEW  offline fact facade (mirror + outbox)
    engine.ts             MOD  ack `result.fact`
  api/
    facts.ts              NEW  Steward/online fact REST
    adminPrompts.ts       MOD  preview + fan-out endpoints
  components/
    PromptComposer.svelte MOD  insert-variable helper + live preview + fan-out count
    VariableHelper.svelte NEW  friendly "their age in a year…" chooser
    FactForm.svelte       NEW  one gentle question per card
  strings.ts              MOD  all new copy
frontend/src/routes/
  (journaler)/about/+page.svelte        NEW  guided facts form
  admin/journals/[id]/facts/+page.svelte NEW  Steward fact panel + suggestion inbox
frontend/e2e/
  fanout.spec.ts          NEW  facts → fan-out preview → pile → answer one
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/models/misc.py` | `LifeFact`, `LifeFactKind`, `Relation` already exist and already ship in the v1 schema migration — only three columns are added |
| `backend/src/evertold/models/base.py` | `SyncMixin` (rev/created_at/updated_at/deleted_at), `enum_type()`, `new_id()`, `utcnow()` |
| `backend/src/evertold/sync/revision.py` | `soft_delete` / `restore` — the only legal delete path |
| `backend/src/evertold/journals/service.py` | `_require_journaler`, `NotFoundError`, `ForbiddenError`, `ConflictStateError` — the 404-vs-403 oracle guard every write already uses |
| `backend/src/evertold/prompts/service.py` | `_require_prompt`, `_journal_offer_lock`, `journal_for_prompt`, `compose_custom`'s `prompt_id` passthrough pattern |
| `backend/src/evertold/api/admin.py` | The "Steward writes as the journal's `journaler_person_id`, records `author_person_id`" pattern (lines 303–366) — fact and fan-out admin routes copy it verbatim |
| `backend/src/evertold/sync/service.py` | `_coerce`, `OpPayloadError`, `OpOutcome`, the per-op ledger loop in `push` — facts slot in as a third entity, not a new mechanism |
| `frontend/src/lib/sync/outbox.ts` | `enqueue`/`claim`/`ack`/`recordFailure` — `EnqueueInput.entity` widens to `'fact'`, nothing else changes |
| `frontend/src/lib/sync/prompts.ts` | The mirror-write-then-enqueue facade shape that `sync/facts.ts` copies |
| `frontend/src/lib/components/PromptComposer.svelte` | Already caller-agnostic (`onsubmit` prop) and already never clears text on failure |
| `frontend/e2e/journaler.ts`, `frontend/e2e/steward.ts` | Existing Playwright login/setup helpers |
| `backend/tests/factories.py`, `conftest.py` | `db_session`, `client`, `app_db` fixtures; migration-based schema build |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | life-facts-personalization-phase-01.md | Template engine core | `agemath.py`, `facts.py`, `template.py` scalar rendering + `[[…]]` degradation + hypothesis property tests | — |
| 2 | life-facts-personalization-phase-02.md | Fan-out & conformance fixture | `expand()` over relation collections, `shared/template-cases.json`, 0/1/4/12-member + idempotency tests | Phase 1 |
| 3 | life-facts-personalization-phase-03.md | Life-fact schema, service & REST | `role`/`status`/`suggested_by_person_id` + migration, `facts/service.py`, journaler+steward+suggest endpoints | Phase 1 |
| 4 | life-facts-personalization-phase-04.md | Life-fact offline sync | `fact` entity in pull/push, Dexie v3 `facts` store, `sync/facts.ts` facade | Phase 3 |
| 5 | life-facts-personalization-phase-05.md | Personalized, era-aware draws | `prompt.source_fact_id`/`render_context` + `PromptState.template` migration, real draw eligibility, frozen `rendered_text`, `{era}` seed rows | Phases 2, 3 |
| 6 | life-facts-personalization-phase-06.md | Fan-out composition & preview API | `preview_fanout`/`compose_fanout` services + Journaler and Steward endpoints | Phase 5 |
| 7 | life-facts-personalization-phase-07.md | TypeScript engine & composer upgrades | `lib/prompts/*.ts` port, conformance test, `VariableHelper.svelte`, live preview in `PromptComposer` | Phases 2, 4, 6 |
| 8 | life-facts-personalization-phase-08.md | Facts UI, e2e & docs | Guided `/about` form, Steward facts panel + suggestion inbox, `fanout.spec.ts`, doc updates | Phase 7 |

Each phase is sized to finish in one `/implement-plan` session (≈ ≤8 steps, ≤400 new lines).

## Template grammar (frozen here; every phase references it)

```
{name}              the Journaler's own name            role='self'.name
{birth_year}        their birth year                    role='self'.birth_year
{hometown}          where they grew up                  role='hometown'.name
{spouse}            their spouse's name                 relation='spouse' (first)
{age_in(1972)}      age reached during 1972             needs birth_year
{year_when_age(30)} the year they turned 30             needs birth_year
{era}               "1956–1962" (en dash)               needs birth_year + era bounds
{each sibling}      fan-out marker over relation        one queued prompt per fact
{each child} {each parent} {each friend} {each pet}     same, other relations
[[ … ]]             optional clause: emitted only if every token inside resolves
```

Rules that hold in **both** implementations:

1. A `[[…]]` clause with any unresolved token is dropped whole, together with the whitespace
   it leaves behind. It never renders as a blank, a placeholder, or a dangling comma.
2. An unresolved token *outside* a clause sets `resolved = false` and names itself in
   `missing`. Callers must not queue an unresolved render.
3. `render()` output contains no `{`, `}`, `[[`, or `]]`. Re-rendering it is a no-op
   (idempotence, tested).
4. Whitespace is normalised last: runs of spaces collapse, and ` ,` ` .` ` ?` ` !` ` ;`
   artifacts left by a dropped clause are repaired.
5. Two *different* `{each …}` relations in one template is an error, not a cross-product.
6. Only `status='confirmed'`, `deleted_at IS NULL` facts enter a `FactContext`.

## Deferred / Out of Scope for v1

- **Family-tree visualization** — named out of scope by the phase-7 brief; belongs in
  `docs/FUTURE-IDEAS.md`.
- **AI-anything.** The engine is pure template substitution. No LLM is imported, called, or
  configured anywhere in this feature.
- **Viewer-facing suggest UI.** The backend endpoint and the Steward's confirm inbox ship
  here; Viewers have no UI at all until phase 8 of the MVP plan (`plans/mvp/
  phase-08-viewer-experience.md`), which is where the suggest screen belongs. The
  `PromptComposer` upgrades are built caller-agnostic so that phase reuses them unchanged.
- **Offline fan-out queueing** — online-only by decision (see Stack Decisions).
- **Per-instance sub-variables** (`{each sibling}`'s own `{their_age_in(1972)}`). v1 replaces
  the `{each X}` token with that fact's *name*; journal-level variables still resolve inside
  each instance. Recorded in FUTURE-IDEAS.
- **Automatic re-fan-out on collection change.** "Collections update later fan-outs, not
  already-queued ones" is honoured by never rewriting a queued prompt; re-running a fan-out is
  an explicit Steward action.
- **Month/day precision.** Life facts store years only (per the ARCHITECTURE schema), so
  `age_in` means "the age reached during that year". Documented in the engine and asserted in
  tests rather than silently approximated.

## End-to-End Verification

After all eight phases:

```powershell
# Backend: full suite + lint
cd backend; uv run pytest -n auto; uv run ruff check src tests; uv run ruff format --check src tests

# Frontend: units (both projects) + types + lint
cd frontend; npm run test:unit -- --run; npm run check; npm run lint

# Cross-language conformance (must both pass against the same fixture)
cd backend; uv run pytest tests/test_template_conformance.py -q
cd frontend; npm run test:unit -- --run src/lib/prompts/template.conformance.test.ts

# Migrations are reversible
cd backend; uv run alembic upgrade head; uv run alembic downgrade -3; uv run alembic upgrade head

# E2E
cd frontend; npx playwright test e2e/fanout.spec.ts e2e/journaler-prompts.spec.ts
```

Manual smoke, in one pass:

1. Steward → a journal's **Facts** panel → fill "When were you born?" (1942), hometown
   (Dayton), and four siblings.
2. Steward → **Questions** → type `Tell me about {each sibling} — what were they like?` →
   preview reads **"This will become 4 questions"** and lists all four by name.
3. Queue them → all four appear in the pile with the parent hidden.
4. Journaler → **Home** → "Give me a question" repeatedly → an era-tagged reservoir prompt
   surfaces reading "— around 1956–1962 —", and no prompt ever shows a raw `{token}`.
5. Answer one sibling question → the other three stay `pile`.
6. Steward → edit the hometown to "Springfield" → the already-answered prompt's text is
   **unchanged**; the next drawn prompt uses Springfield.
7. Journaler goes offline → `/about` still lists their facts and edits queue in the outbox →
   back online, the edits land.
