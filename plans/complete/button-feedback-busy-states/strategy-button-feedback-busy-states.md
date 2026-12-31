# Strategy: Button feedback and busy states

**Verify:** `just check-fast`
**Queue:** not fit (hover, press and spinner styling are visual; lint and unit tests stay green when the CSS is wrong); run each phase with /implement-plan

## Overview

Controls in Evertold give almost no feedback today. There is not one `hover:` or `active:` style in
the frontend, Tailwind v4 leaves `<button>` with the arrow cursor, and Tailwind's reset makes the
phone tap highlight transparent. Work in flight is shown unevenly: about 22 buttons change their
words, about 20 only grey out, and about 7 that wait on the network show nothing.

End state: every clickable control shows a pointer and a tint under a mouse, every control responds to
a press on any device, and every control that starts slow work says so in words with a small spinner.
The work is phased for session size: the global rules first, then the screens elders and Viewers use,
then the public and Steward pages plus the guard test that keeps the convention in place.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Hover/press styling | Global rules in `frontend/src/routes/layout.css`, not `hover:` classes on each control | About 120 buttons and 25 box-shaped links share no component. Same reasoning as the global `:focus-visible` ring: a cue each control must opt into is one the next control forgets. |
| How the tint is painted | `box-shadow: inset 0 0 0 100vmax color-mix(in srgb, currentColor N%, transparent)` | One rule darkens white buttons and lightens black ones. **Not** `background-image`: `e2e/ux-rules.spec.ts` (`assertTypeHygiene`) fails any text element with one, and the mouse rests on a control after every click. No component uses `shadow-*` or `ring-*`, so nothing is overridden. |
| Tint strength | 8% hover, 14% press | Computed on the red "remove" buttons (red-700 on red-50), the lowest-contrast control: 5.1:1 at 8%, about 4.5:1 at 14%, 4.2:1 (below AA) at 18%. All other controls stay above 5.7:1. |
| Transitions | None | Feedback should be instant, and there is nothing to reduce under `prefers-reduced-motion`. |
| Hover on touch devices | Hover rules sit inside `@media (hover: hover)` | Stops a tapped button staying tinted on a phone. |
| Press on touch devices | `:active` plus a visible `-webkit-tap-highlight-color` | iOS Safari needs a touch listener before `:active` works, and `e2e/ux-rules.spec.ts` bans `touchstart` listeners (§6). The native tap highlight needs no script. |
| Busy marker | `data-busy` attribute, spinner drawn by CSS `::before` | Same shape as the existing `data-primary`. **Not** `aria-busy`: assistive tech may hold back a busy element's content, which would hide the "Saving…" text. **Not** a `<BusyButton>` component: the buttons have dozens of class sets and would all need rewriting. |
| Reduced motion | No spinner at all; the words carry the message | `e2e/a11y.spec.ts` allows no named animation under `reduce`, and a frozen ring looks broken. So **every busy control must change its words**, never only gain a spinner. |
| Spinner timing | Hidden for the first 200 ms | Quick local saves do not flash a spinner. |
| Mirror-first actions | Unchanged | Reactions, trash, restore, asking and withdrawing a question write to IndexedDB and finish at once. |

## Architecture Overview

```
frontend/src/routes/layout.css              hover, press, tap highlight, [data-busy] spinner   (P1)
frontend/src/lib/strings.ts                 new `busy` group                                   (P1)
frontend/src/routes/+layout.svelte          "Loading…" when boot is slow, not a blank page     (P1)
frontend/src/routes/login/+page.svelte      first adopter                                      (P1)
frontend/e2e/button-feedback.spec.ts        new                                                (P1)
frontend/src/lib/attachments/action.svelte.ts   which action is running                        (P2)
frontend/src/lib/components/*.svelte        journaler and viewer controls                      (P2)
frontend/src/routes/**/+page.svelte         loading lines, public pages, Steward pages         (P2, P3)
frontend/src/lib/busyFeedback.test.ts       new source guard                                   (P3)
docs/UX-PRINCIPLES.md, docs/UX-AUDIT.md, docs/DEVELOPMENT.md, CHANGELOG.md                     (P3)
```

### The `data-busy` contract (used by every phase)

- On a button: `data-busy={flag ? '' : undefined}`, and the label switches to an "…ing" string.
- On a status line: a bare `data-busy` attribute, e.g. `<p data-busy>{strings.errors.loading}</p>`.
- Only the control that was pressed is busy. Neighbours blocked meanwhile stay `disabled` with no marker.
- Existing `disabled` conditions stay as they are.

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `frontend/src/lib/components/PromptComposer.svelte` | `data-primary={primary ? '' : undefined}` is the attribute pattern to copy |
| `frontend/src/routes/admin/audiences/+page.svelte` | Keyed `busy = $state('')`: one string says which control is working |
| `frontend/src/lib/attachments/action.svelte.ts` | `AttachmentAction`, shared by the photo and recording controls |
| `frontend/src/lib/strings.hardcoded.test.ts` | Model for a test that reads `.svelte` sources |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `button-feedback-busy-states-phase-01.md` | Global feedback rules | Hover, press and spinner CSS live everywhere; login and slow boot show progress; e2e spec | none |
| 2 | `button-feedback-busy-states-phase-02.md` | Journaler and Viewer screens | Every slow control on elder-facing screens names what it is doing | 1 |
| 3 | `button-feedback-busy-states-phase-03.md` | Public and Steward pages, guard, docs | The rest converted, a source guard, docs updated | 1, 2 |

Phase 1 is deployable alone and already delivers the hover and press part of the request.

## Deferred / Out of Scope for v1

- A busy line inside the "choose who" dialog and beside Steward autosave checkboxes. They disable or
  save within a moment, and a line that comes and goes would move the controls around it (§10).
- Any use of hover to reveal something. UX-PRINCIPLES §5 forbids it; hover here only decorates.
- High-contrast (`forced-colors`) hover styling. The browser drops box shadows in that mode, and focus
  rings, borders and the pointer cursor still work.

## End-to-End Verification

1. `just check-fast`, `just check-e2e-smoke e2e/button-feedback.spec.ts`, then `just test-matrix-fast`.
2. By hand on a PC: move the mouse over Home, My Journal, Settings and `/admin`. Every button, card,
   tab and checkbox row shows a pointer and a tint. Holding the mouse down darkens it further.
3. By hand on a phone: tapping a button flashes it, and no tint remains after the finger lifts.
4. By hand with browser network throttling at "Slow 3G": on Home, "different question" shows a spinner
   and new words until the next question arrives.
