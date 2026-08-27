# Strategy: Large-journal scaling (server pagination + seeded perf smoke)

## Overview

`docs/ENGINEERING-IMPROVEMENTS.md` item 5. Every REST list in EverTold today is "the whole
collection in one JSON response" — fine at family scale year one, quietly quadratic in payload
and serialization cost as a journal accretes, and immediately wrong the moment a StoryWorth
import or `POST /dev/bulk-entries` seeds thousands of rows. The sync protocol already pages
correctly (`sync/service.py::pull`: `limit + 1`, `has_more`, `new_cursor`); the REST reads are
the unpaged exception. This strategy makes the growing lists bounded on the same pattern, caps
the online clients that consume them, and then locks the result in with a seeded latency-budget
test that runs in the normal backend gate.

Four phases. Each is sized to complete in a single `/implement-plan` session so a token or time
limit loses at most one phase, and each leaves the tree green: phase 1 bounds the one endpoint
that actually hurts, phase 2 finishes the audit, phase 3 catches the clients and the docs up,
phase 4 proves it at scale. Run them in order — phase 3 consumes the wire shapes phases 1 and 2
introduce, and phase 4's budgets assume the bounded reads are already in place.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Wire shape | Envelope `{items, has_more, next_offset}` | Matches the codebase's own bounded-read precedent (`SyncPullOut.has_more`/`new_cursor`, `SearchOut.truncated`). A bare array cannot distinguish a full last page from a truncated one. The only SPA consumer of the entries list (`frontend/src/lib/api/entries.ts::listEntries`) has **no production caller** — both journal screens read the Dexie mirror — so the blast radius is tests and OpenAPI, not an elder-facing screen. |
| Paging mechanism | `limit` / `offset` | Works uniformly for *both* orderings. The default `order="occurred"` sorts by `CASE(occurred_start IS NULL) , occurred_start DESC, created_at DESC`; a `created_at+id` keyset tuple would have to encode the null-bucket flag, giving one endpoint two paging contracts whose meaning changes with `order`. At family scale (single-digit thousands) SQLite offset scans are cheap, and phase 4 measures exactly that claim. |
| Cap enforcement | 422 at the router, defensive clamp in the service | Mirrors `api/search.py::MAX_QUERY_LEN` — "a cap here rather than in the service so an oversized value is rejected at the boundary". The service clamps too, because tests and jobs call it directly. |
| Truncation detection | Fetch `limit + 1`, trim to `limit` | Exactly what `sync/service.py::pull` does, for the same reason: `has_more` must be a fact about the query, not an inference from page fullness. |
| Frontend scope | Plumb clients, cap admin lists, no new paging UI | The two entry-list screens are mirror-backed and belong to item 10 (Dexie query scaling), explicitly out of scope here. The admin screens no elder ever sees get a bounded fetch and a "showing N of many" line instead of pagination controls. |
| Perf test venue | pytest, inside `just test-api` | `ci.yml` is pinned by `backend/tests/test_ci_workflow.py::test_ci_workflow_runs_the_local_gate` to exactly five `just` recipes, and `e2e.yml` is nightly-only. A pytest module gates on every push and PR with no workflow change. |
| Perf seeding | ORM `session.add_all`, not Core `insert()` | A Core insert bypasses the `before_flush` listener (`db.py` → `sync/revision.py::stamp_sync_columns`), leaving `rev = 0` — which would make the sync-pull arm of the perf test measure an empty result set. `add_all` keeps rev stamping *and* fires the `entry_fts_ai` trigger, so the search arm has a real index. |

## Architecture Overview

