# Plan: Reactions — Phase 6: What the Journaler sees

## Notes for future plans

- **The `reactions:` strings block already exists** (`frontend/src/lib/strings.ts`, after
  `viewer:`) with `barLabel`, `send`, `sent`, `more`, `moreHeading`, `otherLabel`,
  `otherPlaceholder`, `otherSubmit`, `otherInvalid`, `tooMany`, `failed`. Extend it in place
  rather than adding a second reactions-copy block; none of the existing keys are Viewer-only
  in spirit, but this phase's own new copy (the "Jill sent a heart and a hug" sentence, the Home
  section heading) belongs alongside them, not in a new top-level key.
- **`frontend/src/lib/reactions/palette.ts`'s `DEFAULTS`/`PALETTE` are Viewer-bar-only** — they
  exist so the reaction bar is right on a first paint with no server round trip. The Journaler
  side never needs to *choose* an emoji, only *display* one, so it should read `Reaction.label`
  and `Reaction.emoji` straight off the mirrored row (as this plan's own reference table
  already says) rather than importing anything from `palette.ts`. Keeping the two label sources
  in sync (`palette.ts`'s `DEFAULTS[].label` vs. backend `emoji.py`'s `CURATED`) is a phase-5
  concern only; a Journaler-side sentence has no reason to touch either.
- **`frontend/src/lib/reactions/emoji.ts`'s `isEmoji` deliberately excludes
  `\p{Emoji_Component}`** (digits, `#`, `*`) — an earlier version let a stray digit ride
  alongside a real pictograph ("5❤️" → accepted client-side, silently dropped by the server).
  If this phase ever needs client-side emoji validation again (it shouldn't — phase 6 is
  read-only), reuse `isEmoji` rather than writing a second regex; don't reintroduce
  `Emoji_Component`.
- **`ReactionBar.svelte`'s two `$effect`s (initial load + `engine.subscribe`) guard against
  out-of-order async responses with a `refreshToken` counter** — only the latest in-flight
  `myEmoji` call's result is applied. Any new component in this phase that loads mirror state
  in more than one `$effect` (e.g. Home's "family has been reading" section reacting to both
  mount and a sync tick) should use the same pattern rather than assuming responses resolve in
  the order they were issued.
- **The known TOCTOU race in `toggleReaction`** (phase 4) and the **non-`&unique` compound
  Dexie index** (phase 4/5) are both still open and both Viewer-write concerns — phase 6 is
  read-only on the Journaler side, so neither should block it, but don't build any Journaler-
  side write path (a "thank you" reply, say) without re-reading those two notes first.

## Phase Context

Phase 6 of 7. Family can now react and the reactions reach the Journaler's mirror — but the
Journaler is shown none of it, which means the feature currently delivers nothing to the one
person it exists for.

This phase is the payoff, and it is where the central design decision lands: **a Journaler is
never shown a bare emoji.** A reaction reaches them as a sentence — "Jill sent a heart ❤️ and a
hug 🫂" — with the emoji as decoration beside a name and a plain-English word, never as the
message itself. That removes the "what does this mean?" problem rather than solving it with a
legend the elder has to go and find. Two surfaces: the entry page, and a "Your family has been
reading" section on Home, so the evidence is loud rather than only discoverable.

Run after `entry-reactions-phase-05.md`. Strategy index:
`plans/entry-reactions/strategy-entry-reactions.md`. Sized for one `/implement-plan` session;
if a limit interrupts the run, just re-run `/implement-plan` — it resumes from its checkpoint.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The entry page this renders on | `frontend/src/routes/(journaler)/entries/[id]/+page.svelte` |
| Home, and its cache-first "the network is the one thing it needs" pattern | `frontend/src/routes/(journaler)/home/+page.svelte` |
| Mirror-derived, self-maintaining, offline-correct counts | `frontend/src/routes/(journaler)/+layout.svelte:52-75` |
| Which journal this writer owns | `frontend/src/lib/journaler/ownJournal.ts` (`ownJournalId`) |
| Entry heading for a sentence about a memory | `frontend/src/lib/journaler/entryDisplay.ts` (`entryHeading`) |
| Mirror reads added in phase 4 | `frontend/src/lib/sync/reactions.ts` (`listEntryReactions`, `listAllReactions`) |
| Where the English name comes from | `Reaction.label` — server-derived, mirrored (phase 2/3) |
| Copy block added in phase 5 | `frontend/src/lib/strings.ts` (`reactions:`) |
| A pure display module with its own unit tests | `frontend/src/lib/viewer/feed.ts`, `frontend/src/lib/journaler/questionsBadge.ts` |

