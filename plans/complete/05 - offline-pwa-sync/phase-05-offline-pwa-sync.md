# Phase 5 — Offline PWA & sync

Builds on Phase 4. Paste into `/plan-feature`:

---

/plan-feature Make Evertold an installable, offline-tolerant PWA implementing the sync
protocol from `docs/ARCHITECTURE.md` §Sync exactly: Dexie mirror + idempotent outbox on the
client, `/api/sync/pull` (cursor + tombstones) and `/api/sync/push` (op ledger) on the
server, conflict copies never destructive merges. The Journaler must be able to read their
whole journal and write entries with no connection, invisibly.

Requirements:
- PWA installability: manifest, icons, Workbox service worker precaching the app shell
  (network-first for the API), update flow that never interrupts writing;
  `navigator.storage.persist()` requested; a Steward-facing "install this on their device"
  guide page (iOS Add-to-Home-Screen walkthrough per RESEARCH §2).
- Server sync endpoints per architecture doc: pull returns visibility-filtered rows with
  `rev > cursor` + tombstones + new cursor; push applies ops transactionally through the
  same service layer as the REST API, records op ids in `sync_op` (replay-safe forever),
  answers per-op applied/duplicate/conflict.
- Client data layer: Dexie mirror of the Journaler's whole journal (entries now; schema
  ready for prompts/facts from phases 6–7); reads served mirror-first everywhere; writes
  enqueue to the outbox and apply optimistically; background sync loop with backoff on
  reconnect/visibility change. The phase-4 local-storage draft belt is replaced by the
  outbox.
- Conflict handling: base_rev mismatch → server stores the loser as a flagged conflict copy
  (private); client surfaces a gentle, non-blocking notice targeted at the Steward/journal
  owner ("Two versions of '⟨title⟩' were saved — keep both? compare?") with a simple
  keep-one/keep-both resolution screen.
- Offline UX per UX-PRINCIPLES: status chip states ("Saved on this device — will share when
  online" → "Shared ✓"); offline never produces an error dialog; app-shell loads instantly
  from cache with the mirror's content.
- Mirror is disposable: a debug/settings action wipes and re-pulls from cursor 0;
  document the iOS storage-eviction rationale in code comments where the design depends on it.

Tests: heavy unit coverage of outbox/mirror logic in Vitest (enqueue→sync→ack, retry after
failure, replay idempotence, cursor advance, tombstone application); backend tests for
push/pull including duplicate ops and conflict-copy creation; Playwright with
`context.setOffline(true)`: write two entries offline → reload offline (still there) → go
online → both on server exactly once; conflict scenario end-to-end producing a conflict
copy and resolving keep-both. Out of scope: viewer-side caching polish (phase 8 handles
viewer reads), any sync of Steward admin actions (online-only by design).
