# Strategy: Journaler writing experience (MVP phase 4)

## Overview

Phase 3 left Evertold with a complete Steward admin area and a complete **backend** entry
API — `backend/src/evertold/api/entries.py` and `backend/src/evertold/journals/service.py`
already implement create / read / patch / publish / visibility / trash / restore with
visibility scoping and soft-delete. What does not exist is the screen set the Journaler
actually lives in: there is no Journaler shell, no editor, no My Journal.

This phase builds that shell and the write→read loop on top of the existing API, adding only
two small backend capabilities (a Steward phone number for the help footer, and a
written-order sort for the entry list). `docs/UX-PRINCIPLES.md` is binding throughout.

It is phased because it spans model → API → SPA across ~20 files and ~1400 new lines. Each
phase is sized to complete in a single `/implement-plan` session, so a token or time limit
loses at most one phase. This mirrors the phasing of `plans/complete/accounts-claim-links/`
(5 phases, backend-first, e2e last).

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Steward phone storage | `person.phone` column | The Steward is already a `Person`; `MePatch` is already the self-service edit path. A per-journal column duplicates data (v1 is one Steward per family) and an `app_setting` table is a whole model + CRUD for one string. Phase 8 viewer screens reuse it free. |
| Era shortcuts without life facts | Pure helper taking `birthYear: number \| null` | `LifeFact.birth_year` exists in the model but has no API until phase 7. A pure function with a null branch (plain decades) is fully Vitest-testable now, and phase 7 wires the real value in with a one-line change. No phase-7 scope pulled forward. |
| My Journal ordering | New `order=written` param, `created_at DESC` | `list_entries` defaults to `occurred_start DESC` (a memory timeline). But `occurred_precision` defaults to `unknown`, so a just-written entry has no `occurred_start` and would sink below every dated entry — the exact entry the elder is looking for becomes hardest to find. The existing default is untouched. |
| Autosave transport | Direct `PATCH /entries/{id}` + a localStorage mirror | Phase 5 replaces the localStorage mirror with the Dexie outbox. Keeping autosave behind one `saveFn` callback (`src/lib/journaler/autosave.ts`) means phase 5 swaps the callback, not the editor. |
| Route grouping | SvelteKit route group `(journaler)` | Gives Home / Write / My Journal one shared shell layout without adding a URL segment. Root `+layout.ts` already sets `ssr = false; prerender = false`, which every new route inherits. |
| Draft creation timing | Create the draft server-side on first keystroke | An entry row must exist before `PATCH` can autosave to it. Creating on mount would litter the database with empty drafts every time someone taps Write and backs out. |

## Architecture Overview

