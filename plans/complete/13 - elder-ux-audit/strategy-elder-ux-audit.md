# Strategy: Elder-UX audit & polish (MVP phase 13)

## Overview

Phase 13 audits the whole app against every rule in `docs/UX-PRINCIPLES.md`, fixes what
fails, and leaves a written record behind. Twelve phases of build have produced 31 routes,
a centralized strings module, an axe sweep over ~24 screen states, and elder-first design
tokens — so this phase is *verification plus polish*, not construction. The bar is a real
80-year-old succeeding unassisted.

It is phased because the surface is wide (31 routes × 22 rules × 5 device profiles) and the
work splits cleanly along the audit's own axes: mechanical rules, accessibility, copy, edge
states, onboarding, performance. **Each phase is sized to complete in a single
`/implement-plan` session**, so a token/time-limit kill loses at most one phase. This mirrors
how phase 12 (`plans/complete/12 - ops-backups-deploy/`) was run.

`docs/UX-AUDIT.md` is the spine: phase 1 creates it as a matrix of every rule against every
screen, and every later phase fills in its own rows with pass/fail plus the fix that closed
each fail. Phase 6 signs it off.

**Scope guard, restated from the phase brief:** no new features. Anything discovered here
that is a feature goes to `docs/FUTURE-IDEAS.md`, not into a plan.

## Decisions made during planning

| Concern | Choice | Why |
|---|---|---|
| "axe-core CI gate" | Stays inside `just check` → `test-e2e`. **No `.github/workflows/`.** | Repo has run 12 phases with `just check` as the single gate; the app is a single-family self-hosted instance with no PR flow. Confirmed with the user. |
| Device-matrix project scope | New Playwright projects run **only** `ux-rules.spec.ts` + `a11y.spec.ts` via `testMatch`. Full functional suite stays on `desktop-chromium` + `mobile-iphone`. | Running ~25 specs × 6 projects would put `just check` into tens of minutes and get the gate switched off. Confirmed with the user. |
| Real hardware available | **Android phone only.** iPhone/iPad rows are emulated (Playwright WebKit + Chrome DevTools). | User confirmed. Recorded as a stated deviation in `docs/UX-AUDIT.md` rather than a silent gap — an emulated iOS pass is weaker evidence and the record must say so. |
| Screen-reader pass | **TalkBack** on the real Android + **NVDA** on the Windows dev box. VoiceOver is out of reach (no Mac, no iPhone). | The phase brief asks for "VoiceOver + one of NVDA/TalkBack"; without Apple hardware the honest substitution is both available readers. Deviation recorded in the audit doc. |
| 200%-font-scale emulation | A Playwright **fixture option** (`fontScale`, declared via `test.extend`) that sets `document.documentElement.style.fontSize` in an init script. | Playwright has no OS-font-scale knob. `layout.css` sets `html { font-size: 100% }` and the entire scale is rem-based, so moving the root font size is exactly what an OS scale does. The real-OS pass still happens manually on the Android. |
| Where perf thresholds live | Playwright with CDP CPU/network throttling, thresholds set as **smoke** bounds (generous), not budgets. | The brief says "polish, not an optimization project". A tight budget on a shared-worker CI box produces flakes, which is how perf gates die. |

## Architecture overview

```
docs/
  UX-AUDIT.md                      NEW  the audit record (phase 1 creates, 2–6 fill, 6 signs off)
  UX-PRINCIPLES.md                        unchanged — the rules being audited
  FUTURE-IDEAS.md                         scope-creep sink

frontend/
  playwright.config.ts             MOD  + fontScale option, + 4 device-matrix projects
  e2e/
    fixtures.ts                    NEW  test.extend: fontScale option + applied init script
    ux-rules.spec.ts               NEW  mechanical UX-PRINCIPLES rules, all projects
    a11y.spec.ts                   MOD  + the 15 uncovered routes, + reduced-motion/landmark guards
    edge-states.spec.ts            NEW  the six empty/edge states
    onboarding-drill.spec.ts       NEW  timed, scripted first-run drill
    perf.spec.ts                   NEW  throttled cold-shell / hydrate / search smoke
    screens.ts                     NEW  the single route inventory both sweeps iterate
  src/
    lib/strings.ts                 MOD  copy fixes from the phase-3 review
    lib/strings.copy.test.ts       NEW  plain-language rules asserted on the strings module
    lib/components/*.svelte        MOD  fixes only, as findings land
    routes/**                      MOD  fixes only, as findings land
    routes/layout.css              MOD  focus-visible ring + reduced-motion belt-and-braces

backend/
  src/evertold/demo_seed/bulk.py         reused as-is for the 500-entry state

justfile                           MOD  + test-matrix, + drill, + audit rows in `check`
```

