# Plan: Reactions — Phase 5: The Viewer reacts

## Notes for future plans

- **`toggleReaction` has a known TOCTOU race**: its `reactionFor` read and `putReaction` write
  are not wrapped in one transaction, so two overlapping calls for the same (entry, person,
  emoji) triple can each mint a fresh row instead of one flipping the other's. Phase 4's QA
  pass pinned this as a regression test rather than fixing it (needs a product decision on
  what "coalesce" means across two truly concurrent intents). Relevant here because this
  phase wires the bar's tap handler directly to `toggleReaction` — debounce/disable the button
  while a toggle is in flight, or a fast double-tap on the elder/viewer device reproduces it.
- **The compound Dexie index `[entry_id+person_id+emoji]` is not `&unique`** client-side (by
  design — see `db.ts`'s comment), so `reactionFor` can theoretically return either of two
  live rows for one triple if a pulled server row lands mid-toggle. Don't build UI that
  assumes `reactionFor`/`entryReactions` can never show a duplicate for the same triple.

## Phase Context

Phase 5 of 7. Phases 1–4 built the record, the API and both halves of sync; a reaction can be
created, replayed offline and mirrored, but no screen offers one. This phase adds the reaction
bar to the Viewer's reading view: five warm defaults on one row, and a "More…" disclosure
holding a bundled emoji grid plus a free-entry field for anything at all.

Phase 6 gives the Journaler the other side of it.

Run after `entry-reactions-phase-04.md`. Strategy index:
`plans/entry-reactions/strategy-entry-reactions.md`. Sized for one `/implement-plan` session;
if a limit interrupts the run, just re-run `/implement-plan` — it resumes from its checkpoint.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The screen this mounts on, and its "one primary action" docstring | `frontend/src/routes/(viewer)/read/[id]/+page.svelte:15-26` |
| The disclosure pattern (Ask) already on that page | same file, lines 136-167 |
| An elder-sized input with its own failure copy | `frontend/src/lib/components/PromptComposer.svelte` |
| Touch-target and type utilities | `min-h-touch`, `min-h-touch-lg` (see `frontend/src/app.css` / Tailwind config) |
| The write door | `frontend/src/lib/sync/reactions.ts` (phase 4) |
| Who this device is signed in as | `frontend/src/lib/sync/session.ts` (`readAuth`) |
| Copy conventions, and the `viewer:` block reactions sit beside | `frontend/src/lib/strings.ts:364-420` |
| Refresh-on-sync pattern | `frontend/src/routes/(journaler)/+layout.svelte:71-75` (`engine.subscribe`) |
| Binding UX rules (§3 one primary action, §8 worded not icon-only, §13 status not dialogs) | `docs/UX-PRINCIPLES.md` |

## Approach

The bar sits under the memory and above the Ask disclosure. It is not the page's primary action
— asking still is — so it renders as a row of quiet outlined buttons rather than a filled
block, and it never navigates.

Every button is worded, not icon-only. A button reading only `❤️` is exactly the failure this
whole feature is designed against, and a screen reader would announce it as "red heart" or as
nothing at all depending on the platform. So each default carries a visible emoji plus an
`aria-label` of its English name, and `aria-pressed` says whether this person has already sent
it. The five defaults' names live in `strings.ts` rather than being read off the server: the bar
must be right on a first paint with no mirror row to read a `label` from.

"More…" is a disclosure, not a modal or a new route — same reasoning as Ask on this page, and
§12 forbids a dialog for something this reversible. It reveals a bundled grid of ~48 emoji plus
a one-field free-entry form. Nothing is fetched: CLAUDE.md forbids CDN assets, and an emoji-
picker library would be one.

Free entry is validated client-side with `\p{Extended_Pictographic}` for instant, kind feedback
("That looks like a message. Reactions are a single emoji.") — but the client check is UX only.
`reactions/service.py::is_emoji` is the gate, and the two are allowed to disagree at the edges
as long as the client is the *stricter*-feeling one; a false client rejection is a moment's
friction, a false client acceptance is a rejected op the family never sees.

Failure copy is a status line, never a dialog (§13). And because the write is optimistic and
queued, "offline" is not a failure at all: the reaction appears, the outbox holds it, and
nothing needs saying.

## Implementation Steps

### Step 1 — The client-side emoji check and the palette

**Model:** sonnet — two small, fully-specified new modules with unit-test backstops; the one
subtlety (this is UX, not the gate) is stated in the docstring.

Create `frontend/src/lib/reactions/emoji.ts`:

```ts
/**
 * Client-side "is this an emoji?" — for instant, kind feedback in the free-entry field.
 *
 * This is **not** the gate. `backend/src/evertold/reactions/emoji.py::is_emoji` is, and it is
 * what actually protects the app from becoming a comment box. This exists so somebody typing
 * "lovely story Nan" learns why immediately instead of after a round trip, and so the Send
 * button can be disabled rather than failing.
 *
 * JavaScript has Unicode property escapes, which Python's `re` does not, so this is spelled
 * quite differently from its server twin. That is fine as long as this one stays the *stricter*
 * -feeling of the two: a false rejection here is a moment's friction, a false acceptance is an
 * op the server rejects and the family never sees land.
 */

/** Matches the server's `MAX_CODEPOINTS`. Counted in codepoints, not UTF-16 units. */
export const MAX_CODEPOINTS = 8;

const ALLOWED = /^(?:\p{Extended_Pictographic}|\p{Emoji_Component}|\p{Emoji_Modifier}|‍|️|︎)+$/u;
const PICTOGRAPH = /\p{Extended_Pictographic}/u;

export function isEmoji(value: string): boolean {
	if (value === '') return false;
	if ([...value].length > MAX_CODEPOINTS) return false;
	return ALLOWED.test(value) && PICTOGRAPH.test(value);
}
```

Create `frontend/src/lib/reactions/palette.ts`:

```ts
/**
 * The five defaults, and the grid behind "More…".
 *
 * Bundled rather than fetched: CLAUDE.md rules out CDN assets, and an emoji-picker dependency
 * would be one. Forty-odd warm, unambiguous choices cover what a family reaching for something
 * other than a heart actually wants; anything beyond them goes through the free-entry field, so
 * "any emoji you like" stays true without shipping the whole Unicode table.
 *
 * `DEFAULTS` carry their English name here rather than reading it off a mirrored row: the bar
 * must be right on the very first paint, before any reaction exists to read a `label` from.
 */

export interface DefaultReaction {
	emoji: string;
	/** Matches `CURATED` in backend/src/evertold/reactions/emoji.py. Keep the two in step. */
	label: string;
}

export const DEFAULTS: readonly DefaultReaction[] = [
	{ emoji: '❤️', label: 'a heart' },
	{ emoji: '🫂', label: 'a hug' },
	{ emoji: '😊', label: 'a smile' },
	{ emoji: '😮', label: 'a surprised face' },
	{ emoji: '👏', label: 'applause' }
];

/** The "More…" grid. Warm-leaning, no faces that read as criticism. */
export const PALETTE: readonly string[] = [
	'🥹', '😂', '🥰', '😍', '🤗', '😇', '🙏', '👍',
	'🎉', '🎂', '🌸', '🌻', '🌈', '☀️', '⭐', '✨',
	'🕊️', '🍀', '🏡', '🚲', '🚗', '✈️', '⛵', '🚂',
	'📻', '📷', '📖', '✏️', '🎵', '🎸', '🎨', '⚽',
	'🐕', '🐈', '🐎', '🦋', '🐝', '🌊', '⛰️', '🔥',
	'🍞', '☕', '🍰', '🍎', '🎁', '💐', '💌', '🧶'
];
```

### Step 2 — Copy

**Model:** haiku — a new `strings.ts` block, fully specified below.

Add a top-level `reactions:` block to `frontend/src/lib/strings.ts`, after `viewer:`:

```ts
	reactions: {
		// §18: the label teaches what the row is for rather than naming a mechanism.
		barLabel: (name: string) => `Let ${name} know you read this`,
		// Each default button's accessible name. A button announced only as "red heart" tells a
		// screen-reader user nothing about what tapping it does (§8).
		send: (label: string) => `Send ${label}`,
		sent: (label: string) => `You sent ${label}. Tap to take it back.`,
		more: 'Something else…',
		moreHeading: 'Pick anything you like',
		otherLabel: 'Or type any emoji',
		otherPlaceholder: '🌻',
		otherSubmit: 'Send it',
		// §13: says plainly what is wrong and what would be right. Never a dialog.
		otherInvalid: 'That looks like a message. A reaction is one emoji.',
		tooMany: "That's plenty of reactions for one memory.",
		failed: 'We could not send that just now. It will go when you are back online.'
	},
```

### Step 3 — The bar

**Model:** opus — a new interactive component carrying the accessibility contract (`aria-pressed`,
worded labels, ≥48px targets) and an optimistic write; a mis-wired `aria-pressed` is exactly the
kind of thing that passes every test and fails a real screen reader.

Create `frontend/src/lib/components/ReactionBar.svelte`.

Props: `{ entryId: string; personId: string; writerName: string }`.

State and behaviour:

- `let mine = $state<string[]>([])`, loaded via `myEmoji(entryId, personId)` in an `$effect`,
  and refreshed inside `engine.subscribe(...)` so a reaction sent from another device appears
  without a reload (the pattern at `(journaler)/+layout.svelte:71`).
- `let open = $state(false)` for the "More…" disclosure; `let other = $state('')` for free entry;
  `let error = $state('')`.
- `async function send(emoji: string)`: call `toggleReaction(entryId, personId, emoji)` from
  `$lib/sync/reactions`, then refresh `mine` from the returned row rather than re-querying
  (one write, one read of its own result). Catch and set `error = strings.reactions.failed`;
  never throw to the page.
- Free entry submit: `if (!isEmoji(other)) { error = strings.reactions.otherInvalid; return; }`
  then `await send(other)`, clear `other`, close the disclosure.

Markup requirements, each of which is a rule rather than a preference:

- Every button `type="button"`, `class="min-h-touch-lg min-w-touch-lg …"`, emoji rendered at a
  size that survives the XL text toggle (`text-3xl`).
- `aria-pressed={mine.includes(d.emoji)}` and
  `aria-label={mine.includes(d.emoji) ? strings.reactions.sent(d.label) : strings.reactions.send(d.label)}`.
- The bar wrapped in `<section aria-label={strings.reactions.barLabel(writerName)}>` and marked
  `no-print` — a reaction row does not belong on the paper the print action produces.
- Errors as `<p role="status">`, never a dialog (§12, §13).
- `data-testid`s: `reaction-bar`, `reaction-<emoji-index>` (index, not the emoji — a testid
  containing a ZWJ sequence is a selector nobody can type), `reaction-more`,
  `reaction-palette`, `reaction-other-input`, `reaction-other-submit`, `reaction-error`.

The "More…" disclosure renders `PALETTE` as a grid of the same buttons (label from
`describe`-less copy: `strings.reactions.send('this')` is wrong — use the emoji as the visible
content and `aria-label={strings.reactions.send(emoji)}`, accepting that a palette emoji's
accessible name is the emoji itself; the *Journaler's* side is where the English name matters,
and that comes from the server).

### Step 4 — Mount it

**Model:** sonnet — a small, well-specified edit to an existing page with an e2e backstop.

Modify `frontend/src/routes/(viewer)/read/[id]/+page.svelte`. Import `ReactionBar` and mount it
between the print/export block and the `{#if canAsk}` block:

```svelte
	{#if canAsk}
		<!-- Under the memory and above Ask. Ask is still the page's one *primary* action (§3);
			 a reaction is a quiet, instantly reversible aside, so it renders as outlined buttons
			 rather than a filled block and never navigates. `canAsk` is reused as the gate
			 because it already means "we know who this reader is and whose journal this is",
			 which is exactly what reacting needs too. -->
		<ReactionBar entryId={entry.id} personId={personId!} {writerName} />
	{/if}
```

Place it *before* the existing `{#if canAsk}` block rather than inside it, or merge the two
conditions — do not nest a second `canAsk` inside the first. The non-null assertion on
`personId` is avoidable: `canAsk` already narrows it, so restructure as a single `{#if canAsk && personId}`
block containing both the bar and the Ask disclosure, and delete the `!`.

### Step 5 — Tests

**Model:** haiku — vitest bodies transcribed from the table; the component-test harness is the
one `askPage.svelte.test.ts` already uses.

Create `frontend/src/lib/reactions/emoji.test.ts` and
`frontend/src/lib/components/reactionBar.svelte.test.ts`.

## Tests

Harness: `frontend/src/lib/viewer/askPage.svelte.test.ts` is the closest existing model for
mounting a Svelte component over a fake mirror.

| Test name | Setup | Expected result |
|---|---|---|
| `isEmoji accepts the five defaults` | Each of `❤️ 🫂 😊 😮 👏` | true |
| `isEmoji accepts modifiers and sequences` | `👍🏽`, `👨‍👩‍👧`, `🇬🇧` | true |
| `isEmoji rejects text` | `"lovely"`, `"❤️ lovely"`, `""`, `" "`, `"5"` | false |
| `isEmoji rejects overlong input` | 9 hearts | false |
| `bar renders five default buttons` | Mount with an empty mirror | Five `reaction-*` buttons, each `aria-pressed="false"` |
| `bar labels a button by its English name` | — | First button's accessible name is "Send a heart" |
| `tapping a default sends it` | Tap ❤️ | One live mirror row; one outbox op with `on: true` |
| `a sent reaction reads as pressed` | Mirror already holds this person's ❤️ | `aria-pressed="true"`, name is the "take it back" copy |
| `tapping a sent reaction takes it back` | Tap a pressed ❤️ | Row tombstoned; one op, `on: false` |
| `another person's reaction does not read as mine` | Mirror holds someone else's ❤️ | `aria-pressed="false"` |
| `More opens the palette` | Tap `reaction-more` | `reaction-palette` visible |
| `a palette emoji sends` | Tap 🚲 in the grid | Row with `emoji: '🚲'` |
| `free entry rejects a message` | Type `"lovely story"`, submit | `reaction-error` shows the invalid copy; **no** mirror row and no op |
| `free entry accepts an emoji` | Type `🌻`, submit | Row written; input cleared |
| `a failed send shows a status, not a dialog` | `toggleReaction` rejects | `reaction-error` has `role="status"`; no `dialog` in the DOM |
| `bar refreshes on a sync tick` | Mirror gains a row, `engine` notifies | Button flips to pressed with no remount |
| `bar is absent when the reader is unknown` | `personId` null | No `reaction-bar` |
| existing `askPage` / read-page suites | — | Still pass; Ask is still the primary action |

## Verification

```powershell
cd frontend; npm run lint; npm run check; npm run test:unit
cd frontend; npx playwright test e2e/viewer-family-loop.spec.ts e2e/viewer-no-leak.spec.ts
cd backend; uv run pytest tests/test_reactions_api.py -q
```

Manual, at the two extremes `docs/UX-AUDIT.md` cares about: at 200% OS font scale on a 390px
viewport the five buttons must wrap rather than overflow sideways, and every one must still be
≥48px. Check the XL text toggle too.
