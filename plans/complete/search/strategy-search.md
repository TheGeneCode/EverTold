# Strategy: Search (MVP Phase 9)

## Overview

Any signed-in person can search every entry they are allowed to see — the canonical case
being a Viewer typing "Ruth" and getting back every permitted memory that mentions her,
grouped by whose journal it lives in. The server searches the phase-2 `entry_fts` FTS5 index
strictly through `visible_entry_filter`; the client searches its Dexie mirror when the server
cannot be reached, and says which one produced the results. This is phased across five plans
because it spans three layers (backend service + API, shared frontend search library, two UI shells) and
because the safety-critical part — "search must never return an entry the caller cannot
read" — deserves a session of its own with the phase-2 permission-matrix generator pointed at
it before any UI exists to hide behind. Each phase is sized to finish in a single
`/implement-plan` session, so a token or time limit costs at most one phase; this mirrors how
`plans/complete/08 - viewer-experience/` was built.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Highlighting | Structured `(start, end)` offset marks, **not** HTML | Rendering server-supplied `<b>` would force `{@html}` on user-authored bodies — an XSS hole in exactly the field a family types freely into. Offsets render as text nodes on both sides. |
| Snippets | Hand-written `make_snippet`, not FTS5 `snippet()` | The offline path has no FTS5. One algorithm, ported to TS with the same test table, means device results and server results look identical rather than subtly different. FTS5 is still used for `bm25()` ranking. |
| FTS query escaping | Every token double-quoted, last one prefixed `*` | A person typing `mum's 60th - Ruth` must not hit `fts5: syntax error`. Quoting turns `AND`, `-`, `*`, `:`, `NEAR` into data. |
| Visibility composition | FTS runs as a `sa.text(...)` subquery joined to `Entry`; `visible_entry_filter` sits in the outer `WHERE` | The predicate's subqueries reference `Journal` internally. Adding `Journal` to the outer FROM makes SQLAlchemy auto-correlate them and silently break the audience-membership check — the gotcha `notifications/service.py` and `prompts.service.list_asks` both document. `entry_fts` is not referenced by the predicate, so joining it is safe. |
| Name reliability | Second LIKE pass over entry text seeded with matching `life_fact.name` values | Porter stemming mangles names ("Ruth" → "ruth", but "Rutherford" also stems near it, and "Bess"/"Bessie" do not unify). ARCHITECTURE.md §Search already specifies this pass. |
| Journaler search entry point | Header button + a search field on `/journal` — **no new tab** | The Journaler tab bar already carries 4 tabs plus a conditional 5th; a 6th breaks UX-PRINCIPLES §8 and reflows when the Family tab appears (§10). The Viewer's 3-tab bar gets a proper `tab-search`. |
| Journaler's own drafts / trash | Drafts **yes**, trash **no** | An unfinished draft is a thing the writer is hunting for; a trashed memory is one they put away. Trash stays reachable through Settings → Trash. No filter UI — filters are out of scope. |
| Recent searches | `localStorage`, cap 5, per-device | Same store and shape as `$lib/journaler/prefs.ts`. Nothing to sync; a search history is not a memory. |

## Architecture Overview