```
backend/src/evertold/
  models/people.py                    # + Person.phone
  alembic/versions/<rev>_add_person_phone.py   # NEW
  api/schemas.py                      # + PersonOut.phone, MePatch.phone, HelpContactOut
  api/auth.py                         # + GET /auth/help-contact; patch_me handles phone
  api/entries.py                      # + order query param
  journals/service.py                 # + order param on list_entries

frontend/src/
  lib/
    api/
      auth.ts                         # + phone, fetchHelpContact()
      entries.ts                      # NEW  typed entry client
      journals.ts                     # NEW  typed journal client
    journaler/
      prefs.ts                        # NEW  XL-text preference (localStorage)
      autosave.ts                     # NEW  debounce/flush engine
      draftCache.ts                   # NEW  localStorage belt-and-suspenders
      eras.ts                         # NEW  era shortcut computation
      entryDisplay.ts                 # NEW  badge/label helpers
    components/
      MemoryDatePicker.svelte         # NEW
      VisibilityOverride.svelte       # NEW
      SettingsSheet.svelte            # NEW
    session.ts                        # + journaler landing route
    strings.ts                        # + journaler / editor / journal / settings blocks
  routes/(journaler)/
    +layout.svelte                    # NEW  bottom tab bar + help footer + settings sheet
    home/+page.svelte                 # NEW  question slot + one big action
    write/+page.svelte                # NEW  editor (new entry)
    journal/+page.svelte              # NEW  My Journal list
    entries/[id]/+page.svelte         # NEW  read view
    entries/[id]/edit/+page.svelte    # NEW  editor (existing entry)

frontend/e2e/
  journaler.ts                        # NEW  claim-a-journaler sign-in helper
  journaler-write.spec.ts             # NEW
  journaler-publish.spec.ts           # NEW
  journaler-trash.spec.ts             # NEW
  a11y.spec.ts                        # NEW  axe-core sweep
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/journals/service.py` | Every entry write rule already exists: `create_entry`, `update_entry`, `publish_entry`, `set_visibility`, `trash_entry`, `restore_entry`, `list_entries`. Do not add new write paths. |
| `backend/src/evertold/journals/visibility.py` | `visible_entry_filter` — read scoping is done. |
| `backend/src/evertold/api/entries.py` | All seven routes exist; only `order` is added. |
| `backend/src/evertold/api/schemas.py` | `EntryCreate`, `EntryPatch`, `EntryOut`, `VisibilityUpdate`, `JournalOut` are complete and correct. |
| `frontend/src/lib/api/client.ts` | `request<T>()` + `ApiError`. Every new API module wraps this — never call `fetch` directly. |
| `frontend/src/lib/strings.ts` | All user-facing copy. New screens add blocks here; no inline strings. |
| `frontend/src/routes/layout.css` | `--text-*` scale and `--spacing-touch` / `--spacing-touch-lg` tokens (`min-h-touch`, `min-h-touch-lg`) already encode UX-PRINCIPLES §1 and §4. |
| `frontend/src/routes/admin/+layout.svelte` | The nav-shell pattern (word labels, `min-h-touch`, consistent placement). |
| `frontend/e2e/steward.ts` | `signInAsSteward`, `createJournaler` (returns the claim URL), `uniqueName`. The new journaler helper builds directly on `createJournaler`. |
| `frontend/playwright.config.ts` | `desktop-chromium` + `mobile-iphone` projects already configured; `global-setup.ts` bootstraps the Steward once. |
| `backend/tests/conftest.py`, `backend/tests/factories.py` | Existing fixtures for session/client/person/journal. |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `journaler-writing-experience-phase-01.md` | Backend: help contact + list ordering | `person.phone` + migration, `GET /auth/help-contact`, `order=written` on the entry list, pytest coverage | — |
| 2 | `journaler-writing-experience-phase-02.md` | Journaler shell + Home | Typed entry/journal API clients, XL-text preference, journaler routing, `(journaler)` shell with bottom tabs + help footer + settings sheet, Home screen | Phase 1 |
| 3 | `journaler-writing-experience-phase-03.md` | Editor: autosave + memory date | Autosave engine, localStorage draft cache, era helper, memory date picker, the write/edit screens | Phase 2 |
| 4 | `journaler-writing-experience-phase-04.md` | Publish, visibility override, My Journal | Publish confirmation, Private/custom override, My Journal list with badges, read view, trash + restore in settings | Phase 3 |
| 5 | `journaler-writing-experience-phase-05.md` | E2E + axe sweep | `@axe-core/playwright`, journaler claim helper, 4 e2e specs across both projects, zero serious axe violations | Phase 4 |

Each phase is sized to finish in one `/implement-plan` session (≤8 steps, ≤400 new lines).

## Deferred / Out of Scope for v1

- **Prompts / today's real question** (phase 6). Home renders a *slot* with placeholder copy;
  `Entry.answered_prompt_id` already exists and stays null.
- **Offline outbox / Dexie / service worker** (phase 5 of the MVP roadmap). The localStorage
  draft cache is a deliberate stopgap behind the `saveFn` seam.
- **Life-facts API and real era labels** (phase 7). `eraShortcuts` takes `birthYear`; callers
  pass `null` this phase.
- **Viewer screens** (phase 8) — read-only surfaces for invited family.
- **Rich text, photos, audio.** v1 entries are plain text (`Entry.body` is `Text`, and
  `docs/ARCHITECTURE.md` defers rich text deliberately).
- **Search** (phase 9). My Journal is a plain reverse-chronological list.
- **Steward-configurable cadence UI.** `Journal.cadence` exists but is phase 6's surface.

## End-to-End Verification

After all five phases:

```bash
# Backend
cd backend && uv run pytest -n auto -q && uv run ruff check src tests

# Frontend units + types + lint
cd frontend && npm run test && npm run check && npm run lint

# E2E across both projects (builds the SPA first — the webServer serves ./build)
cd frontend && npm run build && npx playwright test
```

Manual smoke, on a phone-sized viewport:

1. Sign in as the Steward, create a Journaler, open their claim link in a fresh context.
2. Land on Home — one big "Write something" action, bottom tabs, help footer.
3. Write a paragraph, wait for the autosave chip, hard-reload — the text is intact.
4. Set a memory date via an era shortcut; confirm saving is never blocked.
5. Save — the confirmation reads "Saved. Your family can read this."
6. My Journal shows it with no Draft badge; toggle it to Private and confirm the badge.
7. Settings → Trash the entry, then restore it. It returns to My Journal unchanged.
8. Turn on XL text; confirm it persists across a reload and every target stays ≥48px.
