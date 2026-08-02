# Plan: Viewer Experience — Phase 6: Ask flows, notification bell, and the Journaler's side

## Notes for future plans (from phase 5, as implemented)

- **`/ask` already exists and works.** Phase 5's tab bar needed a third tab, and shipping it as
  a dead link was worse than shipping a small working screen, so `(viewer)/ask/+page.svelte`
  composes and sends through `askQuestion` today (free-standing, or `?about=<entry id>`). It uses
  only the `ask*` strings phase 5 authored. Phase 6 *adds* to it — the asks list
  (`asksHeading`/`askWaiting`/`askAnswered`/`askOpenAnswer`) and the inline composer on the
  reading view — rather than creating it. Its `loadFailed` branch is deliberately distinct from
  its "nothing to ask" branch; keep them apart.
- **The Viewer reading view is `/read/[id]`, not `/entries/[id]`.** Route groups do not affect
  URLs, so `(viewer)/entries/[id]` collides with `(journaler)/entries/[id]` and fails the build.
  Any new Viewer route must be checked against the Journaler's and admin's paths, not just
  against the group.
- **The bell's place in the header is already reserved**: an empty `<div data-testid=
  "viewer-bell-slot">` in `(viewer)/+layout.svelte`. Fill that node; do not move the header.
  `strings.viewer.bell*` is authored and unused, waiting for it.
- **`markSeen` must only ever be given the revs of rows actually shown.** The watermark is one
  number over the global `rev`, and the mirror also holds entries the feed never displays (the
  reader's own journal above all) — drawing it from the raw mirror silently marks a sibling's
  unread memory as seen. `highestRev` therefore takes `FeedItem[]`, which carries `rev` for
  exactly this reason. Any new "seen" surface (an answered-ask badge, the bell) needs its own
  watermark key rather than sharing `viewer_seen_rev`.
- **`putJournals` replaces the journal cache, it does not merge.** Journals have no tombstone
  stream, so an upsert-only cache kept naming a revoked journal until sign-out. Every caller must
  therefore pass the complete `GET /api/journals` list, never a subset.
- **Journals are read through `$lib/sync/journals.ts`** (`cachedJournals`, `cachedJournal`,
  `refreshJournals`), which is cache-first and never throws. Do not call `listJournals` directly
  from a screen — an offline boot must still name whose journal a tab points at.
- **`CachedAuth` gained `has_grants`**, defaulted to `false` by `readAuth` for rows written by an
  older build. Every fixture that constructs a `CachedAuth` literal needs the field.
- **A Dexie-touching spec must be routed to the `idb` Vitest project** in `vite.config.ts`; the
  `server` project has no IndexedDB. `src/lib/viewer/readState.test.ts` is named there explicitly.
- **`pytest-xdist` is still not installed** — use plain `uv run pytest` (~3.5 min).

## Phase Context

Phase 6 of 7. Phase 5 put a Viewer's reading experience on screen; its "Ask ⟨Name⟩ about this"
button currently navigates to a page that does not exist. This phase completes the loop in
both directions: a Viewer asks (from an entry or from anywhere), sees what became of every
question, and is told when one is answered — and the Journaler sees who asked.

Run this after `viewer-experience-phase-05.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

Everything this phase needs already exists. The composer is
`PromptComposer.svelte` used with `context={null}` — it already degrades to exactly a plain
textarea with no variable helper and no preview, which is the right shape for a Viewer who
cannot read life facts *(user decision, recorded in the strategy)*. The write is phase 4's
`askQuestion`. The state list is phase 4's `myAsks` over the mirror, with phase 2's
`GET /api/asks` as the online resolver for whether an answer is readable. The bell is phase 3's
`GET /api/notifications`. `frontend/src/lib/journaler/promptDisplay.ts::promptSourceLabel`
already carries a docstring saying its individual-asker version "lands with the Viewer surfaces
in phase 8" — this is that.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The composer — reuse, do not fork | `frontend/src/lib/components/PromptComposer.svelte` (its `context`/`onfanout` defaults already produce the plain box) |
| Offline-capable ask write | `frontend/src/lib/sync/prompts.ts::askQuestion` (phase 4) |
| Mirror ask list | `frontend/src/lib/sync/mirror.ts::myAsks` (phase 4) |
| Online ask state (answers, resolved through the predicate) | `frontend/src/lib/api/asks.ts::listAsks` (phase 2) |
| Bell data | `frontend/src/lib/api/notifications.ts` (phase 3) |
| Journaler pile screen + labels | `frontend/src/routes/(journaler)/questions/+page.svelte`, `frontend/src/lib/journaler/promptDisplay.ts` |
| Journaler tab bar to extend | `frontend/src/routes/(journaler)/+layout.svelte:80-170` |
| Cached identity (needs `has_grants`, added in phase 5) | `frontend/src/lib/sync/session.ts::readAuth` |
| Copy | `frontend/src/lib/strings.ts::viewer` (authored in phase 5), `::prompts` |
| Component test harness | `frontend/src/lib/components/test-setup.ts`; e.g. `PromptComposer.svelte.test.ts`, `FactForm.svelte.test.ts` |