## Infrastructure to reuse

| Source | What to reuse |
|---|---|
| `frontend/e2e/steward.ts` | `signInAsSteward`, `createJournaler`, `createViewerLink`, `uniqueName`, `STEWARD_NAME`/`STEWARD_PASSWORD` |
| `frontend/e2e/journaler.ts` | `signInAsNewJournaler`, `claimJournalerOn`, `warmShell`, `writeBody`, `writeOffline`, `openOnlyEntry`, `JournalerSession` |
| `frontend/e2e/viewer.ts` | `aFamily`, `signInAsNewViewer`, `claimViewerOn`, `publishEntry`, `answerPileQuestion`, `reloadUntil`, `askFollowUp` |
| `frontend/e2e/a11y.spec.ts` | the `scan(page)` helper and its serious/critical filter — extract to `fixtures.ts`, don't re-declare |
| `frontend/e2e/global-setup.ts` | one-time Steward bootstrap; the drill spec needs a *fresh* instance and must opt out (see phase 5) |
| `frontend/src/routes/layout.css` | `--spacing-touch` (48px) / `--spacing-touch-lg` (56px) / rem type scale already defined |
| `frontend/src/lib/journaler/prefs.ts` | `readTextSize` / `writeTextSize` / `applyTextSize` — the XL toggle under §1 |
| `backend/src/evertold/demo_seed/bulk.py` | deterministic bulk entries (`BULK_SEED = 1979`) for the 500-entry list state |
| `frontend/e2e/pwa.spec.ts` | manifest/service-worker assertion patterns for the installed-PWA rows |

## Phase breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `elder-ux-audit-phase-01.md` | Audit spine & device-matrix harness | `docs/UX-AUDIT.md` matrix + 4 new Playwright projects + `ux-rules.spec.ts` asserting the mechanical rules everywhere | — |
| 2 | `elder-ux-audit-phase-02.md` | Accessibility formalization | axe on all 31 routes, reduced-motion/landmark/focus guards, violations fixed | Phase 1 |
| 3 | `elder-ux-audit-phase-03.md` | Copy audit & strings guard | plain-language review of `strings.ts`, hardcoded-copy guard test, copy fixes | Phase 1 |
| 4 | `elder-ux-audit-phase-04.md` | Empty & edge states | the six named states each intentional and kind, with regression tests | Phase 1 |
| 5 | `elder-ux-audit-phase-05.md` | Onboarding friction drill | runnable timed drill script + `just drill-onboarding`, ≤3-tap assertion | Phase 1 |
| 6 | `elder-ux-audit-phase-06.md` | Performance sanity & sign-off | throttled smoke checks, egregious fixes, `docs/UX-AUDIT.md` completed and signed off | Phases 1–5 |

Each phase is ≤8 steps and ≤400 new production lines. Phases 2–5 are independent of each
other and depend only on phase 1's harness — if a run dies, restart at that phase alone.

## Deferred / out of scope for v1

- **Any new feature.** Findings that are features go to `docs/FUTURE-IDEAS.md` with a
  one-line reason; they do not become steps.
- **GitHub Actions CI.** `just check` is the gate (decision above).
- **VoiceOver / macOS Safari.** No hardware. Recorded as a gap, not silently skipped.
- **A performance budget.** Smoke thresholds only; a real budget with regression tracking is
  a project of its own.
- **Visual-regression snapshots.** Playwright screenshot diffing across 6 projects is a
  maintenance burden that outweighs its value on a single-family app.
- **Automated contrast measurement beyond axe.** axe's `color-contrast` rule at
  serious/critical is the gate; AAA-for-body (§1) is a manual spot check.

## End-to-end verification (after all six phases)

```bash
just lint-web          # prettier + eslint + svelte-check, 0 warnings
just test-web          # vitest units, incl. the new strings copy guard
just test-e2e          # desktop + iphone functional suite
just test-matrix       # ux-rules + a11y across ipad / android / laptop / 200%-font
just drill-onboarding  # the timed first-run drill against a scratch instance
just lint-api && just test-api
```

Then confirm `docs/UX-AUDIT.md` has **no `FAIL` row without a linked fix** and **no `TODO`
cell**, and that its "Deviations" section names the emulated-iOS and no-VoiceOver gaps.

The manual half of the gate — the real-Android pass, the TalkBack and NVDA runs, and the
human read of the copy — is scripted step-by-step inside phases 1, 2, 3 and 6 under their
**Manual validation** sections. Those steps are the deliverable's other half; the audit is not
signed off until they are ticked.
