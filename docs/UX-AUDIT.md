# Elder-UX audit (MVP phase 13)

Audited against `docs/UX-PRINCIPLES.md` — 22 binding rules — across every screen in the app.
Rules that a machine can check are checked by a test; the test is named in the Evidence
column. Rules that need a human are ticked by the scripted procedures in
`plans/elder-ux-audit/`, and the person and date who ran them are recorded here.

Status vocabulary: **PASS** (evidence exists), **FAIL → fixed** (finding, with the commit or
file that closed it), **N/A** (rule does not apply to that screen), **MANUAL** (checked by a
human, with runner and date).

## Deviations from the phase brief

- **iOS is emulated, not real.** No iPhone or iPad hardware is available. The iPhone and iPad
  rows below are Playwright WebKit (`mobile-iphone`, `iphone-200pct`, `ipad`) plus Chrome
  DevTools device emulation. Installed-PWA behaviour on iOS — Home-Screen launch, storage
  persistence, safe areas, keyboard — is therefore **unverified on real hardware** and is the
  single largest gap in this audit.
- **No VoiceOver pass.** Screen-reader verification is TalkBack (real Android) + NVDA
  (Windows). VoiceOver requires Apple hardware that is not available.
- **Phase 1 already has mechanical coverage for six rules** (§1, §4, §5's narrow form, §6, §7,
  §8), landed in `frontend/e2e/ux-rules.spec.ts` and `frontend/e2e/a11y.spec.ts`. Their rows
  below still read TODO rather than PASS: this table's status is a deliberate certification
  pass, not a byproduct of scaffolding the harness, and phases 2–6 are what actually walk the
  table and flip rows once each has been reviewed. `ux-rules.spec.ts` passing green is
  necessary evidence for those rows, not sufficient evidence on its own.
- **One real finding surfaced and was fixed in this phase**: the Journaler home screen
  (`/home`) carried two full-width, black, primary-styled calls to action — `todays-question-
  answer` and `home-write` — which is a direct §7 violation ("one primary action per screen").
  Fixed by demoting `home-write` to a plain underlined secondary link; its `data-testid` and
  destination are unchanged, so the existing functional specs that click it
  (`journaler-publish.spec.ts`, `journaler-trash.spec.ts`, `journaler-write.spec.ts`) still
  pass. See the Findings table below.

## Rule-by-rule

| # | Rule | Status | Evidence | Notes |
|---|---|---|---|---|
| 1 | Base body 18–20px, line-height ≥1.5, XL toggle, respects OS/system font scaling | TODO | | |
| 2 | Contrast meets WCAG AA everywhere; AAA for body text where feasible; never gray-on-gray hint text | TODO | | |
| 3 | No text over images, no thin font weights, no all-caps body copy | TODO | | |
| 4 | Touch targets ≥48px; primary actions ≥56px and full-width on phones; generous spacing between adjacent tappables | TODO | | |
| 5 | No hover-only affordances, no long-press-only actions, no drag-and-drop, no double-tap semantics | TODO | | |
| 6 | Scrolling is vertical only; no carousels or swipe-to-act on elder-facing screens | TODO | | |
| 7 | One primary action per screen | TODO | | |
| 8 | Persistent bottom tab bar; never hamburger menus for primary navigation; labels are words, not icons alone | TODO | | |
| 9 | Plain, warm language; no jargon in elder-facing copy | TODO | | |
| 10 | Consistent placement; no layout that reflows controls between visits | TODO | | |
| 11 | Autosave everything; no unsaved-changes modal may exist | TODO | | |
| 12 | Undo instead of confirm where possible; delete = trash (30-day restore), never beside Save | TODO | | |
| 13 | Loud, warm success feedback; quiet failure handling, never an error dialog | TODO | | |
| 14 | Error copy is kind, plain, actionable, and always offers a way out (configurable "Need help? Call ⟨Steward⟩") | TODO | | |
| 15 | No session expiry on elder devices — no re-login, no timeout screens, no password prompts after claim | TODO | | |
| 16 | Elder onboarding after claim-link tap is ≤2 screens before they can write | TODO | | |
| 17 | Answering the daily question is tap → big question → big text box → Save, with zero required decisions | TODO | | |
| 18 | Empty states teach: a journal with no entries shows the first question, not a blank list | TODO | | |
| 19 | Every list is forgiving of size: 0 items, 1 item, 500 items all look intentional | TODO | | |
| 20 | Full keyboard operability; visible focus rings; semantic landmarks/headings; labels on every input; `prefers-reduced-motion` respected | TODO | | |
| 21 | Playwright runs an axe-core pass on core screens; regressions fail the gate | TODO | | |
| 22 | Viewer screens follow the same rules; the Steward admin area may be denser but inherits type/contrast rules | TODO | | |

## Screen-by-screen

