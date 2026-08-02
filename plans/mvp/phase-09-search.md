# Phase 9 — Search

## Notes for future plans (from the Viewer Experience phases, as implemented)

- **The Viewer shell already exists — extend it, do not invent a second one.** The route group
  is `src/routes/(viewer)/` with `+layout.svelte` owning the bottom tab bar (`tab-feed`,
  `tab-journal`, `tab-ask`), the journal switcher, and the notification bell. A search tab
  belongs in that same `<nav>`; the Journaler's equivalent is `src/routes/(journaler)/`.
- **Reads are mirror-only, on both sides.** Every Viewer screen renders from Dexie through
  `$lib/sync/entries.ts` (`listAllEntries`, `listEntries`, `getEntry`) and composes in
  `$lib/viewer/feed.ts` / `$lib/viewer/asks.ts` / `$lib/sync/mirror.ts::myAsks`. There is
  deliberately no `/feed` endpoint, because a second read path would re-derive the visibility
  predicate outside the one place it lives. Offline search must follow the same rule.
- **Every server read path composes `visible_entry_filter`** — the sync pull, the asker's
  answer resolution (`prompts.service.list_asks`), and notifications all do. Search joins it
  too; do not add a branch. One gotcha inherited from `notifications/service.py`: the
  predicate's own subqueries reference `Journal` internally, so adding `Journal` to the outer
  `select`'s FROM makes SQLAlchemy auto-correlate them and silently break the
  audience-membership subquery. Resolve journals in a second query instead.
- **Revocation does not tombstone.** Removing somebody from an audience changes no entry's
  `rev`, so an incremental pull revisits nothing and an already-open device keeps stale mirror
  rows until the next cursor-0 re-mirror. Client-side (offline) search inherits that staleness;
  server-side search does not. Say which one produced the results — the status chip already
  planned for offline covers it.
- **e2e helpers to reuse, not re-derive:** `frontend/e2e/viewer.ts` (`aFamily`,
  `signInAsNewViewer`, `publishEntry`, `publishPrivateEntry`, `answerPileQuestion`,
  `askFollowUp`, `journalerEntryId`, `reloadUntil`). `reloadUntil` is the waiting rule for
  every cross-context hand-off: the mirror-backed screens read once per mount, so a pull that
  lands after first render needs a fresh load, never a `waitForTimeout`.
- **A Viewer cannot be given a second journal through any current surface** (`create_viewer`
  makes the grant with the person; reissuing a link copies the payload it already had; there is
  no add-grant endpoint). The journal switcher and the `/ask` journal picker are therefore
  unreachable in e2e, which is why `a11y.spec.ts` does not scan them. If search needs
  cross-journal grouping demonstrated, that gap has to be closed first.

---

Builds on Phase 8. Paste into `/plan-feature`:

---

/plan-feature Implement search per `docs/ARCHITECTURE.md` §Search: any signed-in person can
search every entry they're allowed to see — the canonical use case being a Viewer typing
"Ruth" and finding all permitted entries mentioning her — plus offline search of the
Journaler's own mirror.

Requirements:
- Server search endpoint over the phase-2 FTS5 index (porter stemming), strictly joined
  through the shared visibility predicate; results grouped by journal with highlighted
  snippets, titles, and fuzzy memory dates; drafts and trash searchable only by their owner.
- Names must work reliably: a secondary exact/prefix pass over entry text and life-fact
  names (stemming can mangle names), merged and deduplicated with sensible ranking
  (title/name hits above body hits, recency as tiebreak).
- Search UI in both shells (a tab or prominent icon per UX-PRINCIPLES — big input, roomy
  results): recent-searches convenience, empty/no-results states that suggest trying a
  person's name; tapping a result opens the reading view scrolled-to/highlighting the match.
- Offline: the Journaler's search runs against the Dexie mirror when offline (simple scan +
  highlight at family scale), with the status chip indicating device-only results; Viewers
  offline search their cached entries.
- FTS index integrity: triggers from phase 2 verified under real edit/trash/restore/sync
  flows; a maintenance task rebuilds the index and is run by the restore drill (phase 12).

Tests: unit tests for the ranking/merge logic and highlighter; API truth-table tests
proving search never returns an entry the caller can't read (reuse the phase-2 permission
matrix generator); trash/restore/edit reflected in results; Playwright: Ruth searches
"wedding" and her own name across the phase-8 family fixture, gets only permitted hits;
offline Journaler search returns local results. Out of scope: filters/facets beyond
journal grouping, semantic/AI search (FUTURE-IDEAS).