```
backend/src/evertold/search/
    __init__.py
    query.py            # tokenise + escape a person's typing into an FTS5 MATCH expression
    highlight.py        # make_snippet / mark_all — pure, mirrored in TS
    ranking.py          # Candidate + rank(): tier by hit kind, bm25, recency, id
    service.py          # search() — FTS pass + exact/name pass, through visible_entry_filter
    maintenance.py      # rebuild_index() / check_integrity() for the phase-12 restore drill
backend/src/evertold/api/
    search.py           # GET /api/search
    schemas.py          # + SearchOut / SearchGroupOut / SearchHitOut / SearchSnippetOut
backend/tests/
    test_search_query.py         test_search_highlight.py     test_search_ranking.py
    test_search_service.py       test_search_api.py           test_search_visibility.py
    test_search_integrity.py     test_search_maintenance.py

frontend/src/lib/search/
    types.ts            # SearchResult / SearchGroup / SearchHit / Snippet — one shape, both sources
    highlight.ts        # TS port of highlight.py, same test table
    ranking.ts          # TS port of ranking.py, used by the offline path
    local.ts            # searchMirror() — Dexie scan, returns source: 'device'
    recent.ts           # localStorage recent searches
    run.ts              # runSearch(): server first, mirror on ApiError
frontend/src/lib/api/search.ts
frontend/src/lib/components/SearchScreen.svelte   # big input + roomy results, both shells
frontend/src/routes/(viewer)/search/+page.svelte
frontend/src/routes/(journaler)/search/+page.svelte
frontend/e2e/search.spec.ts
frontend/e2e/search-offline.spec.ts
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/journals/visibility.py` | `visible_entry_filter(person_id)` — the one predicate. Compose it; never branch it. |
| `backend/src/evertold/notifications/service.py:113-140` | The exact shape for "compose the predicate, then resolve `Journal` in a **second** query". Copy the structure, not just the idea. |
| `backend/alembic/versions/1312f37a0f4b_v1_schema.py:26-55` | `entry_fts` (external-content, `porter unicode61`) and its `_ai`/`_ad`/`_au` triggers. Already shipped — phase 9 verifies, never re-creates. |
| `backend/tests/test_visibility_property.py` | `build_random_world` + `oracle_visible` — the phase-2 permission-matrix generator. Phase 1 points it at search. |
| `backend/tests/factories.py` | `make_person`, `make_journal`, `make_audience`, `make_entry`, `make_grant`, `share_entry`. |
| `backend/src/evertold/api/entries.py` | Route style: `CurrentPersonDep`, `SessionDep`, service call, `*Out.model_validate`. |
| `frontend/src/lib/sync/entries.ts` | `listAllEntries` / `listEntries` — the mirror-only read path offline search must go through. |
| `frontend/src/lib/sync/journals.ts` | `cachedJournals` for journal names in device-sourced results. |
| `frontend/src/lib/journaler/entryDisplay.ts` | `entryHeading`, `entryPreview`, `memoryDateSummary` — result cards must read like feed cards. |
| `frontend/src/lib/strings.ts` | Every word. Add a `search: { … }` block; author no copy in a component. |
| `frontend/e2e/viewer.ts` | `aFamily`, `signInAsNewViewer`, `publishEntry`, `publishPrivateEntry`, `answerPileQuestion`, `reloadUntil`. `reloadUntil` is the waiting rule for every cross-context hand-off. |
| `frontend/e2e/offline.spec.ts` | The established way to take a context offline and back. |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | search-phase-01.md | Search core (backend) | `evertold.search` package: query escaping, snippet/highlight, ranking, and the `search()` service composing `visible_entry_filter`. Pure-unit + service tests. No HTTP. | — |
| 2 | search-phase-02.md | Search API + permission proof | `GET /api/search`, the `Search*Out` schemas, and the truth-table suite that proves search never returns an unreadable entry — the phase-2 oracle pointed at the endpoint. | Phase 1 |
| 3 | search-phase-03.md | Frontend search library | `$lib/search/`: shared types, the TS ports of the highlighter and ranker, `local.ts` mirror scan, `recent.ts`, `run.ts` online-first orchestration, `$lib/api/search.ts`. Vitest only, no UI. | Phase 2 |
| 4 | search-phase-04.md | Search UI in both shells | `Marked.svelte` + `SearchScreen.svelte`, `/search` (Viewer tab) and `/find` (Journaler header button + a field on My Journal), `?q=` highlight and scroll-to-match on both reading views, the `search` copy block. | Phase 3 |
| 5 | search-phase-05.md | FTS integrity, maintenance + e2e | `search/maintenance.py` + `just rebuild-index`, trigger-integrity tests driven through the real API and sync-push write paths, and the Playwright specs (permitted-hits, no-leak, offline). | Phase 4 |

Each phase is sized to finish in one `/implement-plan` session (≈ ≤8 steps, ≤400 new lines).
Phases 4 and 5 are split for size rather than by the two-signal rule — the UI is one
architectural layer, but the component, two routes, two shells' entry points and two reading
views are a session's work before any e2e exists.

## Deferred / Out of Scope for v1

- **Filters and facets** beyond grouping by journal — no date range, no person filter, no
  status toggle. The brief scopes them out and every one of them is a control an elder has to
  decide about (UX-PRINCIPLES §19).
- **Semantic / AI search** — FUTURE-IDEAS, and it would mean shipping a model or calling a
  cloud service, which the no-external-dependencies rule forbids.
- **Searching prompts, life facts, or asks as first-class results.** Life-fact names are read
  only to *seed* the entry search; a fact never appears as its own result row.
- **Cross-journal grouping proven end-to-end.** A Viewer cannot be granted a second journal
  through any current surface (`create_viewer` makes the grant with the person; reissuing a
  link copies the payload it had; there is no add-grant endpoint). Grouping therefore gets
  full unit and pytest coverage with multi-journal fixtures, and the Playwright spec proves
  single-journal search with a comment naming the gap. Closing it is a Steward-admin change,
  not a search change.
- **Server-side search-result paging.** A hard cap (`SEARCH_LIMIT = 50` hits, 500 FTS
  candidates) with a `truncated` flag, and no "next page". At family scale nobody reaches it.
- **Scheduling the index rebuild.** `rebuild_index` is a callable plus a `just` recipe; wiring
  it into APScheduler is a phase-12 ops decision, exactly as `jobs/purge.py` is today.

## End-to-End Verification

After all four phases:

```
just lint-api            # ruff check + format --check, 0 findings
just test-api            # full pytest suite
just lint-web            # eslint + svelte-check, 0 warnings
just test-web            # vitest
just test-e2e            # playwright, desktop + iPhone projects
```

Then a manual smoke against `just dev-api` + `just dev-web`:

1. Sign in as a Viewer with a grant. Type `Ruth` into the search tab. Only permitted entries
   come back, grouped under the Journaler's name, each with a highlighted snippet and a fuzzy
   memory date.
2. Tap a result → the reading view opens with that match highlighted and scrolled into view.
3. Journaler side: header **Search** button and the field on `/journal` both reach the same
   screen. A draft they are part-way through appears; a trashed entry does not.
4. Kill the API (`Ctrl-C` on `dev-api`), search again on the Journaler's device: results still
   arrive from the mirror and the status chip says so.
5. `just rebuild-index`, then repeat step 1 — identical results.
