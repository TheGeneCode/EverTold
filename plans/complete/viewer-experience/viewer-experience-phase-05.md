# Plan: Viewer Experience — Phase 5: Viewer shell, feed, and reading view

## Notes for future plans (from phase 4, as implemented)

- **The journal cache is boot-path work, and phase 4 did not wire it.** `putJournals` /
  `listMirrorJournals` exist in `sync/mirror.ts` and the Dexie `journals` store exists at
  `version(4)`, but nothing calls `putJournals` yet. Phase 5's feed/switcher must refresh it
  from `GET /api/journals` on boot, or the store stays empty and the offline feed renders
  nothing.
- **`askQuestion(journalId, personId, text, aboutEntryId)` takes an explicit `personId`.** It
  does not read the session itself, unlike `composePrompt`. Pass the signed-in person's id
  from the caller — an optimistic row with the wrong author disappears from `myAsks` the
  moment the real row arrives.
- **`MirrorJournal` is `export type MirrorJournal = Journal`**, not an interface. ESLint's
  no-empty-object-type rule rejects the empty-`extends` form; keep the alias if the type ever
  needs re-exporting.
- **`docs/ARCHITECTURE.md`'s "Prompts pull Journaler-only" line was already corrected** to
  Journaler-or-author during phase 4 (a false security invariant should not sit in docs for
  three phases). Phase 7 should verify rather than re-edit it.
- **`myAsks` orders `created_at desc, id desc`**, matching the server's `list_asks` exactly.
  Any new mirror list that has an online twin should tiebreak the same way — a
  `created_at`-only sort lets the offline and online lists disagree on same-millisecond rows.
- **A revoked grant does not stop a person mirroring their own past asks.** The `or_`'s author
  arm deliberately skips `_reachable_journal_ids` (their own text tells them nothing new);
  the entry arm still stops at revocation. If a phase needs asks to vanish on revocation, that
  is a deliberate change to `pull`, not a bug fix.
- **`pytest-xdist` is not installed** — `uv run pytest -n auto` fails. Use plain
  `uv run pytest` (full backend suite is ~4 minutes).

## Phase Context

Phase 5 of 7. Phases 1–4 built the whole server surface and brought Viewer asks into the
offline sync path. Nothing is on screen yet: a Viewer who claims a link still lands on the
root health placeholder (`routes/+page.svelte`), which `session.ts::landingRouteFor` documents
as a phase-8 placeholder in its own docstring. This phase gives them an app — a shell, a warm
Home feed, a per-journal list, and a reading view built for elderly eyes.