```
backend/
  alembic/versions/
    a4f21c7b9e03_add_entry_journal_created_index.py   NEW (phase 1)
  src/evertold/
    journals/service.py        EntryPage dataclass, DEFAULT_PAGE_SIZE/MAX_PAGE_SIZE,
                               list_entries(..., limit, offset) -> EntryPage      (phase 1)
    prompts/service.py         list_all_prompts / list_asks bounded               (phase 2)
    notifications/service.py   list_for bounded (per-arm limit+1, merge, trim)    (phase 2)
    api/entries.py             route -> EntryPageOut                              (phase 1)
    api/admin.py               /admin/journals/{id}/prompts -> PromptPageOut      (phase 2)
    api/viewer.py              /asks, /notifications -> paged envelopes           (phase 2)
    api/schemas/entries.py     EntryPageOut                                       (phase 1)
    api/schemas/prompts.py     PromptPageOut                                      (phase 2)
    api/schemas/notifications.py  AskPageOut, NotificationPageOut                 (phase 2)
    api/schemas/__init__.py    re-exports + __all__ (test_schemas_package enforces)
    demo_seed/bulk.py          bulk_entry_fields() generator extracted            (phase 4)
  tests/
    test_entries_pagination.py       NEW (phase 1)
    test_list_bounds_audit.py        NEW (phase 2)
    test_large_journal_perf.py       NEW (phase 4)
frontend/src/lib/
    api/entries.ts             listEntries -> EntryPage                           (phase 3)
    api/adminPrompts.ts        listJournalPrompts -> PromptPage                   (phase 3)
    api/asks.ts, api/notifications.ts                                             (phase 3)
    strings.ts                 admin.showingSomeOfMany copy                       (phase 3)
docs/
    ARCHITECTURE.md            "REST list pagination" subsection                  (phase 3)
    ENGINEERING-IMPROVEMENTS.md  item 5 marked DONE with measurements             (phase 4)
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/sync/service.py::pull` | The `limit + 1` → detect → trim pattern, and the `PullPage` frozen dataclass shape that a router serializes. |
| `backend/src/evertold/api/schemas/search.py::SearchOut` | The `TYPE_CHECKING`-guarded import of a service dataclass plus a `from_*` classmethod — the sanctioned way a schema reads a domain result without inverting the layering. |
| `backend/src/evertold/api/search.py` | The "cap at the boundary" comment style and `Query(...)` constraint placement. |
| `backend/src/evertold/journals/visibility.py::visible_entry_filter` | Unchanged. Every paged query still composes it; pagination is applied *after* the predicate, never instead of it. |
| `backend/src/evertold/demo_seed/bulk.py` | The deterministic filler-text generator (`BULK_SEED = 1979`, `_SUBJECTS`/`_PLACES`/`_OBJECTS`) — phase 4 extracts its row-building loop rather than writing a second corpus. |
| `backend/tests/test_sync_push_bulk.py` | The timing-test house style: `time.perf_counter()`, a `logger.info` line with the measured figures, and a deliberately slack bound with a comment saying why a tight one would flake. |
| `backend/tests/factories.py` | `make_person`, `make_journal`, `make_audience`, `make_grant`, `make_entry` for every fixture below. |
| `frontend/e2e/perf.spec.ts` | Existing throttled browser perf spec — **not modified**; phase 4's budgets are server-side and complementary. |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | large-journal-scaling-phase-01.md | Bounded `list_entries` | `GET /journals/{id}/entries` returns `{items, has_more, next_offset}` with a 100-entry default and a 500 cap, backed by a composite index | — |
| 2 | large-journal-scaling-phase-02.md | Finish the list audit | `list_all_prompts`, `list_asks`, `notifications.list_for` bounded on the same pattern; the bounded-by-construction lists documented and pinned by a test | Phase 1 |
| 3 | large-journal-scaling-phase-03.md | Clients + docs | SPA API clients speak the envelope; admin prompts screen caps with honest copy; ARCHITECTURE.md records the contract | Phases 1–2 |
| 4 | large-journal-scaling-phase-04.md | Seeded perf budgets | `test_large_journal_perf.py` seeds a 3,000-entry journal and gates list/search/sync-pull latency in `just test-api` | Phases 1–3 |

Each phase is sized to finish in one `/implement-plan` session (≤6 steps, ≤400 new lines).

## Deferred / Out of Scope for v1

- **Mirror (Dexie) query scaling** — `ENGINEERING-IMPROVEMENTS.md` item 10. The Journaler's
  `/journal` and the Viewer's `/journals/[id]` both read `frontend/src/lib/sync/entries.ts`
  (mirror-only, by design), so neither is touched here. Their scaling story is Dexie compound
  indexes and windowed reads, not REST paging.
- **Search literal-pass gating** — item 11. Phase 4's search budget will *measure* the
  unindexed `LIKE` pass at 3,000 entries and record the figure; deciding whether to gate it is
  item 11's own session, and phase 4's budget is set with enough slack not to pre-empt it.
- **Total counts** — no `total` field on any envelope. `COUNT(*)` through
  `visible_entry_filter`'s correlated EXISTS subqueries costs as much as the page itself, and
  nothing in the product shows "page 3 of 47".
- **Cursor/keyset paging** — revisit only if a journal ever reaches a size where deep offsets
  measure badly. Phase 4's flatness test is what would catch that.
- **Bounding lists that cannot grow** — admin people, reactions on one entry, a journal's
  audiences and life facts. Phase 2 documents *why* rather than adding parameters nobody needs.

## End-to-End Verification

After all four phases:

```
cd backend && uv run pytest -x -q -n auto
cd backend && uv run ruff check src tests alembic && uv run ruff format --check src tests alembic
cd frontend && npm run test:unit -- --run
just lint-web
just check                      # the full local gate, if time allows
```

Manual smoke (needs Docker or a local uvicorn):

1. `just dev-api`, then `EVERTOLD_DEV_SEED_API=1` and
   `POST /api/dev/bulk-entries {journal_id, count: 1000}` three times against one journal.
2. `GET /api/journals/{id}/entries` returns 100 items with `has_more: true` and
   `next_offset: 100`; `?limit=501` is a 422; `?offset=2900` returns the tail with
   `has_more: false` and `next_offset: null`.
3. The Steward's `/admin/journals/{id}/prompts` screen renders and shows the
   "showing the first N" line rather than hanging.
4. Migration reversibility: `uv run alembic downgrade -1 && uv run alembic upgrade head`
   round-trips cleanly (CLAUDE.md § Safety invariants).