| Screen | Path | Persona | Type & motor | Cognitive | Trust | A11y | Notes |
|---|---|---|---|---|---|---|---|
| root | `/` | public | TODO | TODO | TODO | TODO | |
| setup | `/setup` | public | TODO | TODO | TODO | TODO | |
| login | `/login` | public | TODO | TODO | TODO | TODO | |
| join | `/join` | public | TODO | TODO | TODO | TODO | |
| needs-link | `/needs-link` | public | TODO | TODO | TODO | TODO | |
| unsubscribe | `/unsubscribe` | public | TODO | TODO | TODO | TODO | |
| journaler-home | `/home` | journaler | TODO | TODO | TODO | TODO | |
| journaler-write | `/write` | journaler | TODO | TODO | TODO | TODO | |
| journaler-questions | `/questions` | journaler | TODO | TODO | TODO | TODO | |
| journaler-journal | `/journal` | journaler | TODO | TODO | TODO | TODO | |
| journaler-find | `/find` | journaler | TODO | TODO | TODO | TODO | |
| journaler-about | `/about` | journaler | TODO | TODO | TODO | TODO | |
| journaler-export | `/export` | journaler | TODO | TODO | TODO | TODO | |
| journaler-entry | `/entries/[id]` | journaler | TODO | TODO | TODO | TODO | |
| journaler-entry-edit | `/entries/[id]/edit` | journaler | TODO | TODO | TODO | TODO | |
| journaler-conflict | `/conflicts/[id]` | journaler | TODO | TODO | TODO | TODO | |
| viewer-feed | `/feed` | viewer | TODO | TODO | TODO | TODO | |
| viewer-ask | `/ask` | viewer | TODO | TODO | TODO | TODO | |
| viewer-search | `/search` | viewer | TODO | TODO | TODO | TODO | |
| viewer-journal | `/journals/[id]` | viewer | TODO | TODO | TODO | TODO | |
| viewer-read | `/read/[id]` | viewer | TODO | TODO | TODO | TODO | |
| admin-people | `/admin` | steward | TODO | TODO | TODO | TODO | |
| admin-audiences | `/admin/audiences` | steward | TODO | TODO | TODO | TODO | |
| admin-backups | `/admin/backups` | steward | TODO | TODO | TODO | TODO | |
| admin-email | `/admin/email` | steward | TODO | TODO | TODO | TODO | |
| admin-import | `/admin/import` | steward | TODO | TODO | TODO | TODO | |
| admin-install | `/admin/install` | steward | TODO | TODO | TODO | TODO | |
| admin-person | `/admin/people/[id]` | steward | TODO | TODO | TODO | TODO | |
| admin-facts | `/admin/journals/[id]/facts` | steward | TODO | TODO | TODO | TODO | |
| admin-prompts | `/admin/journals/[id]/prompts` | steward | TODO | TODO | TODO | TODO | |
| admin-export | `/admin/journals/[id]/export` | steward | TODO | TODO | TODO | TODO | |

## Device matrix

| Profile | How | Status | Runner / date | Findings |
|---|---|---|---|---|
| iPhone Safari (installed PWA) | emulated — see Deviations | TODO | | |
| Android Chrome (installed PWA) | **real hardware** | | Gene 8/13/26 | app opens, but is treated the same as if opening a URL link. Installing provides a shortcut with a custom icon, but does not hide browser controls such as the Home button or other tabs. |
| iPad | emulated | | Gene 8/13/26 | no problems apparent |
| iPhone 14 | emulated | | Gene 8/13/26 | no problems apparent |
| Small laptop (1366×768) | `laptop-small` project | TODO | | |
| 200% OS font scale - android | **real hardware** | | Gene 8/13/26 | 4th 'My Journal' bottom button inaccessible at that scale. Pixel 9 is the test device. also noted in ##Findings
| 200% OS font scale — phone | `iphone-200pct` / `android-pixel-200pct` + real Android | TODO | | |

## Findings

| # | Severity | Screen | Rule | Finding | Resolution |
|---|---|---|---|---|---|
| 1 | serious | journaler-home | §7 | Two full-width, black, primary-styled buttons on one screen (today's-question "Answer it" and a standing "Write something" link) | Fixed: `home-write` restyled to a plain underlined secondary link, same testid/destination — see `frontend/src/routes/(journaler)/home/+page.svelte` |
| 2 | blocker | journaler-home | §8 | Manual Validation C15 in `plans\elder-ux-audit\elder-ux-audit-phase-01.md` fails. with Display size and Font size maxed, the 4th My Journal button is hidden, and unavailable as scrolling doesn't seem to work. |
| 3 | polish | journaler-home | §8 | Manual Validation D22 in `plans\elder-ux-audit\elder-ux-audit-phase-01.md` fails. When opening from a downloaded and installed home button icon, the app opens, but there is an address bar, a home button, and the other tabs count icon. Same behavior with Brave and Chrome. |

Severity: **blocker** (an elder cannot complete a core task), **serious** (they can, but with
avoidable difficulty), **polish** (cosmetic). Blockers and serious are fixed in phase 13;
polish may be ticketed to `docs/FUTURE-IDEAS.md` with a reason.

## Sign-off

Filled in by phase 6.