## Approach

**Ask state is mirror-first with an online overlay.** `myAsks` gives the question and whether
it is still `pile`/`offered` versus `answered` — enough to render "Waiting" with no signal.
Whether the *answer* is readable is a server decision (`visible_entry_filter`), so `listAsks`
supplies `answer_entry_id` when online and the UI simply shows "Answered" without a link when
it has not heard. That ordering matters: the mirror never claims an answer exists, so the
offline path can never leak the existence of a private one.

**The bell is online-only and uncached**, deliberately. A notification is a claim that
something is readable *right now*, and the server re-checks that on every call (phase 3). A
cached bell would be a cached permission decision — exactly the second source of truth the
service worker's "no `/api` cache" rule exists to prevent. Offline, the bell renders as absent
rather than as zero.

**Follow-ups compose inline on the entry page**, not on a separate screen. §16 counts screens,
and "tap Ask → type → Send" without a navigation is one fewer place to get lost. `/ask?about=`
still works (phase 5 shipped that link, and a bookmarked URL must not break), and simply
pre-selects the entry.

**The Journaler's side is two small additions**: `promptAttribution` turning
`author_display_name` into "From Ruth", and a conditional Family tab. Per the user's shell
decision, the tab appears only for a Journaler who holds grants on other journals, so a pure
Journaler's four-tab bar is untouched.

## Implementation Steps

### Step 1 — Ask status (pure)
**Model:** sonnet — small and fully specified, but the "answered without a readable answer" branch is the no-leak rule and gets its own named test.

New file `frontend/src/lib/viewer/asks.ts`:

```ts
import type { Ask } from '$lib/api/asks';
import type { MirrorPrompt } from '$lib/sync/db';
import { strings } from '$lib/strings';

export type AskStatus =
	| { readonly kind: 'waiting' }
	| { readonly kind: 'answered'; readonly entryId: string }
	/** Answered, but this device has not been told whether the answer is readable. */
	| { readonly kind: 'answered-unresolved' };

/**
 * What became of one question, from the asker's side.
 *
 * The mirror knows the *prompt's* state; only the server knows whether the answering entry is
 * one this person may read. So an `answered` prompt with no resolved answer renders as
 * "answered" with no link, never as a promise of something to open. Three consequences fall
 * out of that, and all three are wanted:
 *
 * * offline, every answered question reads as `answered-unresolved` — honest, not broken;
 * * an answer written privately stays `answered-unresolved` forever, and the asker is never
 *   told that an entry exists;
 * * a grant revoked after the fact silently drops it back to `answered-unresolved` on the
 *   next online read.
 */
export function askStatus(prompt: MirrorPrompt, resolved: Ask | undefined): AskStatus {
	if (resolved?.answer_entry_id != null) {
		return { kind: 'answered', entryId: resolved.answer_entry_id };
	}
	const answered = prompt.state === 'answered' || resolved?.state === 'answered';
	return answered ? { kind: 'answered-unresolved' } : { kind: 'waiting' };
}

/** The line under a question in "Questions you've asked". Never mentions an unreadable answer. */
export function askStatusLabel(status: AskStatus, journalerName: string): string {
	return status.kind === 'waiting'
		? strings.viewer.askWaiting
		: strings.viewer.askAnswered(journalerName);
}

/**
 * Merge the mirror's questions with the server's answer resolution.
 *
 * Mirror-first: a question composed offline and not yet pushed has no server row at all, and
 * must still appear in the list the moment it is typed (CLAUDE.md — a local unsynced draft
 * must never be silently lost).
 */
export function mergeAsks(
	prompts: readonly MirrorPrompt[],
	resolved: readonly Ask[]
): { prompt: MirrorPrompt; status: AskStatus; journalerName: string }[] { /* … */ }
```

### Step 2 — Journaler attribution
**Model:** haiku — one pure function plus a copy key; `promptDisplay.test.ts` names both branches.

`frontend/src/lib/journaler/promptDisplay.ts`:

