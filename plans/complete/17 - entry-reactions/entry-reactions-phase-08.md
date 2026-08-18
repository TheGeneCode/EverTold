# Plan: Reactions — Phase 8: Everyone sees the reactions

## Notes for future plans

- **`reactionSentences` moves in this phase**, from `frontend/src/lib/journaler/reactionSentences.ts`
  to `frontend/src/lib/reactions/sentences.ts`, because it stops being a Journaler-only module the
  moment a `(viewer)` route imports it. Any later plan that references the old path (phase 7's own
  "Notes for future plans" already did, and has been corrected in place) means the new one.
- **The reaction bar's pressed state is carried by two channels on purpose** — the button's own
  styling *and* the "You sent a heart ❤️" line in the sentence list directly above it. If a future
  redesign moves the sentence list away from the bar, the bar needs a second non-colour cue of its
  own; do not leave the styling as the only signal that a tap registered. That was the original bug.
- **The Journaler still cannot react to their own entry**, and this phase deliberately does not
  change it (`reactions/service.py` refuses the journal's own writer; strategy doc, "Who may react").
  "Everyone can see" and "everyone can react" are separate rules here, and only the first was
  widened. A Journaler who *also* holds a grant on somebody else's journal could always react there.
- **Reactor display names reach every reader already** — `GET /entries/{id}/reactions` returns
  `person_display_name` "for anyone who may read that memory", and `sync/service.py::pull` mirrors
  every reaction on every visible entry to every reader (both shipped in phases 2–3). This phase
  renders what already arrives; it adds no field to any wire format. If a family ever wants reactors
  anonymised to each other, that is a server decision in `pull`, not a display filter here.

## Phase Context

Phase 8 of 8, added after the phase-6 manual run. Two findings, one a defect and one a gap, both
resolved by the same piece of work:

1. **A Viewer who taps an emoji is shown nothing.** `ReactionBar.svelte` computes `pressed` and
   spends it on `aria-pressed` and the accessible name — correct for a screen reader, invisible to
   everyone else, because the button's `class` is a constant string. The "More…" palette does not
   compute `pressed` at all, and an emoji sent through the free-entry field is represented nowhere
   on screen once the field clears. A control that does not admit it was tapped gets tapped again,
   which is exactly the toggle-at-random behaviour the manual run hit.
2. **Only the Journaler is shown the reactions.** Phase 6 built the sentences for the one person the
   feature exists for and stopped there, so a Viewer cannot see that four other people already sent
   a heart — the ordinary social fact that makes a reaction worth leaving.

Both are frontend-only. The server has shipped everything needed since phase 3 (see the fourth note
above), so nothing here touches `backend/`.

Run after `entry-reactions-phase-06.md`. Independent of phase 7, which is backend export/import and
shares no file with this — either order. Strategy index:
`plans/entry-reactions/strategy-entry-reactions.md`. Sized for one `/implement-plan` session; if a
limit interrupts the run, just re-run `/implement-plan` — it resumes from its checkpoint.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The module that moves and widens | `frontend/src/lib/journaler/reactionSentences.ts` (phase 6) |
| The component that gains two props | `frontend/src/lib/components/ReactionSentences.svelte` (phase 6) |
| The bar with the missing visual state | `frontend/src/lib/components/ReactionBar.svelte` (phase 5) |
| Where the bar already mounts, and the `canAsk` gate to split | `frontend/src/routes/(viewer)/read/[id]/+page.svelte` |
| Which live emoji are this person's | `frontend/src/lib/sync/reactions.ts` (`myEmoji`) |
| Every live reaction on one memory, any author | `frontend/src/lib/sync/reactions.ts` (`listEntryReactions`) |
| The out-of-order-response guard both components already use | `ReactionBar.svelte`'s `refreshToken` |
| Copy block to extend in place | `frontend/src/lib/strings.ts` (`reactions:`, line ~421) |
| Home's consumer of `HOME_LIMIT` and `reactionSentences` | `frontend/src/routes/(journaler)/home/+page.svelte` |
| A second Viewer in one Playwright run | `frontend/e2e/viewer.ts` (`signInAsNewViewer`, already exported) |
| The spec to extend | `frontend/e2e/reactions.spec.ts` (phase 6) |

## Approach

**One sentence builder, three surfaces.** The Journaler's entry page, the Journaler's Home and now
the Viewer's read page all render the identical "Jill sent a heart ❤️ and a hug 🫂" line from the
identical function. A Viewer gets sentences rather than the familiar `❤️ 3 🫂 1` strip for the reason
the strategy doc gives for the Journaler: a count strip re-introduces the "what does a bicycle
mean?" puzzle, and a legend to solve it costs a navigation. It also keeps one module to change when
the wording improves, instead of two that drift.

**The reader is named in the second person.** `reactionSentences` gains an optional `youPersonId`;
that person's line reads "You sent a heart ❤️" and is **pinned to the top** of the list, above the
newest-first ordering everyone else gets. Pinning is the fix for finding 1: the answer to "what did
I send?" must be in a fixed place, not buried under five relatives who reacted more recently.

**The bar's pressed state gets a visible, non-colour-only cue.** Border weight is held constant
across both states (`border-2` always) so a press causes no layout shift, and pressed is carried by a
dark border plus a filled background — with the "You sent…" line immediately above as the redundant,
plain-language channel. The palette buttons get the same treatment, which they never had.

Considered and rejected: a count strip for Viewers (above); an aggregate "3 people sent a heart" mode
that hides reactor names from each other (the names are already in every reader's mirror, so it would
be a display fiction, not privacy — and the family answered that it wants the names); a
Journaler-side reaction bar (the self-reaction refusal stands, see the notes above).

## Implementation Steps

### Step 1 — Move and widen the sentence builder

**Model:** opus — the second-person naming and the pinning rule are the design decisions of this
phase, and the move has four call sites that must land together.

1. `git mv frontend/src/lib/journaler/reactionSentences.ts frontend/src/lib/reactions/sentences.ts`
   and `git mv frontend/src/lib/journaler/reactionSentences.test.ts
   frontend/src/lib/reactions/sentences.test.ts`. Update the three importers:
   `components/ReactionSentences.svelte`, `components/reactionSentences.svelte.test.ts`, and
   `routes/(journaler)/home/+page.svelte`. Leave no re-export shim — there are three call sites, and
   a shim would leave the old path looking live.

2. Widen the module's own docstring: it is no longer "turning reactions into sentences a Journaler
   can read" but the one place any reader's view of a reaction is worded. Keep the "never a bare
   emoji" rule as the stated reason — it is now the reason for *both* audiences, since the Viewer
   list is also what tells a reader what they themselves sent.

3. `ReactionSentence` gains one field:

```ts
	/** True for the reader's own line. Pinned first, and worded "You sent …". */
	isYou: boolean;
```

4. `reactionSentences` gains an optional second parameter and the pinning rule:

```ts
export interface SentenceOptions {
	/**
	 * The person reading the list, when there is one. Their own line is worded in the second
	 * person and pinned to the top.
	 *
	 * Pinning, rather than letting their line fall wherever recency puts it, is what makes this
	 * list double as the reaction bar's feedback: "what did I just send?" has to be answerable at
	 * a fixed place on the screen, not found by reading five relatives' lines first. Home passes
	 * nothing — a Journaler never reacts to their own memory (`reactions/service.py` refuses it),
	 * so there is no line of theirs to pin.
	 */
	youPersonId?: string | null;
}

export function reactionSentences(
	rows: MirrorReaction[],
	options: SentenceOptions = {}
): ReactionSentence[] {
```

   Inside the per-person loop the name becomes
   `personId === options.youPersonId ? strings.reactions.you : (ordered[0].person_display_name ?? strings.reactions.someone)`
   — the second person wins over a display name that has synced, because "You sent a heart" is what
   the reader needs and "Elaine sent a heart" under Elaine's own tap is not wrong, just useless. Set
   `isYou` from the same comparison. The final sort becomes: `isYou` first, then `at` descending
   (keep `localeCompare` on the ISO strings, as now).

   Guard the comparison against a nullish `youPersonId` explicitly, so a row whose `person_id` is
   somehow absent can never match "nobody is reading" and get worded as "You".

   `youPersonId` omitted must produce exactly today's output — the phase-6 unit tests are the
   regression check, and they should keep passing unmodified.

### Step 2 — The reaction bar admits it was tapped

**Model:** sonnet — a styling and `aria-pressed` change across two button loops, fully specified.

Modify `frontend/src/lib/components/ReactionBar.svelte`.

1. Add two module-level class constants so both loops share the rule and neither can drift:

```svelte
	// Constant border *weight* across both states: a press must never move the row it is in.
	// Colour is not the only cue — the sentence list directly above this bar says "You sent a
	// heart ❤️" in words, which is the channel that survives a colour-blind reader, a monochrome
	// display, and an elder who is simply not looking closely (§8, §13).
	const pressedClass = 'border-neutral-900 bg-neutral-200 font-semibold';
	const restClass = 'border-neutral-400';
```

   and change both button classes from `border border-neutral-400` to
   `border-2 {pressed ? pressedClass : restClass}`.

2. The `DEFAULTS` loop keeps `aria-pressed` and its `sent`/`send` accessible name; only the class
   changes.

3. The `PALETTE` loop gains the state it never had: `{@const pressed = mine.includes(emoji)}`,
   `aria-pressed={pressed}`, the same class expression, and
   `aria-label={pressed ? strings.reactions.sent(emoji) : strings.reactions.send(emoji)}`.

4. Give each palette button a `data-testid` of `reaction-palette-` plus the emoji, so the e2e can
   assert a non-default emoji's pressed state without indexing into a 48-item grid.

Do not touch `send()`'s optimistic `mine` update or the `refreshToken` guard — both are correct, and
they are what make the new styling appear on the tap rather than on the sync round trip.

### Step 3 — The sentence component serves both audiences

**Model:** sonnet — two new props on an existing component; the loading logic is unchanged.

Modify `frontend/src/lib/components/ReactionSentences.svelte`.

1. Props become
   `let { entryId, youPersonId = null, heading = strings.reactions.entryHeading }: { entryId: string; youPersonId?: string | null; heading?: string } = $props();`
   — defaults chosen so the Journaler's two existing mounts need no edit.

2. `const sentences = $derived(reactionSentences(rows, { youPersonId }));`

3. Render `heading` in place of the hard-coded `strings.reactions.entryHeading`, and add
   `data-mine={sentence.isYou ? 'true' : undefined}` to each `<p>` so a test can target the reader's
   own line. Keep `data-testid="reaction-sentence"` on every line, including the pinned one — the
   existing phase-6 assertions count those.

4. Widen the component docstring the same way step 1 widens the module's: this is any reader's view
   of one memory's reactions, mirror-only, right on an offline boot.

Everything else — the `refreshToken` guard, both `$effect`s, the render-nothing-when-empty rule,
`data-print="reactions"` and the absence of `no-print` — stays exactly as it is.

### Step 4 — Mount it on the Viewer's read page

**Model:** sonnet — one import, one element, and one gate split, all named precisely.

Modify `frontend/src/routes/(viewer)/read/[id]/+page.svelte`.

Split the existing `{#if canAsk && personId}` block so the reactions are not hidden by a failure to
resolve the *writer's* name:

- `<ReactionSentences entryId={entry.id} youPersonId={personId} heading={strings.reactions.readHeading} />`
  renders **ungated**, immediately above the reaction bar. The component already renders nothing when
  there are no reactions, so an unreacted memory looks exactly as it does today. Ungated because
  knowing what the family said does not depend on knowing what to call the person who wrote it — and
  because this list is the reaction bar's own feedback, so it must be present whenever the bar is.
- `{#if canAsk && personId}` continues to wrap `<ReactionBar>` and the Ask disclosure, unchanged.

Placement: directly above `<ReactionBar>`, so read-what-is-there and add-your-own are one motion and
the "You sent…" confirmation appears within a thumb's reach of the button that produced it. Leave the
print/save block where it is.

### Step 5 — Copy

**Model:** haiku — two keys appended to an existing block, with the comments given verbatim.

Add to the `reactions:` block in `frontend/src/lib/strings.ts`, after `someone`:

```ts
		// The reader's own line. Second person beats their own display name: "You sent a heart"
		// answers "what did I just tap?", which is the question this line exists to answer.
		you: 'You',
		// The Viewer's heading. "Your family said" is the Journaler's — a Viewer *is* the family.
		readHeading: 'The family said',
```

and amend `entryHeading`'s comment to say it is the *Journaler's* heading specifically.

### Step 6 — Tests

**Model:** haiku — vitest bodies and Playwright steps transcribed from the table below; the harnesses
all exist.

Extend `frontend/src/lib/reactions/sentences.test.ts` (moved in step 1),
`frontend/src/lib/components/reactionSentences.svelte.test.ts`, and `frontend/e2e/reactions.spec.ts`.
Put the two bar-state assertions in whichever spec file already covers `ReactionBar`; if phase 5
created none, add them to the component test file named above rather than starting a third.

## Tests

Harness: `frontend/src/lib/sync/test-helpers.ts` for mirror rows;
`frontend/src/lib/viewer/askPage.svelte.test.ts` as the component-mount model; `frontend/e2e/viewer.ts`
(`aFamily`, then a second `signInAsNewViewer` against the same `journalerName`) for two Viewers in one
run.

| Test name | Setup | Expected result |
|---|---|---|
| `the reader's own line is worded in the second person` | Jill's row, `youPersonId` = Jill | `"You sent a heart ❤️"`, `isYou` true |
| `the reader's own line is pinned above newer reactors` | Jill (older, is the reader), Jack (newer) | Jill's line first, Jack's second |
| `everyone else keeps newest-first order` | Three others, reader among none of them | Unchanged from the phase-6 ordering test |
| `a second-person line still groups and joins` | Reader sent ❤️ then 🫂 | `"You sent a heart ❤️ and a hug 🫂"` |
| `no youPersonId is exactly the phase-6 output` | Any rows, options omitted | Identical to calling with `{}` |
| `a null youPersonId names nobody in the second person` | `youPersonId: null` | No line reads "You"; every `isYou` false |
| existing phase-6 unit tests | — | Pass **unmodified** after the move |
| `the bar marks a sent default as pressed` | `myEmoji` returns ❤️ | `reaction-0` has `aria-pressed="true"` **and** a class differing from an unpressed sibling |
| `the bar marks a sent palette emoji as pressed` | `myEmoji` returns 🚲 | That palette button has `aria-pressed="true"` |
| `tapping a default flips its pressed styling without a sync round trip` | Click `reaction-0` with the engine stubbed | Pressed class present before any pull resolves |
| `the component renders the viewer heading when given one` | `heading` prop set | `readHeading` rendered, `entryHeading` absent |
| `the component marks the reader's own line` | Reader has a reaction | Exactly one `[data-mine="true"]` node |
| `the journaler's two mounts are unchanged` | Mount with no `youPersonId`/`heading` | "Your family said", no `data-mine` node |
| `e2e: a viewer sees another viewer's reaction` (Playwright) | Two Viewers on one journal; V1 sends ❤️; V2 opens the entry | V2 sees `entry-reactions` containing "⟨V1's name⟩ sent a heart ❤️" |
| `e2e: a viewer sees their own reaction named back to them` | V1 taps ❤️ on their own screen | `reaction-sentence[data-mine="true"]` reads "You sent a heart ❤️", and `reaction-0` is `aria-pressed="true"` |
| `e2e: taking it back removes both the line and the pressed state` | V1 taps ❤️ again | No `data-mine` line; `reaction-0` is `aria-pressed="false"` |
| `e2e: a non-default emoji shows pressed in the palette` | V1 sends 🚲 from "More…" | Its palette button is `aria-pressed="true"` and the line reads "You sent a bicycle 🚲" |
| existing `reactions.spec.ts` scenarios | — | Still pass (the Journaler's view is unchanged) |
| existing `viewer-no-leak.spec.ts` | — | Still passes — nothing here widens what a Viewer can fetch |

## Verification

```powershell
cd frontend; npm run lint; npm run check; npm run test:unit
cd frontend; npx playwright test e2e/reactions.spec.ts e2e/viewer-family-loop.spec.ts e2e/viewer-no-leak.spec.ts e2e/offline.spec.ts e2e/a11y.spec.ts
cd backend; uv run pytest -q
```

Manual — this phase exists because a manual run found what the tests did not, so run it the same way.
Two Viewer profiles and one Journaler profile on one journal:

1. As Viewer 1, open a shared memory and tap ❤️. The button must **look** different immediately, and
   "You sent a heart ❤️" must appear above the bar. Tap it again: both revert.
2. Send a 🚲 from "More…". The palette button shows pressed, and the line reads "You sent a
   bicycle 🚲" — never a bare glyph.
3. As Viewer 2, open the same memory. Viewer 1's name and reactions are listed; Viewer 2's own line
   is absent until they react, then pins to the top.
4. As the Journaler, confirm the entry page and Home read exactly as they did in phase 6 — this phase
   must not change the elder's screens at all.
5. Check the XL text toggle and a 200% OS font scale on a 390px phone: the pressed styling must not
   reflow the button row, and the sentences must wrap rather than truncate.
