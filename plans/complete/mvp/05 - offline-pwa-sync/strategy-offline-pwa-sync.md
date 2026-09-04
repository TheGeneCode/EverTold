# Strategy: Offline PWA & Sync (MVP phase 5)

## Overview

Evertold becomes an installable PWA whose Journaler can read their whole journal and write
entries with no connection, invisibly. The client gains a Dexie mirror + idempotent outbox;
the server gains `POST /api/sync/pull` (cursor + tombstones) and `POST /api/sync/push` (op
ledger keyed on `sync_op.id`), applying every op through the existing `journals/service.py`
so no rule is reimplemented. A `base_rev` mismatch on an entry-body update never merges: the
server keeps the winner and stores the loser as a private draft conflict copy for the
Journaler to resolve. Phased because this is the largest feature in the MVP (~1600 new
production lines across backend service+API, a new client data layer, the journaler UI, and a
service worker) — **each phase is sized to complete in a single `/implement-plan` session, so
a token or time limit loses at most one phase, and every phase boundary leaves the app
green.**

The v1 schema already carries everything this needs — `rev_counter`, `sync_op`,
`SyncMixin.rev`, and `entry.conflict_of_entry_id` all shipped in
[1312f37a0f4b_v1_schema.py](backend/alembic/versions/1312f37a0f4b_v1_schema.py), and
[revision.py](backend/src/evertold/sync/revision.py) already stamps `rev` from a `before_flush`
listener registered on the session factory. **No Alembic migration is required in any phase.**

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Service worker | SvelteKit's native `src/service-worker.ts` + `$service-worker` module | `@vite-pwa/sveltekit`'s docs still route newer Vite APIs through preview builds; the project is on Vite 8 + Svelte 5. SvelteKit's built-in support gives the precache manifest (`build`, `files`, `version`) and auto-registration with zero new build-time deps and no upgrade cliff. Manifest is hand-authored. |
| Client IndexedDB | Dexie 4 | Named in CLAUDE.md's stack. Typed tables, versioned schema upgrades, and a transaction API that makes the outbox's read-modify-write coalescing safe. |
| Client id generation | Hand-rolled UUIDv7 in `sync/ids.ts` | `models/base.py:new_id` documents that phase-5 clients mint compatible ids offline and the server accepts them as-is. ~25 lines of RFC 9562 layout beats a dependency, and it must stay byte-compatible with `uuid6.uuid7()`. |
| Outbox op granularity | Coalesce per `(entity, entity_id, action)` | Autosave fires every ~1.2s. Appending every tick would queue hundreds of full-body ops in a long offline session and let the device conflict with *itself*. One pending `entry.update` per entry, newest payload wins, original `base_rev` retained. |
| Offline boot | Last-known `AuthStatus` persisted in the Dexie `meta` table | `+layout.svelte` currently hard-blocks on `fetchAuthStatus()` and renders `boot-error` on rejection — the shell cannot boot offline at all today. Trusting the persisted flag offline and re-validating (and wiping) on the next online 401 keeps revocation effective the moment the device reconnects. |
| Conflict audience | Journaler only | `visible_entry_filter` has no steward branch by design (ARCHITECTURE §Visibility): a Steward can never read a private entry, and conflict copies are private. Adding a carve-out would punch a hole in the one predicate every read path composes. |
| Tombstone semantics | "drop this id from your mirror" — deleted **or** no longer visible | One `rev`-ordered query over `entry` partitions into visible rows vs tombstones, so the cursor can never skew between two independently-paged lists. Leaks an id in a journal you can already read, never content. |
| Per-op failure status | Adds `rejected` alongside `applied \| duplicate \| conflict` | **Deviation from ARCHITECTURE §Sync, documented in code.** An op that fails permanently (entry trashed, journal not yours) would otherwise poison the outbox and retry forever. `rejected` lets the client drop it. |

## Architecture Overview

