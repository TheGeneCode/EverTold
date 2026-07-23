# Phase 4 — Journaler writing experience

Builds on Phase 3. Paste into `/plan-feature`:

---

/plan-feature Build the Journaler-facing app: the elder-first shell and the write/read loop.
`docs/UX-PRINCIPLES.md` is binding — big type, ≥48px targets, bottom tab bar, one primary
action per screen, autosave everywhere. This is the screen set an 80-year-old lives in;
every choice optimizes for them, not for feature density.

Requirements:
- App shell for the Journaler role: bottom tab bar Home / Write / My Journal; XL-text
  toggle in a simple settings sheet; the "Need help? Call ⟨Steward⟩" footer (steward phone
  configurable by the Steward in admin).
- Home: shows today's question placeholder (real prompts arrive in phase 6 — design the slot
  now) and one big "Write something" action.
- Editor: a large plain-text writing surface (paragraphs only, no formatting toolbar),
  optional title, **autosave** on pause/blur/navigate to the server draft (a local-storage
  belt-and-suspenders copy until phase 5's outbox replaces it); no unsaved-changes modal can
  exist. Word-friendly mobile behavior (font-size ≥16px to prevent iOS zoom, sensible
  keyboard handling).
- Memory date picker embodying the fuzzy model (exact | year | range | era | unknown) with
  era shortcuts ("Childhood", "Teens", "Married years" — computed from birth year when life
  facts exist, plain decades otherwise). Defaults to unknown; never blocks saving.
- Publish flow: "Save" publishes to the standing audience with loud, warm confirmation
  ("Saved. Your family can read this."); a single visible override control switches this
  entry to Private (or, one level deeper, a custom audience/person picker — Steward-grade
  UI allowed there).
- My Journal: reverse-chronological list with clear Draft/Private badges, open-to-read
  view, edit, and trash (restorable; trash lives in settings, never beside Save).

Tests: Vitest for autosave debounce/flush logic and the era-computation helper; API tests
for draft→publish transitions; Playwright (desktop + mobile projects): write→autosave→
reload→content-intact, publish→appears-in-My-Journal, override-to-private, trash→restore;
axe-core pass on all new screens with zero serious violations. Out of scope: prompts,
offline outbox, viewer screens.