## Approach

The sentence-building is a **pure function in its own module**, not logic inside a component:
grouping by person, ordering, joining with "and", and degrading a null `label` are all decisions
worth testing directly, and both surfaces need the identical result.

Grouping is by person, one line each, because "Jill sent a heart and a hug" is one fact about
one person while three separate lines is a list of events. Within a line, emoji are joined by
the copy layer's conjunction; across lines, newest reactor first, so the elder reads the most
recent warmth at the top.

A null `label` — an unnameable ZWJ sequence — degrades to "something": "Jack sent something 👨‍👩‍👧".
That is honest and readable, which "Jack sent 👨‍👩‍👧" is not.

Both surfaces read the mirror only. No request, no notification row, no read-state: the entry
page shows whatever this device knows, and Home's section is derived, so it is right on an
offline boot and it maintains itself with nothing to mark and nothing to get stuck — exactly the
reasoning `plans/complete/16 - question-waiting/` recorded for the Questions badge.

Home shows the most recent reactions across the journal, capped, with each line naming the
memory it is about and linking to it. That cap is deliberate: Home has one primary action
(Write), and an unbounded list of hearts would push it below the fold.

Considered and rejected: a separate `/reactions` route or a legend page (a navigation and a
back-button spent on something the sentence already says — §7, §12); a reaction count on My
Journal rows (a mirror scan per row for decoration).

## Implementation Steps

### Step 1 — The sentence builder

**Model:** opus — this is the design decision of the whole feature expressed as code, and the
grouping/degradation rules have no analogue in the codebase to copy.

Create `frontend/src/lib/journaler/reactionSentences.ts`:

```ts
import type { MirrorReaction } from '$lib/sync/db';
import { strings } from '$lib/strings';

/**
 * Turning reactions into sentences a Journaler can read.
 *
 * The rule this module exists to enforce: **a Journaler is never shown a bare emoji.** An
 * 80-year-old handed "❤️❤️🚲 · 3" has been given a puzzle, not evidence that their family read
 * them. So a reaction reaches them as "Jill sent a heart ❤️ and a hug 🫂" — a name, an English
 * word, and the emoji as decoration beside it. The Viewer who chose the emoji still gets the
 * compact bar; this side is where the words matter.
 *
 * `label` is server-derived and mirrored (`Reaction.label`), which is what lets this run with
 * no signal. A null label means the emoji has no single Unicode name — a family ZWJ sequence —
 * and degrades to "something" rather than to a blank.
 */

export interface ReactionSentence {
	/** Stable key for the `{#each}`. */
	personId: string;
	/** The finished line, e.g. "Jill sent a heart ❤️ and a hug 🫂". */
	text: string;
	/** ISO timestamp of this person's most recent reaction — what the list is ordered by. */
	at: string;
}

/** "a heart ❤️" — or "something 👨‍👩‍👧" when the emoji has no name. */
function gift(row: MirrorReaction): string {
	return `${row.label ?? strings.reactions.unnamed} ${row.emoji}`;
}

/**
 * One line per person, newest reactor first, each person's own reactions oldest first.
 *
 * Grouped by person rather than one line per reaction because "Jill sent a heart and a hug" is
 * one fact about one person; three lines would be a log.
 */
export function reactionSentences(rows: MirrorReaction[]): ReactionSentence[] {
	const byPerson = new Map<string, MirrorReaction[]>();
	for (const row of rows) {
		const bucket = byPerson.get(row.person_id);
		if (bucket === undefined) byPerson.set(row.person_id, [row]);
		else bucket.push(row);
	}

	const sentences: ReactionSentence[] = [];
	for (const [personId, group] of byPerson) {
		const ordered = [...group].sort((a, b) => a.created_at.localeCompare(b.created_at));
		// A reactor whose display name has not arrived yet (an optimistic row from this very
		// device, or a pull that has not caught up) is named by the copy layer rather than left
		// blank — "Someone sent a heart" is still true and still warm.
		const name = ordered[0].person_display_name ?? strings.reactions.someone;
		const at = ordered.reduce((latest, row) => (row.created_at > latest ? row.created_at : latest), ordered[0].created_at);
		sentences.push({
			personId,
			text: strings.reactions.sentence(name, joinGifts(ordered.map(gift))),
			at
		});
	}
	return sentences.sort((a, b) => b.at.localeCompare(a.at));
}

