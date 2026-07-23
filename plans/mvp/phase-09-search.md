# Phase 9 — Search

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