Run this after `viewer-experience-phase-04.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

`docs/UX-PRINCIPLES.md` §22 is explicit that these screens bind exactly as hard as the
Journaler's: siblings and spouses are often elderly too. So: ≥18px base type honouring the XL
toggle, ≥48px targets with the primary action ≥56px and full-width, a persistent bottom tab
bar with worded labels, one primary action per screen, no hover-only or swipe affordances,
kind failure copy that never blocks. The `(journaler)` layout is the working example of every
one of those; this phase's layout is its sibling.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Tab bar, safe-area inset, help footer, XL-type bootstrap | `frontend/src/routes/(journaler)/+layout.svelte` |
| Text-size preference | `frontend/src/lib/journaler/prefs.ts::applyTextSize`, `::readTextSize` |
| Help contact | `frontend/src/lib/api/auth.ts::fetchHelpContact` |
| Mirror reads (all reads are mirror-only) | `frontend/src/lib/sync/mirror.ts::listMirrorEntries`, `::getMirrorEntry`, `::listMirrorJournals`, `::putJournals` |
| Entry card copy helpers | `frontend/src/lib/journaler/entryDisplay.ts::entryHeading`, `::entryPreview` |
| The memory-date copy to extract and share | `frontend/src/routes/(journaler)/entries/[id]/+page.svelte:33-47` (currently inline) |
| Memory-date strings | `frontend/src/lib/strings.ts::memoryDate` (L446) |
| Landing decision (pure; the layout navigates) | `frontend/src/lib/session.ts::landingRouteFor`, `::decideLandingRoute` |
| Cached identity across offline boots | `frontend/src/lib/sync/session.ts::CachedAuth`, `::rememberAuth`, `::readAuth` |
| Boot gate that calls the landing decision | `frontend/src/routes/+layout.svelte:89-105` (`routeFromRoot`) |
| Pure-logic module conventions to copy | `frontend/src/lib/journaler/entryDisplay.ts`, `frontend/src/lib/admin/audiences.ts` |
| Svelte 5 component test setup | `frontend/src/lib/components/test-setup.ts`, e.g. `PromptComposer.svelte.test.ts` |

## Approach

All logic that can be pure is pure, in a new `frontend/src/lib/viewer/` module mirroring how
`lib/journaler/` is organised — the Svelte files stay thin and every rule gets a Vitest test
with no DOM.

The feed reads **from the mirror**, not from a new endpoint: `pull()` already delivers exactly
the entries a Viewer may see, so Home is a Dexie query plus a sort, and it works offline
identically to online. "New since last visit" is a single stored watermark over `Entry.rev` —
`rev` is a monotonic global counter, so one number per person answers "what have I not seen"
without a server round trip. It lives in Dexie `meta`, which is what "read state tracked
locally per device" means.

A Viewer's own journal (if they also write one) is excluded from the family feed: they wrote
those entries, and a feed line saying "you wrote about your wedding" is noise.

The memory-date summary currently lives inline in the Journaler's read page. It is moved into
`entryDisplay.ts::memoryDateSummary` and both pages call it — the zero-duplication rule, and
it also means the fuzzy-date copy can only ever be changed in one place.

**Rejected:** a `/feed` endpoint. It would be a second read path that has to re-derive
`visible_entry_filter`, and it would break "reads are mirror-only" — the rule that makes
offline the same code path rather than a degraded mode.

## Implementation Steps

### Step 1 — Extract the shared memory-date copy
**Model:** sonnet — a pure move plus one call-site swap; `entryDisplay.test.ts` extension names every branch.

`frontend/src/lib/journaler/entryDisplay.ts`, add:

```ts
/**
 * When the memory happened, in the fuzzy-friendly words the writer chose — "around 1972",
 * "in her childhood", "sometime in 1955–1961".
 *
 * Lives here rather than in either read page because both the Journaler's and the Viewer's
 * reading views show it, and a memory date that reads one way to the writer and another way
 * to their family would be its own small betrayal of §13's truth-telling rule.
 */
export function memoryDateSummary(entry: Entry): string {
	const { occurred_precision, occurred_start, occurred_end, era_label } = entry;
	if (occurred_precision === 'era' && era_label) return strings.memoryDate.summaryEra(era_label);
	if (occurred_precision === 'exact' && occurred_start)
		return strings.memoryDate.summaryExact(new Date(occurred_start).toLocaleDateString());
	if (occurred_precision === 'year' && occurred_start)
		return strings.memoryDate.summaryYear(new Date(occurred_start).getUTCFullYear());
	if (occurred_precision === 'range' && occurred_start && occurred_end)
		return strings.memoryDate.summaryRange(
			new Date(occurred_start).getUTCFullYear(),
			new Date(occurred_end).getUTCFullYear()
		);
	return strings.memoryDate.summaryUnknown;
}
```

Replace the inline `occurred` derivation in
`frontend/src/routes/(journaler)/entries/[id]/+page.svelte:33-47` with
`const occurred = $derived(entry === null ? null : memoryDateSummary(entry));`.

### Step 2 — Viewer read state (per device)
**Model:** sonnet — small and fully specified, with a named test per branch.

New file `frontend/src/lib/viewer/readState.ts`:

```ts
import { type EvertoldDb } from '$lib/sync/db';

/**
 * How much of the family's writing this device has already shown its owner.
 *
 * One number, not a set of ids: `rev` is a single monotonic server counter (ARCHITECTURE
 * §Sync), so "everything at or below this rev has been seen" answers the whole question. Per
 * device by design — the phase-8 requirement says read state is local, and it means a shared
 * iPad does not mark Grandad's entries read because his wife looked at them on her phone.
 *
 * Stored in `meta`, which `wipeMirror` deliberately leaves alone: a re-pull rebuilds the
 * entries, and re-announcing three months of family writing as "new" would be worse than
 * useless.
 */
export const SEEN_REV_KEY = 'viewer_seen_rev';

export async function readSeenRev(db: EvertoldDb): Promise<number> {
	const row = await db.meta.get(SEEN_REV_KEY);
	return typeof row?.value === 'number' ? row.value : 0;
}

/**
 * Raise the watermark. Never lowers it: two tabs settling in either order, or a stale page
 * finishing after a fresh one, must not resurrect entries as "new".
 */