```
backend/src/evertold/
  api/
    schemas.py            (+ SyncPullIn/Out, SyncPushIn/Out, SyncOpIn, SyncOpResult, TombstoneOut)
    sync.py               NEW  POST /api/sync/pull, POST /api/sync/push
    __init__.py           (+ include sync_router)
  journals/service.py     (+ entry_id arg on create_entry, + create_conflict_copy)
  sync/
    revision.py           unchanged
    service.py            NEW  pull(), push(), _apply_op(), _conflict_copy()

frontend/src/
  service-worker.ts       NEW  precache app shell, network-first /api, skipWaiting on demand
  app.html                (+ manifest link, theme-color, apple-touch-icon)
  static/
    manifest.webmanifest  NEW
    icons/                NEW  192, 512, 512-maskable, apple-touch-icon-180
  lib/
    sync/
      ids.ts              NEW  uuidv7()
      db.ts               NEW  Dexie schema: entries, outbox, meta
      mirror.ts           NEW  applyPull, mirror reads, wipe
      outbox.ts           NEW  enqueue (coalescing), claim, ack, reject
      api.ts              NEW  syncPull / syncPush wire calls
      engine.ts           NEW  single-flight loop, backoff, online/visibility triggers
      entries.ts          NEW  mirror-first facade replacing direct lib/api/entries reads
      status.ts           NEW  derived chip state
      conflicts.ts        NEW  conflict pair detection + resolution ops
    journaler/
      draftCache.ts       DELETED (phase 3 — superseded by the outbox)
    components/
      EntryEditor.svelte  saveFn enqueues to the outbox instead of PATCHing
      SyncChip.svelte     NEW  "Saved on this device…" -> "Shared ✓"
      ConflictNotice.svelte NEW  non-blocking banner
      SettingsSheet.svelte (+ "Refresh from the server" mirror reset)
      InstallGuide.svelte NEW  iOS/Android/desktop A2HS walkthrough
  routes/
    +layout.svelte        boot gate tolerates offline via persisted auth
    (journaler)/conflicts/[id]/+page.svelte  NEW keep-one / keep-both
    admin/install/+page.svelte               NEW Steward install guide
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| [backend/src/evertold/sync/revision.py](backend/src/evertold/sync/revision.py) | `next_rev`, `stamp_sync_columns` (already on the session factory — the push path gets rev stamping for free), `soft_delete`, `restore` |
| [backend/src/evertold/journals/service.py](backend/src/evertold/journals/service.py) | `create_entry`, `update_entry`, `publish_entry`, `set_visibility`, `trash_entry`, `restore_entry`, and the `NotFoundError` / `ForbiddenError` / `ConflictStateError` / `InvalidShareTargetError` hierarchy — push maps ops onto these, never onto the ORM directly |
| [backend/src/evertold/journals/visibility.py](backend/src/evertold/journals/visibility.py) | `visible_entry_filter(person_id)` composed into the pull query, exactly as list/get do |
| [backend/src/evertold/auth/deps.py](backend/src/evertold/auth/deps.py) | `CurrentPersonDep`; `current.session.id` is the FK `sync_op.device_session_id` needs |
| [backend/src/evertold/main.py](backend/src/evertold/main.py) | `_ERROR_MAP` already maps the service exceptions to statuses — push catches the same types to build `rejected` results |
| [backend/tests/conftest.py](backend/tests/conftest.py) | `client`, `app_db`, `db_session` fixtures; [factories.py](backend/tests/factories.py) `make_entry` |
| [frontend/src/lib/api/client.ts](frontend/src/lib/api/client.ts) | `request()` + `ApiError`; **`ApiError.status === 0` already means "network failed"** — the sync engine's offline signal |
| [frontend/src/lib/journaler/autosave.ts](frontend/src/lib/journaler/autosave.ts) | `createAutosave` unchanged — its docstring already says `saveFn` is injected so phase 5 can swap in the outbox |
| [frontend/src/lib/journaler/storage.ts](frontend/src/lib/journaler/storage.ts) | `safeStorage()` guard pattern for the one localStorage fallback |
| [frontend/e2e/journaler.ts](frontend/e2e/journaler.ts) | `signInAsNewJournaler`, `writeBody`, `openOnlyEntry` |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | offline-pwa-sync-phase-01.md | Server sync endpoints | `/api/sync/pull` + `/api/sync/push` with the op ledger, conflict copies, and full backend tests | — |
| 2 | offline-pwa-sync-phase-02.md | Dexie mirror + outbox | `sync/{ids,db,mirror,outbox}.ts` and the Vitest harness (fake-indexeddb), heavily unit-tested | Phase 1 |
| 3 | offline-pwa-sync-phase-03.md | Sync engine + mirror-first UI | `sync/{api,engine,entries,status}.ts`, offline boot gate, editor writes through the outbox, `draftCache.ts` deleted | Phase 2 |
| 4 | offline-pwa-sync-phase-04.md | PWA shell & install guide | Manifest, icons, `service-worker.ts`, `storage.persist()`, non-interrupting update flow, Steward install page | Phase 3 |
| 5 | offline-pwa-sync-phase-05.md | Conflict UX, mirror reset, e2e | Conflict notice + keep-one/keep-both screen, "Refresh from the server", offline + conflict Playwright specs | Phase 4 |

Each phase is sized to finish in one `/implement-plan` session (≤8 steps, ≤400 new production
lines). Phases 1–3 each end with the app fully green and shippable; phase 3 is the one that
changes user-visible write behaviour.

## Deferred / Out of Scope for v1

- **Viewer-side caching polish** — phase 8 owns viewer reads. Pull is written
  visibility-generic (any signed-in person may call it), but only the Journaler shell mirrors
  in this phase.
- **Steward admin sync** — online-only by design (ARCHITECTURE §Sync offline capability
  matrix). No admin action ever enters the outbox.
- **Prompts, life facts, audiences in the mirror** — phases 6–7. The Dexie schema reserves
  `version(1)` table slots and the pull response is a keyed object so adding an entity is
  additive, but no prompt/fact rows sync yet.
- **Background Sync API / periodic sync** — unsupported on iOS Safari, which is the device
  class this whole design targets. The engine runs in the page on `online` + `visibilitychange`.
- **Attachments/photos** — not in v1 at all.
- **Push-side batching across entities** — ops are entry-only for now.

## End-to-End Verification

After all five phases:

```sh
just check          # lint-api + test-api + lint-web + test-web + test-e2e
```

Then a manual pass on a real device (this is the phase whose whole point is a real phone):

1. `just serve-prod`, open the app on an iPhone over the LAN, Add to Home Screen via the
   Steward guide at `/admin/install`.
2. Launch from the Home Screen icon → standalone (no Safari chrome), shell paints before the
   network settles.
3. Airplane mode → open My Journal → every entry still reads. Write two entries; the chip
   reads "Saved on this device — will share when online". No error dialog anywhere.
4. Force-quit the app, relaunch still offline → both entries are still there.
5. Airplane mode off → chip flips to "Shared ✓"; confirm on the server that each entry exists
   **exactly once** (`sqlite3 data/evertold.db "select count(*) from entry"`).
6. Settings → "Refresh from the server" → mirror wipes and re-pulls from cursor 0; entry count
   is unchanged.
7. Deploy a rebuilt frontend while mid-sentence in the editor → the update never interrupts
   typing; it applies on the next launch.
