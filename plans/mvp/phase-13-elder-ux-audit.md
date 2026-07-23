# Phase 13 — Elder-UX audit & polish

Builds on Phases 8+ (run last, before wider family rollout). Paste into `/plan-feature`:

---

/plan-feature Audit the entire app against `docs/UX-PRINCIPLES.md` rule by rule, fix what
fails, and polish the seams. This phase produces both fixes and a written audit record; the
bar is a real 80-year-old succeeding unassisted, not a developer squinting sympathetically.

Requirements:
- Rule-by-rule audit: walk all 22 UX-PRINCIPLES rules across every elder-facing screen
  (Journaler and Viewer shells, claim landings, editor, prompts, search, reading views);
  record pass/fail per screen in `docs/UX-AUDIT.md` with fixes applied for every fail.
  Type scale, touch targets, tab bar, one-primary-action, autosave, no-expiry — verified,
  not assumed.
- Device matrix, real hardware where possible, emulated otherwise: iPhone Safari
  (installed-PWA mode — storage persistence, keyboard, safe areas), Android Chrome
  (installed), iPad, small-laptop browser, and a 200%-OS-font-scale pass on each. Findings
  fixed or ticketed with severity.
- Accessibility formalization: axe-core clean on every route (now failing CI on serious
  violations); manual screen-reader pass (VoiceOver + one of NVDA/TalkBack) through the
  core loops: claim → answer today's question; feed → read → ask follow-up. Focus order,
  landmarks, labels, reduced-motion verified.
- Copy audit: every elder-facing string reviewed against the plain-warm-language rules (no
  jargon, questions not prompts, kind errors, loud saves); centralized strings module
  confirmed complete (no hardcoded copy hiding in components).
- Onboarding friction drill, timed and scripted: fresh instance → Steward bootstrap →
  create Journaler + 2 Viewers → all three claim on separate devices → Grandma answers her
  first question. Target: <10 minutes Steward effort, ≤3 elder taps from app-open to
  writing; the drill script joins the repo for regression use.
- Empty/edge states: brand-new journal, 500-entry journal, no-prompts pile, offline
  first-launch, revoked-device landing, expired-link page — each intentional and kind.
- Performance sanity on modest hardware: cold app-shell load from cache, mirror hydration,
  and search each feel instant on a mid-range Android profile; fix egregious offenders only
  (this is polish, not an optimization project).

Tests: the audit's teeth are automated where possible — axe-core CI gate, Playwright
projects extended with the 200%-font-scale and installed-PWA scenarios, the onboarding
drill as a runnable script with timing assertions relaxed to smoke thresholds. Manual
findings land as fixes with regression tests where feasible. Out of scope: new features of
any kind — scope creep discovered here goes to `docs/FUTURE-IDEAS.md`.