/** "a heart ❤️", "a heart ❤️ and a hug 🫂", "a heart ❤️, a hug 🫂 and a smile 😊". */
function joinGifts(gifts: string[]): string {
	if (gifts.length === 1) return gifts[0];
	return strings.reactions.joinLast(gifts.slice(0, -1).join(', '), gifts[gifts.length - 1]);
}
```

Add the three new copy keys to the `reactions:` block in `frontend/src/lib/strings.ts`:

```ts
		sentence: (name: string, gifts: string) => `${name} sent ${gifts}`,
		joinLast: (rest: string, last: string) => `${rest} and ${last}`,
		// A ZWJ sequence has no single Unicode name. "Jack sent something 👨‍👩‍👧" is honest and
		// readable; "Jack sent 👨‍👩‍👧" is the puzzle this whole module exists to avoid.
		unnamed: 'something',
		// A reactor whose name has not synced yet. Never a blank, never an id.
		someone: 'Someone',
		// The entry page's heading for the block.
		entryHeading: 'Your family said',
		// Home's section. §18: it teaches what the section is rather than reporting a count.
		homeHeading: 'Your family has been reading',
		homeAbout: (heading: string) => `about ${heading}`,
		homeOpen: 'Read it again',
```

### Step 2 — The entry page

**Model:** sonnet — a small presentational component plus a mount, both fully specified, with a
vitest and an e2e backstop.

Create `frontend/src/lib/components/ReactionSentences.svelte`:

- Prop: `{ entryId: string }`.
- `let rows = $state<MirrorReaction[]>([])`, loaded through `listEntryReactions(entryId)` in an
  `$effect`, and refreshed inside `engine.subscribe(...)` so a reaction that lands while the
  page is open appears (same reason the Questions badge subscribes).
- `const sentences = $derived(reactionSentences(rows))`.
- Renders nothing at all when `sentences.length === 0` — an empty "Your family said" heading
  under a memory nobody has reacted to yet reads as an absence, and §18 says a screen should
  never report emptiness it can simply not mention.
- Otherwise a `<section>` with `strings.reactions.entryHeading` as an `<h2>` and one `<p>` per
  sentence at the body type size (these are words to read, not metadata — do not shrink them).
- `data-testid="entry-reactions"` on the section, `data-testid="reaction-sentence"` on each line.
- **Not** `no-print`: unlike the reaction *bar*, who was moved by a memory belongs on the
  keepsake. Give the section `data-print="reactions"` alongside the page's other print hooks.

Mount it in `frontend/src/routes/(journaler)/entries/[id]/+page.svelte` directly after the
`data-print="body"` div and before the Edit link — the family's response belongs with the
memory, above the actions, and well clear of the trash button at the bottom.

### Step 3 — Home

**Model:** sonnet — a new section on an existing page, modelled on the layout's
`refreshWaiting` + `engine.subscribe` pattern named below.

Modify `frontend/src/routes/(journaler)/home/+page.svelte`.

Add, above the `home-write` primary action and below the question slot:

- `let recent = $state<{ sentence: ReactionSentence; entryId: string; heading: string }[]>([])`.
- A loader that: reads `ownJournalId()`, calls `listAllReactions()`, keeps rows whose entry is in
  this journal (join through `getMirrorEntry` / the mirror's entries store), groups them **per
  entry** through `reactionSentences`, and takes the most recent `HOME_LIMIT = 3` entries' worth.
  Define `HOME_LIMIT` as an exported constant in `reactionSentences.ts` so the cap is testable
  and has one home.
- Refresh inside `engine.subscribe(...)`, same as the layout's badge.
- Renders nothing when empty (§18 again — Home must not report that nobody has reacted).
- Otherwise a `<section data-testid="home-reactions">` with `strings.reactions.homeHeading`, and
  per entry: the sentences, then `strings.reactions.homeAbout(heading)` and a link to
  `/(journaler)/entries/[id]` labelled `strings.reactions.homeOpen`.
- The link is `min-h-touch`, and the section sits *above* the Write button so Write remains the
  page's one primary action at the bottom of the reading flow (§3).

Keep the loader off the network entirely. Home already treats the greeting as "the one thing
that needs the network"; this section must not become a second.

### Step 4 — Tests

**Model:** haiku — vitest bodies transcribed from the table below, plus one Playwright spec
whose steps are enumerated there.

Create `frontend/src/lib/journaler/reactionSentences.test.ts`,
`frontend/src/lib/components/reactionSentences.svelte.test.ts`, and
`frontend/e2e/reactions.spec.ts`.

## Tests

Harness: `frontend/src/lib/sync/test-helpers.ts` for mirror rows;
`frontend/src/lib/viewer/askPage.svelte.test.ts` as the component-mount model; the existing e2e
specs for the two-role Playwright setup.

| Test name | Setup | Expected result |
|---|---|---|
| `one reaction becomes one sentence` | Jill, ❤️, label "a heart" | `"Jill sent a heart ❤️"` |
| `two from one person join with and` | Jill ❤️ then 🫂 | `"Jill sent a heart ❤️ and a hug 🫂"` |
| `three from one person use commas then and` | ❤️ 🫂 😊 | `"Jill sent a heart ❤️, a hug 🫂 and a smile 😊"` |
| `two people get two sentences` | Jill ❤️, Jack 🚲 | Two entries |
| `newest reactor first` | Jack (older), Jill (newer) | Jill's sentence first |
| `a person's own emoji stay oldest first` | ❤️ at t1, 🫂 at t2 | heart before hug in the line |
| `a null label degrades to something` | `label: null`, `👨‍👩‍👧` | `"Jack sent something 👨‍👩‍👧"` |
| `a missing display name degrades to Someone` | `person_display_name: null` | `"Someone sent a heart ❤️"` |
| `no reactions is an empty list` | `[]` | `[]` |
| `component renders nothing when empty` | Mirror has no reactions for the entry | No `entry-reactions` node at all |
| `component renders one line per person` | Two reactors | Two `reaction-sentence` nodes |
| `component never renders a bare emoji` | Any row | Every `reaction-sentence` text contains a name and an English word — assert it is not just the emoji |
| `component refreshes on a sync tick` | Row added, `engine` notifies | New sentence appears with no remount |
| `component excludes tombstoned rows` | One live, one tombstoned | One sentence |
| `home shows the most recent entries only` | Reactions across 5 entries | Exactly `HOME_LIMIT` entry groups |
| `home renders nothing with no reactions` | Empty mirror | No `home-reactions` |
| `home links to the memory` | One reaction | Link href is the entry route |
| `e2e: family reacts, elder reads it` (Playwright) | Viewer opens a shared memory, taps ❤️; Journaler opens the entry | `entry-reactions` shows "⟨viewer name⟩ sent a heart ❤️"; Home shows `home-reactions` |
| `e2e: the elder's view survives offline` | After the above, put the Journaler context offline and reload | The sentence is still rendered |
| `e2e: taking a reaction back removes the sentence` | Viewer taps ❤️ again, Journaler reloads | No `reaction-sentence` for it |
| `e2e: the elder never sees a bare emoji` | Viewer sends 🚲 from the palette | Journaler's line reads "sent a bicycle 🚲" |
| existing journaler entry-page / home suites | — | Still pass |

## Verification

```powershell
cd frontend; npm run lint; npm run check; npm run test:unit
cd frontend; npx playwright test e2e/reactions.spec.ts e2e/offline.spec.ts e2e/viewer-family-loop.spec.ts
cd backend; uv run pytest -q
```

Manual: with two browser profiles, react as a Viewer and confirm the Journaler's entry page and
Home both read as sentences. Then send a `🚲` and a `👨‍👩‍👧` and confirm the elder sees "a bicycle"
and "something" — never a bare glyph. Check the XL text toggle and a 200% OS font scale; the
sentences must wrap, not truncate.