```ts
/**
 * Who asked this, by name — "From Ruth" — or null when nobody in particular did.
 *
 * Supersedes nothing: `promptSourceLabel` still answers "the app or my family?" for the cases
 * where a name is unavailable (a Steward-composed question carries the Steward's id, and an
 * offline-composed row has not been named by the server yet). This is the warmer, more
 * specific line, shown whenever the server has told us a name.
 */
export function promptAttribution(prompt: Prompt): string | null {
	return prompt.author_display_name === null
		? null
		: strings.prompts.fromPerson(prompt.author_display_name);
}
```

Add `fromPerson: (name: string) => \`From ${name}\`` to `strings.prompts`. Render it in
`frontend/src/routes/(journaler)/questions/+page.svelte` above each pile item's text, falling
back to `promptSourceLabel` when it returns null. For a `followup`, also render
`strings.prompts.aboutAnEntry` as a link to `/entries/{about_entry_id}` when that entry is in
the Journaler's own mirror — it is their own entry, so it always will be.

### Step 3 — Notification bell
**Model:** opus — a popover with correct focus management and an online-only data source that must degrade silently, not loudly.

New file `frontend/src/lib/components/NotificationBell.svelte`:

- Fetches `listNotifications()` on mount and on `visibilitychange` (the same trigger the sync
  engine uses). A failure sets nothing and renders the bell with no count — never an error
  (§13: quiet failure).
- Renders a ≥48px button labelled with text as well as an icon (§8 forbids icon-only primary
  navigation; the bell is secondary, but a visible `aria-label` costs nothing), with an unread
  count badge when `> 0`.
- Opens a `<dialog>`-based panel — the pattern `SettingsSheet.svelte` already uses — listing
  each notification as a full-width ≥56px link to `/entries/{entry_id}`, reading
  `strings.viewer.bellAnswered(journaler_display_name)` with the entry title beneath.
  `markNotificationRead(id)` fires on tap; a "Mark all read" secondary action calls
  `markAllNotificationsRead()`.
- Empty state: `strings.viewer.bellEmpty`, never a blank panel.
- Mount it into the header slot reserved by phase 5 in `routes/(viewer)/+layout.svelte`, and
  close it on `afterNavigate` for exactly the reason the journaler layout closes its settings
  sheet (a `showModal()` dialog makes everything behind it inert).

### Step 4 — Ask from an entry (inline)
**Model:** opus — this is the phase's primary user action; the offline path, the failure path, and the "words are never thrown away" rule all meet here.

`frontend/src/routes/(viewer)/entries/[id]/+page.svelte`:

- Replace phase 5's navigating button with a disclosure that reveals `PromptComposer` in place:
  ```svelte
  <PromptComposer
    onsubmit={(text) => askQuestion(entry.journal_id, personId, text, entry.id)}
    context={null}
    label={strings.viewer.askLabel(journalerName)}
    placeholder={strings.viewer.askPlaceholder}
    submitLabel={strings.viewer.askSubmit}
    testId="viewer-followup"
  />
  ```
  `context={null}` and the default `onfanout={null}` are what produce the plain box: no
  variable helper, no preview, and a fan-out template is refused client-side with the
  component's existing `blocked` copy before it can be sent.
- On success, show `strings.viewer.askSent` as a `role="status"` line (§13: loud warm success,
  quiet failure) and keep the composer open — asking a second thing is normal.
- The composer already keeps typed text on failure; do not add any clearing of its own.
- `personId` comes from `readAuth(db)`, which the layout already loads; pass it down as a prop
  rather than re-reading it per page.
- Keep `?about=` handling on `/ask` working (phase 5 shipped that link and it may be
  bookmarked): the Ask page reads the query parameter and pre-selects the entry, rendering the
  entry's heading above the box so it is obvious what is being asked about.

### Step 5 — The Ask tab
**Model:** opus — two responsibilities on one screen (compose + review), and §7's one-primary-action rule has to be honoured by layout, not by hope.

New file `frontend/src/routes/(viewer)/ask/+page.svelte`:

