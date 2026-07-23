# Phase 6 — Prompt system

Builds on Phase 4 (and syncs via Phase 5's layer). Paste into `/plan-feature`:

---

/plan-feature Implement the prompt engine — the product's heart, per `docs/ARCHITECTURE.md`
§Prompts pipeline: a seeded Reservoir of curated questions, a per-journal Pile where custom
prompts float above reservoir ones, a cadence that surfaces "Today's question", and the
prompt→entry link that turns questions into memories. (Personalization variables and
fan-out arrive in phase 7 — design template_text/rendered_text to accommodate them now.)

Requirements:
- Seed data: author ~200 reservoir prompts as a reviewed fixture file — warm, concrete,
  era-taggable questions across categories (childhood, family, love & marriage, work,
  places, historical moments, food & traditions, hard times, joys, wisdom); each with
  category and optional age-band tags, ready for phase 7's era math. Write them well — this
  is product content, not filler.
- Pile mechanics: custom prompts (authored by Viewers in phase 8, and by the
  Journaler/Steward now via a simple composer) always outrank reservoir draws; explicit
  ordering within custom; reservoir draws avoid repeats (track offered/answered/skipped per
  journal) and rotate categories.
- Cadence per journal (off / daily / every N days / weekly, journal timezone, APScheduler):
  at each tick, ensure a current "Today's question" is offered; on-demand "Give me a
  question" and "A different question, please" (shuffle) always work and count as offers.
  No emails yet (phase 11) — surfacing is in-app.
- Journaler Home becomes real: today's question big and centered → "Answer it" opens the
  phase-4 editor pre-linked (answered_prompt_id, prompt text shown as the entry's heading
  context); Skip and "Save for later" (snooze) are visible but secondary; answering marks
  the prompt answered and links the entry.
- Pile management screens: Journaler-facing "My questions" (simple: what's waiting, from
  whom); Steward/admin view with full state (pile/offered/answered/skipped/snoozed,
  reorder, retire).
- Everything prompt-related syncs through the phase-5 layer so answering works offline
  (pile mirrored; answers queue).

Tests: unit-test pile ordering (custom-over-reservoir, no-repeat rotation), cadence
scheduling math across timezones and DST, snooze/skip state transitions, and offline
answer→sync linking; Playwright: the full loop — cadence offers a question, Journaler
answers, entry lands linked, next question differs; seed-file lint (no duplicate ids,
categories valid). Out of scope: viewer-authored prompts UI (phase 8), personalization
variables and fan-out (phase 7), email nudges (phase 11).
