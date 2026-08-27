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

Manual smoke (local `uv`/`npm` toolchain, no Docker needed — this exercises the same
`seed_bulk_for_journal` path phase 4's pytest module measures, just eyeballed in a browser):

0. **Seed a 3,000-entry journal.** From the repo root:

   ```
   just demo -Bulk 3000
   ```

   This wipes the local dev database, seeds the full persona cast, writes
   `.demo/personas.json`, starts both servers, and opens a browser **already signed in as
   Marjorie** (the default `-Persona marjorie`) because it navigates straight to her claim
   link. Read her journal id out of the manifest for the steps below:

   ```
   uv run --project backend python -c "import json; d=json.load(open('.demo/personas.json')); print(next(p for p in d['personas'] if p['key']=='marjorie')['journal_ids'][0])"
   ```

   (PowerShell equivalent: `(Get-Content .demo/personas.json | ConvertFrom-Json).personas | Where-Object key -eq marjorie | Select -ExpandProperty journal_ids`.)

   Call the id `$JID` below. Leave this browser tab open — its cookie is Marjorie's session,
   which is what `visible_entry_filter` requires; a Steward session cannot read her entries
   (`journals/visibility.py` has no steward branch by design), so steps 1–2 only work signed
   in as the journaler herself.

1. **Bounded page + cap + tail, all from that same signed-in tab.** Since these are plain
   GETs, just navigate the browser to each URL (or open devtools → Console and
   `fetch(url).then(r=>r.json()).then(console.log)` if you want pretty JSON instead of a raw
   download):

   | URL | Expect |
   |---|---|
   | `http://localhost:5173/api/journals/$JID/entries` | `items.length === 100`, `has_more: true`, `next_offset: 100` (defaults: `DEFAULT_PAGE_SIZE=100`) |
   | `http://localhost:5173/api/journals/$JID/entries?limit=501` | HTTP 422 (`MAX_PAGE_SIZE` is 500, enforced at the router) |
   | `http://localhost:5173/api/journals/$JID/entries?limit=100&offset=2900` | the tail slice, `has_more: false`, `next_offset: null` — Marjorie's seeded entries plus the 3,000 bulk ones should total comfortably past 2,900 |

   Go through the SPA's dev-server origin (`:5173`, which Vite proxies to `:8000`), not
   `:8000` directly — the session cookie's `SameSite`/origin was set against `:5173` by
   `dev-api`'s `EVERTOLD_PUBLIC_BASE_URL`.

2. **Admin prompts screen, as the Steward.** Open a *second, separate* browser profile or a
   private window (one browser = one session cookie; do not reuse Marjorie's tab) and sign in
   with the credentials `just demo` printed to the terminal — also in the manifest:

   ```
   uv run --project backend python -c "import json; d=json.load(open('.demo/personas.json')); print(d['steward']['login_url'], d['steward']['password'])"
   ```

   Sign in as `"Steward"` with that password at the printed `/login` URL, then browse to
   `http://localhost:5173/admin/journals/$JID/prompts`. It should render promptly (not hang)
   and show a "showing the first N" line rather than a full unbounded dump — bulk-seeded rows
   are entries, not prompts, so this mainly confirms the screen still behaves once the
   journal it belongs to is large.

3. **Migration reversibility** (CLAUDE.md § Safety invariants — every migration must be
   reversible or back up first; this one only touches an index, so a plain round-trip
   suffices without a manual backup step):

   ```
   cd backend
   uv run alembic downgrade -1
   uv run alembic upgrade head
   ```

   Confirm the composite index is gone after the downgrade and back after the upgrade:

   ```
   uv run python -c "import sqlite3; c=sqlite3.connect('data/evertold.db'); print([r[1] for r in c.execute(\"PRAGMA index_list('entry')\")])"
   ```

   run once after each alembic step — the index name should disappear then reappear.

4. **Tear down.** `just demo-stop` from the repo root when done; the seeded database and
   `.demo/personas.json` are throwaway (`just demo` always wipes and re-seeds on the next
   run).

Skip Docker/NAS for this smoke: `just nas-deploy` only ever deploys `origin/main` to the
family's live instance, never a working tree, so it can't test this branch pre-merge, and the
family's real data makes it the wrong place for a first look at unreviewed pagination code
regardless. Run it only after this branch is merged, if a NAS-specific regression is
suspected — see `docs/ops/UPDATE.md`.