- **Primary action, first and above the fold**: a journal picker (only when more than one
  journal is reachable — reuse the layout's selection) and the same `PromptComposer` with
  `context={null}` and no `about_entry_id`, producing a `custom` question.
- If `?about=<entryId>` is present, resolve it from the mirror, render its heading above the
  box, and pass it to `askQuestion` so a bookmarked follow-up link behaves like the inline one.
- **Below a clear separator**: "Questions you've asked" — `mergeAsks(await myAsks(db, personId),
  await listAsks().catch(() => []))` rendered with `askStatusLabel`. An `answered` item with a
  resolved entry is a full-width link to `/entries/{id}`; an `answered-unresolved` one is
  plain text with no link and no hint. Empty state teaches (§18).
- The `listAsks()` failure path is a plain `catch(() => [])`: offline, the list still renders
  from the mirror with everything reading "waiting" or "answered" without a link.

### Step 6 — The Family tab for a journaler who also views
**Model:** sonnet — a conditional tab in existing markup, fully specified, with a component test naming both states.

`frontend/src/routes/(journaler)/+layout.svelte`:

- Read `readAuth(db)` on mount for `has_grants` (added to `CachedAuth` in phase 5).
- When `has_grants` is true, render a **fifth** tab after "My Journal": `Family` → `/feed`,
  with the same markup, icon treatment, and `min-h-touch-lg` as its siblings.
- Add a comment recording the decision: the tab's presence is a property of the *person*, not
  of the current screen, so it never appears or disappears between visits — §10.
- The `(viewer)` layout needs no reciprocal change: a Journaler arriving at `/feed` is inside
  the viewer group and its tab bar already offers Home / Journal / Ask. Add a "Back to my
  journal" link in the viewer header **only when `has_own_journal`** so they are never stranded.

## Tests

### Vitest — pure logic

| Test name | Setup | Expected result |
|---|---|---|
| `viewer/asks.test.ts::waiting when the prompt is in the pile` | mirror prompt `state: 'pile'`, no server row | `{kind: 'waiting'}` |
| `…::answered with a readable answer links to it` | server `Ask` with `answer_entry_id: 'e1'` | `{kind: 'answered', entryId: 'e1'}` |
| `…::answered privately never yields an entry id` | mirror prompt `state: 'answered'`, server `Ask` with `answered: false, answer_entry_id: null` | `{kind: 'answered-unresolved'}`; the returned object has no entry id on any branch |
| `…::offline answered question is unresolved, not waiting` | mirror `state: 'answered'`, `resolved: undefined` | `{kind: 'answered-unresolved'}` |
| `…::a just-typed offline question still appears` | mirror row present, `resolved: []` | included in `mergeAsks` output |
| `…::askStatusLabel never names an entry` | each status | copy contains no id and no title |
| `journaler/promptDisplay.test.ts::promptAttribution names the asker` | `author_display_name: 'Ruth'` | `'From Ruth'` |
| `…::promptAttribution is null without a name` | `author_display_name: null` | `null` (caller falls back to `promptSourceLabel`) |

### Component tests

| Test name | Setup | Expected result |
|---|---|---|
| `NotificationBell shows an unread count` | two notifications, one read | badge reads 1 |
| `NotificationBell renders nothing loud when the fetch fails` | `listNotifications` rejects | bell present, no badge, no error text, no thrown error |
| `NotificationBell empty state` | `[]` | panel shows `bellEmpty` copy |
| `NotificationBell entry links carry the entry id` | one notification | link `href` ends `/entries/{entry_id}` |
| `entry page composer is the plain box` | render the reading view | no `viewer-followup-variables` and no `viewer-followup-preview` in the DOM |
| `entry page composer sends about_entry_id` | type + submit | `askQuestion` called with the entry's id as the 4th argument |
| `entry page keeps the text on failure` | `askQuestion` rejects | textarea still holds the typed words; a `role="status"` line is shown |
| `ask page lists a private answer without a link` | one `answered-unresolved` item | rendered as text; `queryByRole('link')` finds nothing for that row |
| `ask page renders offline from the mirror alone` | `listAsks` rejects, `myAsks` returns two | both rows shown, both "waiting"/"answered" without links |
| `journaler layout hides Family without grants` | `has_grants: false` | four tabs |
| `journaler layout shows Family with grants` | `has_grants: true` | five tabs, the fifth linking to `/feed` |
| `questions page shows From Ruth` | pile prompt with `author_display_name: 'Ruth'` | attribution line rendered above the question text |

## Verification

```bash
cd frontend && npm run test:unit -- --run
cd frontend && npm run check
cd frontend && npm run lint
cd frontend && npm run build

cd backend && uv run pytest -n auto     # unchanged; confirms nothing in this phase drifted the API
```

Manual smoke: with two browser profiles, have Mary publish an entry, Ruth ask a follow-up from
the reading view, confirm it appears in Mary's Questions tab labelled "From Ruth", have Mary
answer and publish, and confirm Ruth's bell shows 1 and links to the answer. Then repeat with
"Keep this private" and confirm Ruth's bell stays empty and her Ask tab shows the question as
answered **with no link**.
