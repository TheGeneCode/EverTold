# Phase 7 — Life facts & prompt personalization

Builds on Phase 6. Paste into `/plan-feature`:

---

/plan-feature Implement life facts and the deterministic personalization engine from
`docs/ARCHITECTURE.md` §Prompts pipeline — the feature that turns "What was 1972 like?" into
"What was 1972 like? You were 30 that year, living in Dayton." and expands "a memory of each
sibling" into one prompt per sibling. Pure template logic, no LLM anywhere.

Requirements:
- Life facts CRUD per the schema (person/place/event/freeform kinds, relations, years):
  editable by the Journaler (gentle guided form: "When were you born?", "Who are your
  brothers and sisters?") and by the Steward in admin; Viewers can *suggest* facts the
  Steward/Journaler confirms. Syncs offline like everything else.
- Template engine (pure functions, exhaustively unit-tested): variables `{name}`,
  `{age_in(YEAR)}`, `{year_when_age(N)}`, `{hometown}`, `{spouse}`, `{birth_year}` and
  relation collections with fan-out (`{each sibling}`, `{each child}` …). Missing facts
  degrade gracefully — the prompt renders without the enrichment clause, never with a blank.
- Fan-out: composing a template over a collection previews the N concrete prompts ("This
  will become 4 questions") before queueing; each instance links its source fact and parent
  template; collections update later fan-outs, not already-queued ones.
- Composer upgrades (Journaler/Steward now; the same component serves Viewers in phase 8):
  friendly insert-variable helper ("their age in a year…", "for each of their children…")
  with live preview rendered against the journal's real facts.
- Era-aware reservoir: the phase-6 age-band tags now compute real year ranges from the birth
  year ("When you were a teenager — around 1956–1962 — what music mattered?"); prompts
  requiring absent facts (e.g. needs siblings) are excluded from draws for that journal.
- Rendered text is frozen onto the prompt at queue time (`rendered_text`) so later fact
  edits don't rewrite history; template + facts used are retained for provenance.

Tests: the template engine is a pure-logic gift — hypothesis/property tests for age math
(boundary birthdays, missing months, pre-1900 years), truth-table tests for graceful
degradation per missing fact, fan-out over 0/1/4/12-member collections, idempotent
re-render. Playwright: Steward fills facts → composes a fan-out prompt → preview shows per-
sibling questions → they appear in the pile → answering one leaves siblings' pending.
Out of scope: family-tree visualization, AI-anything (both in FUTURE-IDEAS).