export async function markSeen(db: EvertoldDb, rev: number): Promise<void> {
	const current = await readSeenRev(db);
	if (rev > current) await db.meta.put({ key: SEEN_REV_KEY, value: rev });
}
```

### Step 3 — Feed composition (pure)
**Model:** opus — the "what counts as mine" and "what counts as new" rules are the ones a wrong guess makes subtly wrong forever.

New file `frontend/src/lib/viewer/feed.ts`:

```ts
import type { MirrorEntry, MirrorJournal } from '$lib/sync/db';
import { entryHeading, entryPreview } from '$lib/journaler/entryDisplay';
import { strings } from '$lib/strings';

export interface FeedItem {
	readonly entryId: string;
	readonly journalId: string;
	/** "Mary wrote about her wedding" — already a sentence, ready to render. */
	readonly headline: string;
	readonly preview: string;
	/** "Tuesday", "12 March" — a *written* date, not the memory's date. */
	readonly when: string;
	readonly isNew: boolean;
}

/**
 * The family feed: everything this person can read, newest-written first, warm rather than
 * administrative.
 *
 * Journals this person writes themselves are excluded. Their own entries reach them through
 * My Journal, and a feed line telling somebody what they wrote last Tuesday is noise — the
 * feed is for hearing *from* family.
 *
 * Drafts and trash cannot appear: `pull` only ever mirrors what `visible_entry_filter` lets
 * through, and a Viewer's branch of that predicate excludes both. This function therefore
 * makes no visibility decision of its own, deliberately — there is exactly one predicate and
 * it lives on the server.
 */
export function feedItems(
	entries: readonly MirrorEntry[],
	journals: readonly MirrorJournal[],
	viewerPersonId: string,
	seenRev: number,
	now: Date = new Date()
): FeedItem[] {
	const byId = new Map(journals.map((journal) => [journal.id, journal]));
	return entries
		.filter((entry) => {
			const journal = byId.get(entry.journal_id);
			return (
				journal !== undefined &&
				journal.journaler_person_id !== viewerPersonId &&
				entry.is_deleted === 0 &&
				entry.status === 'published'
			);
		})
		.sort((a, b) =>
			a.created_at === b.created_at
				? b.id.localeCompare(a.id)
				: b.created_at.localeCompare(a.created_at)
		)
		.map((entry) => {
			const journal = byId.get(entry.journal_id)!;
			return {
				entryId: entry.id,
				journalId: entry.journal_id,
				headline: strings.viewer.feedHeadline(
					journal.journaler_display_name,
					entryHeading(entry)
				),
				preview: entryPreview(entry, 140),
				when: relativeDay(entry.created_at, now),
				isNew: entry.rev > seenRev
			};
		});
}

/** How many unseen items the badge shows. Counts the same set `feedItems` renders. */
export function newCount(items: readonly FeedItem[]): number {
	return items.filter((item) => item.isNew).length;
}

/**
 * "Today" / "Yesterday" / "Tuesday" / "12 March" / "12 March 2023".
 *
 * Warm, not precise (§9). Anything inside the last week gets a weekday name because that is
 * how people actually talk about recent things; older than that gets a date, and older than
 * this year gets a year so "12 March" can never mean four years ago.
 */
