# Strategy: Viewer Experience (MVP phase 8)

## Overview

Phase 8 builds the Viewer-facing half of Evertold: reading what a Journaler has shared,
asking follow-up questions on a specific entry, contributing questions from anywhere, and
hearing back when an answer lands. This closes the family loop and is the **MVP milestone**
(`docs/ARCHITECTURE.md` §Milestones). Viewers are often elderly too, so
`docs/UX-PRINCIPLES.md` binds these screens with full force (§22 says so explicitly).

It is phased because it crosses four layers — models/services, REST API, the sync protocol,
and a whole new SvelteKit route group — and because one of its changes (widening `pull()` to
carry a Viewer's own asked questions) touches an invariant every other phase relies on. Each
phase below is **sized to complete in a single `/implement-plan` session**, so a token or
time limit kills at most one phase's worth of work, and `/implement-plan` resumes cleanly at
a phase boundary. This mirrors how phases 6 and 7 were built (7–8 phases each; see
`plans/complete/06 - prompt-system/` and `plans/complete/07 - life-facts-personalization/`).

**The good news found during exploration:** the server-side foundation is already in place.
`visible_entry_filter` (`backend/src/evertold/journals/visibility.py`) already resolves Viewer
reads on every path; `pull()` already mirrors every entry a Viewer can see; the `notification`
table, `prompt.about_entry_id`, and `PromptSource.followup` all already exist in the v1 schema
migration (`backend/alembic/versions/1312f37a0f4b_v1_schema.py`). **No server migration is
needed in this phase.**

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Feed data source | The Dexie mirror, not a new `/feed` endpoint | `pull()` already scopes entries to `_reachable_journal_ids` and partitions them with `visible_entry_filter`, so a Viewer's mirror *already* holds exactly what they may read. ARCHITECTURE's "Reads are mirror-only" then gives offline feed + offline re-reading for free, with no second code path to keep honest. |
| Prompt context on an entry | `EntryOut.answered_prompt_text`, resolved server-side | Prompts pull Journaler-only (plus, after phase 4, the caller's own asks), so a reservoir question that sparked an entry is **not** in a Viewer's mirror. Denormalising the one string onto the entry payload beats either shipping prompt rows to Viewers (a real leak surface: pile ordering, snoozes, skipped questions) or a second fetch on every read. |
| Viewer ask sync | Widen `pull()`'s prompt query to `author_person_id == person_id` | *(User decision.)* A Viewer's asks land in the mirror, so "waiting / answered" reads offline like every other screen and the outbox `create` op's `duplicate` echo works. Costs one edit to the "prompts pull Journaler-only" line in ARCHITECTURE.md, made deliberately in phase 4. |
| Viewer composer | `PromptComposer.svelte` with `context={null}` | *(User decision.)* Life facts are `_require_journaler`-gated to read (`api/facts.py:29`), so a Viewer cannot build a `FactContext` client-side. The component already degrades to exactly a plain textarea when `context` is null. The **server** still renders the text against the journal's facts at compose time, so a `{name}` a Viewer happens to type resolves anyway — with zero new leak surface. |
| Shell for a journaler-who-also-views | A conditional 5th tab on the `(journaler)` layout, plus a separate `(viewer)` group | *(User decision.)* Keeps "my writing" and "their writing" visually distinct, keeps each tab bar within §8's budget, and satisfies §10 (controls never reflow between visits — the Family tab's presence is a property of the person, not of the current screen). |
| Notification delivery | Rows written eagerly at publish, **re-checked against `visible_entry_filter` on every read** | The read-time re-check is what makes "if the answer's visibility excludes the asker, they never hear more" true by construction rather than by remembering to check. A revoked grant or a narrowed visibility makes an already-written notification silently vanish. Eager rows (rather than pure derivation) keep `read_at` meaningful and give phase 11's email jobs something to hang off. |
| Read state / "N new" badge | Local, in Dexie `meta` | The phase-8 requirement says so ("read state tracked locally per device"). `Entry.rev` is a monotonic global counter, so a single stored watermark per person is enough — no server round-trip, and it works offline. |

## Architecture Overview

```
backend/src/evertold/
  models/
    entry.py                    # + `answered_prompt` viewonly rel + `answered_prompt_text` property
    journal.py                  # + `journaler` viewonly rel + `journaler_display_name` property
    prompt.py                   # + `author` viewonly rel + `author_display_name` property
  notifications/                # NEW module
    __init__.py
    service.py                  # record_answers / list_for / mark_read / mark_all_read
  prompts/service.py            # + _require_reader, compose_viewer_prompt, compose_question
  journals/service.py           # publish_entry / set_visibility call notifications.record_answers
  sync/service.py               # pull() widened for own-authored prompts; create op dispatches
  api/
    schemas.py                  # + answered_prompt_text, journaler_display_name, author_*,
                                #   ViewerAskIn, AskOut, NotificationOut
    viewer.py                   # NEW router: POST /journals/{id}/asks, GET /asks,
                                #   GET /notifications, POST /notifications/{id}/read, .../read-all
    __init__.py                 # wire viewer_router

frontend/src/
  lib/
    api/
      entries.ts                # Entry + answered_prompt_text
      journals.ts               # Journal + journaler_display_name
      prompts.ts                # Prompt + author_person_id / author_display_name
      notifications.ts          # NEW
      asks.ts                   # NEW (REST fallback for ask state on first load)
    sync/
      db.ts                     # version(4): `journals` store, prompts.author_person_id index
      mirror.ts                 # putJournals / listMirrorJournals / feedEntries / myAsks
      prompts.ts                # askQuestion(journalId, text, aboutEntryId | null)
    viewer/                     # NEW pure-logic module (the `journaler/` twin)
      feed.ts                   # feedItems(), newCount()
      readState.ts              # readSeenRev / markSeen (Dexie meta)
      asks.ts                   # askStatus()
    journaler/
      entryDisplay.ts           # + memoryDateSummary() extracted from the journaler read page
      promptDisplay.ts          # + promptAttribution() -> "From Ruth"
    components/
      NotificationBell.svelte   # NEW
      ViewerTabBar.svelte       # NEW (shared markup for the viewer layout)
    session.ts                  # LandingRoute gains '/feed'; LandingFacts gains has_grants
    strings.ts                  # + `viewer` block
  routes/
    (journaler)/+layout.svelte  # + conditional "Family" tab
    (viewer)/                   # NEW route group
      +layout.svelte            # tab bar, journal switcher, bell
      feed/+page.svelte         # Home
      journals/[id]/+page.svelte
      entries/[id]/+page.svelte # reading view + "Ask ⟨name⟩ about this"
      ask/+page.svelte          # contribute a question + "questions you've asked"

frontend/e2e/
  viewer.ts                     # NEW helpers (signInAsNewViewer)
  viewer-family-loop.spec.ts    # NEW multi-context family simulation
  viewer-no-leak.spec.ts        # NEW answered-but-private
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/journals/visibility.py` | `visible_entry_filter(person_id)` — compose it into **every** new read path (feed, ask-answer resolution, notification serving). Never write a second predicate. |
| `backend/src/evertold/journals/service.py` | `_get_visible_entry`, `_has_grant`, `_require_journaler`, and the `NotFoundError`/`ForbiddenError`/`ConflictStateError`/`InvalidShareTargetError` vocabulary already mapped to status codes in `main.py:_ERROR_MAP`. |
| `backend/src/evertold/prompts/service.py` | `_next_custom_position`, `journal_context`, `_provenance`, `render`, `is_fanout` — a Viewer's question is composed through the same personalization pipeline as a Journaler's. |
| `backend/src/evertold/sync/service.py` | `_apply_prompt_op` dispatch shape, `_visible_prompt_or_none`, the per-op ledger/rollback contract. |
| `backend/tests/factories.py` | `make_person`, `make_journal`, `make_grant`, `make_audience(default=True)`, `make_entry`, `make_prompt`, `share_entry`, `login_as` — every new backend test builds its family from these. |
| `frontend/src/lib/components/PromptComposer.svelte` | The Viewer's ask box **is** this component with `context={null}` / `onfanout={null}`. Do not fork it. |
| `frontend/src/lib/sync/{engine,outbox,mirror}.ts` | `enqueue()` + `engine.syncNow()` + `putPrompt()` — the viewer ask write is the same optimistic-then-queue shape as `composePrompt`. |
| `frontend/src/routes/(journaler)/+layout.svelte` | The tab-bar markup, `min-h-touch-lg`, `aria-current`, safe-area inset, and help-footer pattern — the viewer layout is a sibling of this, not a reinvention. |
| `frontend/e2e/steward.ts` | `signInAsSteward`, `createJournaler`, `createViewerLink`, `uniqueName` — the multi-context family simulation is built entirely on these. |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `viewer-experience-phase-01.md` | Viewer read surface | `EntryOut.answered_prompt_text` + `JournalOut.journaler_display_name`, and a visibility regression suite that re-exercises the predicate through every Viewer read path | — |
| 2 | `viewer-experience-phase-02.md` | Viewer asks (API) | `compose_viewer_prompt` + `POST /journals/{id}/asks` + `GET /asks`, author attribution on `PromptOut`, the answered-but-private no-leak rule | Phase 1 |
| 3 | `viewer-experience-phase-03.md` | Notifications | `notifications/service.py`, publish/visibility hooks, `GET /notifications` with the read-time visibility re-check | Phase 2 |
| 4 | `viewer-experience-phase-04.md` | Viewer sync | `pull()` widened to own-authored prompts, viewer `create` op dispatch, Dexie v4 + mirror/outbox wiring | Phase 2 |
| 5 | `viewer-experience-phase-05.md` | Viewer shell + reading | `(viewer)` route group, tab bar + journal switcher, Home feed, entry reading view, landing-route change | Phase 4 |
| 6 | `viewer-experience-phase-06.md` | Ask flows + bell | "Ask ⟨name⟩ about this", the Ask tab, "questions you've asked" state list, notification bell, "From Ruth" on the Journaler's pile, the Family tab | Phase 5 |
| 7 | `viewer-experience-phase-07.md` | E2E + a11y + docs | Multi-context family simulation, no-leak spec, offline viewer spec, axe-core on every new screen, ARCHITECTURE/README updates | Phase 6 |

Each phase is sized to finish in one `/implement-plan` session (≈ ≤8 steps, ≤400 new lines).

## Deferred / Out of Scope for v1

- **Comments and reactions.** The v1 scope guard in `plans/mvp/README.md` is explicit:
  follow-up questions are the only Viewer→Journaler channel.
- **Email notifications** — phase 11. Phase 8 ships the in-app bell only; the `email_job`
  table stays untouched. The `notification` rows this phase writes are what phase 11's digest
  will read.
- **Search** — phase 9. The Viewer's journal tab is a chronological list, not a searchable one.
- **Viewer export** — phase 10 ("Viewers export only what they can see").
- **A Viewer suggesting life facts.** `POST /journals/{id}/facts/suggest` already exists from
  phase 7; phase 8 does **not** add a Viewer-facing UI for it. Out of scope, not broken.
- **Selective mirroring.** ARCHITECTURE aspires to "Viewer devices mirror only lightweight
  feed metadata + entries they've opened"; the implemented `pull()` mirrors everything a
  Viewer may see, which is correct and far simpler at family scale. Revisit only if a real
  journal makes a Viewer's mirror uncomfortably large.
- **Naming the asker to *other* Viewers.** `author_display_name` is shown to the Journaler
  (their pile) and to the asker themselves. It is not surfaced on the feed.

## End-to-End Verification

After all seven phases:

```bash
# Backend
cd backend && uv run pytest -n auto
cd backend && uv run ruff check src tests

# Frontend units + build
cd frontend && npm run lint && npm run check && npm run test:unit -- --run && npm run build

# End-to-end, including the offline and iPhone-viewport projects
cd frontend && npx playwright test
```

Then the manual acceptance walk, matching `plans/mvp/README.md`'s definition of done:

1. Steward signs in, creates Journaler "Mary" and Viewer "Ruth" on Mary's journal.
2. Mary answers Today's Question and publishes to the standing audience.
3. Ruth opens the app → lands on `/feed` → sees "Mary wrote about her wedding — Tuesday"
   with a "1 new" badge; the badge clears once she has looked.
4. Ruth opens the entry → big type, the sparking question shown as context, the memory date
   in fuzzy words → taps "Ask Mary about this" → types a follow-up → it queues and syncs.
5. Mary's Questions tab shows the follow-up labelled **"From Ruth"**, linked to the entry.
6. Mary answers it and publishes to the standing audience.
7. Ruth's bell shows 1; tapping it opens the answer.
8. Repeat step 6 with **"Keep this private"** → Ruth's bell stays empty and the entry never
   appears on her feed or in her mirror (tombstoned on the next pull).
9. In airplane mode, Ruth re-reads an already-opened entry and composes a new question; it
   queues and lands when the connection returns.