export function relativeDay(iso: string, now: Date = new Date()): string { /* … */ }
```

`relativeDay` is implemented with `Intl.DateTimeFormat` (`{ weekday: 'long' }`,
`{ day: 'numeric', month: 'long' }`, `{ day: 'numeric', month: 'long', year: 'numeric' }`) and
compares calendar days, not elapsed milliseconds — 11pm yesterday to 1am today is "Yesterday",
not "Today".

### Step 4 — Strings
**Model:** haiku — a bulk copy block, fully specified in shape; `npm run check` catches a missing key at every call site.

`frontend/src/lib/strings.ts`, add a `viewer` block alongside `journaler` (L192), in the same
style — plain, warm, no jargon (§9: "question" not "prompt", "your family can read this" not
"audience"):

```
viewer: {
  tabHome, tabJournal(name), tabAsk,
  feedTitle, feedEmpty, feedEmptyHint, feedNewBadge(n),
  switcherLabel, switcherAll,
  readAskAction(name),          // "Ask Mary about this"
  readSparkedBy,                // "She was answering:"
  journalTitle(name), journalEmpty(name),
  askTitle, askLabel(name), askPlaceholder, askSubmit, askSent,
  asksHeading, askWaiting, askAnswered(name), askOpenAnswer,
  bellLabel, bellEmpty, bellAnswered(name), bellMarkAll,
  loading, offlineNote
}
```

Anything phase 6 needs (`ask*`, `bell*`) is authored here so the two phases do not both edit
the same block.

### Step 5 — Landing route sends a Viewer to their app
**Model:** opus — the boot gate is the one place a mistake strands someone at a blank page with no way out; `session.test.ts` and `viewer-landing.spec.ts` both assert against it.

`frontend/src/lib/session.ts`:

- `export type LandingRoute = '/admin' | '/home' | '/feed' | '/';`
- `LandingFacts` gains `has_grants: boolean`.
- `landingRouteFor` becomes:
  ```ts
  export function landingRouteFor(facts: LandingFacts): LandingRoute {
  	if (facts.is_steward) return '/admin';
  	if (facts.has_own_journal) return '/home';
  	// A Viewer's own app, as of phase 8. `/` stays the answer for somebody with neither a
  	// journal nor a grant — a person a Steward created but has not yet given anything to see.
  	// Sending them to an empty feed would look broken; the root page at least explains itself.
  	return facts.has_grants ? '/feed' : '/';
  }
  ```
- `decideLandingRoute(person, journals)` passes
  `has_grants: journals.some((j) => j.journaler_person_id !== person.id)`.
- Update the docstring, which currently says a Viewer "stays on the root page rather than
  being bounced somewhere that does not exist yet".

`frontend/src/lib/sync/session.ts`: add `has_grants: boolean` to `CachedAuth` so the offline
boot path can make the same decision. `frontend/src/routes/+layout.svelte::identity` populates
it from the same `journals` array it already fetches, and `routeFromRoot` passes it through.
`readAuth` must tolerate an older cached row without the field — default it to `false` rather
than crashing a returning device.

### Step 6 — The Viewer shell
**Model:** opus — layout, focus order, `aria-current`, and the switcher's keyboard behaviour; axe-core (phase 7) will catch some of this, but not tab-order or label quality.

New file `frontend/src/routes/(viewer)/+layout.svelte`, built on the `(journaler)` layout:

- `onMount`: `applyTextSize(readTextSize(), document.documentElement)` (same XL-flash reasoning),
  `fetchHelpContact()` with the same swallow-and-render-nothing catch, and a
  `listJournals()` → `putJournals(db, …)` refresh whose failure falls back to
  `listMirrorJournals(db)` (offline boot must still name the journal in the tab).
- Selected journal id in a `$state`, defaulting to the first journal, persisted to
  `localStorage` via the existing `frontend/src/lib/journaler/storage.ts` helper so the tab
  label does not change between visits (§10).
- Bottom tab bar, three tabs, worded labels + the same 24px stroke icons:
  `Home` → `/feed`, `⟨Name⟩'s Journal` → `/journals/{selectedId}`, `Ask` → `/ask`.
- A journal switcher **only when the person can see more than one journal** — a native
  `<select>` with a visible `<label>`, min 48px, placed in the header next to the bell slot.
  One journal is the common case and must not show an empty control (§19).
- A `<slot>`-equivalent `{@render children()}` inside `<main class="mx-auto w-full max-w-2xl px-4 pb-40">`,
  and the same fixed bottom region with `pb-[env(safe-area-inset-bottom)]`.
- Reserve the bell's position in the header now (an empty `<div>` with the eventual test id);
  phase 6 fills it. §10 forbids controls appearing in new places between visits, and shipping
  the slot empty for one phase is cheaper than moving the header later.

### Step 7 — Home feed, journal list, and reading view
**Model:** opus — three screens where the copy, the empty states, and the single-primary-action rule are the deliverable, not incidental.

- `frontend/src/routes/(viewer)/feed/+page.svelte`
  Loads `listMirrorEntries` across every reachable journal (call it per journal id from
  `listMirrorJournals`, or add a `listAllMirrorEntries(db)` helper — prefer the helper),
  `listMirrorJournals`, `readSeenRev`, then renders `feedItems(...)`. On mount, after the
  first render settles, `markSeen(db, maxRev)` so the badge clears once they have actually
  looked. Each item is a full-width link card ≥56px with the headline, preview and `when`;
  a `strings.viewer.feedNewBadge` chip on new ones. Empty state teaches (§18): "Nothing new
  from Mary yet — her journal is here whenever you'd like to read it," with a link to the
  journal tab, never a blank list.

- `frontend/src/routes/(viewer)/journals/[id]/+page.svelte`
  `listMirrorEntries(db, id)` — the same call My Journal makes — rendered as dated cards with
  `entryHeading` / `entryPreview` / `memoryDateSummary`. Title from the mirrored journal.

- `frontend/src/routes/(viewer)/entries/[id]/+page.svelte`
  `getMirrorEntry(db, id)`; a miss renders the same kind not-found copy the Journaler's page
  uses ("A miss is 'not in this device's mirror'"). Renders, in order: the sparking question
  when `answered_prompt_text` is non-null (as quiet context above the title, prefixed with
  `strings.viewer.readSparkedBy`), the title at `text-2xl`, the memory date via
  `memoryDateSummary`, then the body at `text-lg leading-relaxed whitespace-pre-wrap` — the
  same `pre-wrap` reasoning as the Journaler's page, so paragraph breaks survive.
  **One primary action**: a full-width ≥56px "Ask ⟨Name⟩ about this" button. In this phase it
  navigates to `/ask?about={entryId}`; phase 6 replaces the target with the inline composer.
  No trash, no edit, no share — a Viewer owns none of those.

## Tests

### Vitest

| Test name | Setup | Expected result |
|---|---|---|
| `viewer/feed.test.ts::excludes the viewer's own journal` | entries in Mary's journal and in the viewer's own | only Mary's items |
| `…::sorts newest written first with an id tiebreak` | two entries sharing `created_at` | deterministic order, higher id first |
| `…::marks unseen entries new` | `seenRev = 5`, entries at rev 4/5/6 | only rev 6 is `isNew`; `newCount` is 1 |
| `…::drops entries whose journal is not cached` | entry referencing an unknown journal id | omitted, no throw |
| `…::excludes drafts and soft-deleted rows` | mirror holds one of each | omitted (belt-and-braces: the server should never send them) |
| `…::headline names the journaler` | Mary's entry titled "The wedding" | `feedHeadline('Mary', 'The wedding')` |
| `…::untitled entry still reads as a sentence` | entry with `title: null` | uses `entryHeading`'s untitled copy, not an empty string |
| `…::relativeDay boundaries` | 23:59 yesterday, 00:01 today, 6 days ago, 8 days ago, last year | Yesterday / Today / weekday / date / date-with-year |
| `viewer/readState.test.ts::defaults to zero` | empty `meta` | `0` |
| `…::never lowers the watermark` | `markSeen(10)` then `markSeen(4)` | stays `10` |
| `…::survives wipeMirror` | `markSeen(10)`, `wipeMirror`, read | still `10` |
| `session.test.ts::a viewer lands on /feed` | `{is_steward: false, has_own_journal: false, has_grants: true}` | `'/feed'` |
| `…::a journaler who also views still lands on /home` | `has_own_journal: true, has_grants: true` | `'/home'` |
| `…::a person with nothing lands on /` | all false | `'/'` |
| `…::a steward outranks everything` | `is_steward: true, has_grants: true` | `'/admin'` |
| `journaler/entryDisplay.test.ts::memoryDateSummary` | one case per `occurred_precision` incl. `range` and a `null` `era_label` with `precision: 'era'` | matches the `strings.memoryDate.*` output; the era-with-no-label case falls through to `summaryUnknown` rather than rendering "around null" |

### Component tests (Svelte, via `frontend/src/lib/components/test-setup.ts`)

| Test name | Setup | Expected result |
|---|---|---|
| `(viewer) layout renders three worded tabs` | one journal | Home / ⟨Name⟩'s Journal / Ask, each with a text label, `aria-current` on the active one |
| `layout hides the switcher for a single journal` | one journal | no `<select>` in the DOM |
| `layout shows a labelled switcher for two journals` | two journals | one `<select>` with an associated `<label>` |
| `reading view shows the sparking question` | entry with `answered_prompt_text` | context line present, above the title |
| `reading view omits the context line when nothing sparked it` | `answered_prompt_text: null` | line absent (not an empty element) |
| `reading view offers exactly one primary action` | any entry | one `min-h-touch-lg` full-width button, and no edit/trash controls |

## Verification

```bash
cd frontend && npm run test:unit -- --run
cd frontend && npm run check          # TS strict, incl. the widened LandingRoute union
cd frontend && npm run lint
cd frontend && npm run build          # adapter-static must still produce a valid SPA fallback

cd backend && uv run pytest -n auto   # unchanged, but the SPA-serving test reads the build
```

Manual smoke: run `just dev` (or the project's dev target), claim a Viewer link in a private
window, and confirm the browser lands on `/feed` rather than the health placeholder; then in
devtools set the network to Offline, reload, and confirm the feed and an already-opened entry
still render.
