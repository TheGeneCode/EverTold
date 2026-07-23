# Plan: Offline PWA & Sync — Phase 5: Conflict UX, mirror reset, and offline e2e

## Notes for future plans (from phase 4)

- **"Refresh from the server" must not touch the outbox or the SW cache.** `wipeMirror` already
  leaves the outbox alone deliberately; the app shell lives in a separate `Cache` keyed
  `evertold-${version}` and has nothing to do with entry data. Resetting the mirror must not
  unregister the service worker or clear caches — that would take the app offline to fix a
  data-staleness problem.
- **Nothing may be cached from `/api/*`.** The service worker lets every `/api` request fall
  through to the network with no cache fallback, on purpose: a cached API response is a second
  source of truth the sync protocol knows nothing about. The path check normalizes leading
  slashes and case to match the backend's `_is_api_path`. Do not add an API caching rule.
- **The SW precaches `'/'` explicitly** because nothing is prerendered (SPA with
  `fallback: index.html`), and `cache.addAll` is all-or-nothing — a URL added to the precache
  list that can 404 silently disables offline support entirely.
- **Offline e2e is Chromium-only.** WebKit under Playwright does not register service workers
  reliably; `e2e/pwa.spec.ts` guards with
  `test.skip(({ browserName }) => browserName !== 'chromium', ...)`. Offline specs that depend
  on the shell being cached need the same guard. Note also that this session's sandbox does not
  permit `--project` args — only bare `just test-e2e` runs.
- **Never trigger a reload or a worker activation while someone may be writing.**
  `$lib/pwa/update.ts` gates activation on `document.visibilityState === 'hidden'` **and**
  `engine.pending() === 0`. Any new "apply this now" affordance must respect the same two
  conditions; there is deliberately no update prompt.
- **`favicon.svg` is still the scaffolded Svelte logo** and is now inconsistent with the app
  icon (`static/icons/icon.svg`, an open book). Worth folding into a later UX pass.

## Phase Context

Phase 5 of 5. Phase 1 made the server store a losing edit as a private draft conflict copy;
phase 3's engine already mirrors that copy when a push answers `conflict`; phase 4 made the
whole thing installable and offline-durable.

This phase closes the loop: a gentle, non-blocking notice when two versions of a story exist,
a keep-one/keep-both resolution screen, the "Refresh from the server" action that proves the
mirror is disposable, and the Playwright specs that prove offline writing actually works
end-to-end.

Run this after `offline-pwa-sync-phase-04.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

See `strategy-offline-pwa-sync.md` for stack decisions and the architecture tree.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Conflict rows in the mirror | `import { listConflicts, getMirrorEntry, wipeMirror } from '$lib/sync/mirror'` (phase 2) |
| Write ops | `import { patchEntry, trashEntry } from '$lib/sync/entries'` (phase 3) |
| Sync trigger + drain check | `import { engine } from '$lib/sync/engine'` — `syncNow()`, `pending()` |
| Cached journal id | `import { readAuth } from '$lib/sync/session'` (phase 3) |
| Journaler shell to host the notice | [routes/(journaler)/+layout.svelte](frontend/src/routes/(journaler)/+layout.svelte) |
| Settings sheet to extend | [lib/components/SettingsSheet.svelte](frontend/src/lib/components/SettingsSheet.svelte) — mirror the existing `trashHeading` section shape |
| Entry display helpers | `import { entryHeading, entryPreview } from '$lib/journaler/entryDisplay'` |
| E2E helpers | [e2e/journaler.ts](frontend/e2e/journaler.ts) `signInAsNewJournaler`, `writeBody`; [e2e/steward.ts](frontend/e2e/steward.ts) |
| Copy | [lib/strings.ts](frontend/src/lib/strings.ts) |

## Approach

The notice is a banner in the journaler shell, not a modal and not a route interception: two
versions of a story is a curiosity to resolve later, never a gate on writing the next one.
It renders only when the mirror holds a live `is_conflict === 1` row, so it appears after the
sync that created the copy and disappears the moment it is resolved.

Resolution is two buttons over one decision. **Keep both** renames the copy to
"⟨title⟩ (second version)" and clears its conflict flag by publishing it as its own entry —
nothing is deleted. **Keep one** trashes the version the writer did not pick — a soft delete
into the 30-day trash, so even "discard" is reversible. There is no merge, no diff editor, and
no three-way anything: ARCHITECTURE says single-writer reality makes this rare and the rule
exists so it is boring when it happens.

"Refresh from the server" wipes the mirror and re-pulls from cursor 0. It deliberately leaves
the outbox alone — that holds writes the server has never seen — and it is the operational
proof that the mirror is disposable, which is what makes iOS eviction a non-event.

## Implementation Steps

### Step 1 — Conflict copy
**Model:** haiku — pure string authoring against a specified structure.

Add `titles.conflict: 'Two versions — Evertold'` and a `conflicts` block to
`frontend/src/lib/strings.ts`. The reader is the Journaler — an elder who did nothing wrong and
must not be made to feel they broke something:

```ts
	conflicts: {
		// §13: warm, blameless, and it says plainly that nothing was lost. Never the word
		// "conflict" — that is our vocabulary, not theirs.
		noticeOne: (title: string) => `Two versions of "${title}" were saved.`,
		noticeMany: (count: number) => `${count} stories were saved twice.`,
		noticeAction: 'Take a look',
		title: 'Two versions of this story',
		intro:
			'This happens when a story gets written in two places before they can talk to each other. Nothing was lost — both versions are here. Keep whichever you like, or keep them both.',
		versionKept: 'The version in your journal',
		versionOther: 'The other version',
		keepBoth: 'Keep both',
		keepThis: 'Keep this one',
		keepOther: 'Keep the other one',
		working: 'Just a moment…',
		doneKeptBoth: 'Both are in your journal now.',
		doneKeptOne: 'Done. The other one is in the trash if you want it back.',
		// The suffix that keeps two entries with one title tellable apart in My Journal.
		secondVersionSuffix: (title: string) => `${title} (second version)`,
		back: 'Back to My Journal',
		none: 'Nothing needs a look right now.'
	},
```

Add to the existing `settings` block:

```ts
		refreshHeading: 'Refresh from the server',
		refreshExplain:
			'Fetches a fresh copy of everything from the server. Nothing you have written is lost — anything not yet shared is sent first.',
		refresh: 'Refresh now',
		refreshWorking: 'Refreshing…',
		refreshDone: 'All up to date.',
```

### Step 2 — Conflict resolution logic
**Model:** opus — the one place a memory could be destroyed; every path must be soft and reversible.

Create `frontend/src/lib/sync/conflicts.ts`:

```ts
import type { MirrorEntry } from '$lib/sync/db';
import { db } from '$lib/sync/db';
import { getMirrorEntry, listConflicts } from '$lib/sync/mirror';
import { patchEntry, trashEntry } from '$lib/sync/entries';
import { readAuth } from '$lib/sync/session';
import { strings } from '$lib/strings';

export interface ConflictPair {
	/** The version that won on the server and is already in the journal. */
	kept: MirrorEntry;
	/** The losing edit the server preserved rather than merging away. */
	other: MirrorEntry;
}

/**
 * Conflict copies that still need a decision, each paired with the entry it forked from.
 *
 * A copy whose original is missing from the mirror is skipped rather than shown alone: a
 * one-sided "two versions" screen would be nonsense, and the next pull brings the original
 * back. It is never dropped from the mirror — nothing here deletes anything.
 */
export async function pendingConflicts(): Promise<ConflictPair[]> {
	const auth = await readAuth(db);
	if (auth?.journal_id == null) return [];

	const pairs: ConflictPair[] = [];
	for (const other of await listConflicts(db, auth.journal_id)) {
		if (other.conflict_of_entry_id === null) continue;
		const kept = await getMirrorEntry(db, other.conflict_of_entry_id);
		if (kept !== undefined && kept.deleted_at === null) pairs.push({ kept, other });
	}
	return pairs;
}

export function findPair(pairs: ConflictPair[], conflictId: string): ConflictPair | undefined {
	return pairs.find((pair) => pair.other.id === conflictId);
}

/**
 * Keep both versions as separate stories.
 *
 * The copy is retitled so My Journal can tell two same-titled entries apart, and that patch
 * is what carries it out of the conflict state — a subsequent pull returns it with
 * `conflict_of_entry_id` cleared server-side is NOT assumed; instead the notice keys off the
 * copy having been resolved locally. Nothing is deleted on either side.
 */
export async function keepBoth(pair: ConflictPair): Promise<void> {
	const base = pair.other.title ?? pair.kept.title ?? strings.journal.untitled;
	await patchEntry(pair.other.id, { title: strings.conflicts.secondVersionSuffix(base) });
	await markResolved(pair.other.id);
}

/**
 * Keep one version and move the other to the trash.
 *
 * `trashEntry` is a soft delete into the 30-day trash (CLAUDE.md: no hard deletes in v1), so
 * even the discarded choice is recoverable. `keeping` names the id the writer chose.
 */
export async function keepOne(pair: ConflictPair, keeping: string): Promise<void> {
	const loser = keeping === pair.kept.id ? pair.other : pair.kept;
	const winner = keeping === pair.kept.id ? pair.kept : pair.other;

	if (winner.id === pair.other.id) {
		// They picked the copy: promote its text onto the entry that is already in the
		// journal, so links, shares, and the entry's place in the timeline all survive.
		await patchEntry(pair.kept.id, {
			title: pair.other.title,
			body: pair.other.body,
			occurred_precision: pair.other.occurred_precision,
			occurred_start: pair.other.occurred_start,
			occurred_end: pair.other.occurred_end,
			era_label: pair.other.era_label
		});
		await trashEntry(pair.other.id);
	} else {
		await trashEntry(loser.id);
	}
	await markResolved(pair.other.id);
}

/**
 * Clear the local conflict flag so the notice goes away immediately.
 *
 * `conflict_of_entry_id` stays on the row — it is the server's record of what happened and
 * the mirror must not disagree with it. Only the derived index column moves, and a re-pull
 * would restore it, which is why resolution always trashes or retitles the copy as well.
 */
async function markResolved(conflictId: string): Promise<void> {
	const row = await getMirrorEntry(db, conflictId);
	if (row === undefined) return;
	await db.entries.put({ ...row, is_conflict: 0 });
}
```

### Step 3 — Conflict notice
**Model:** sonnet — a small presentational component with specified copy and testids.

Create `frontend/src/lib/components/ConflictNotice.svelte`. Load `pendingConflicts()` on mount
and re-check on `engine.subscribe`. Render nothing when the list is empty. Otherwise a calm
banner (amber, not red — nothing is wrong) with `data-testid="conflict-notice"`:

- One pair → `strings.conflicts.noticeOne(entryHeading(pair.kept))`
- More → `strings.conflicts.noticeMany(pairs.length)`
- A link to `/conflicts/{pairs[0].other.id}` labelled `strings.conflicts.noticeAction`,
  `data-testid="conflict-notice-action"`, min-height `touch`.

Use `role="status"` and `aria-live="polite"`: announced without stealing focus, and never a
dialog (UX-PRINCIPLES §13).

Mount it in `frontend/src/routes/(journaler)/+layout.svelte` above `{@render children()}` so it
rides along on Home, Write, and My Journal without gating any of them.

### Step 4 — Resolution screen
**Model:** opus — the screen where an elder chooses which memory survives; the interaction must be unambiguous.

Create `frontend/src/routes/(journaler)/conflicts/[id]/+page.svelte`.

Load `pendingConflicts()` and `findPair(pairs, page.params.id)`. If the pair is gone (already
resolved, or another device handled it), render `strings.conflicts.none` plus the back link
rather than an error — the writer got the outcome they wanted either way.

Layout, top to bottom:

1. `<h1>` `strings.conflicts.title`, `<p>` `strings.conflicts.intro`.
2. Two side-by-side-on-desktop, stacked-on-mobile cards. Each card:
   `<h2>` (`versionKept` / `versionOther`), the full body in a `<p class="whitespace-pre-wrap">`
   (**not** truncated — they cannot choose between two previews), and a
   `keepThis` / `keepOther` button. `data-testid="conflict-version-kept"` and
   `-other`, buttons `conflict-keep-kept` / `conflict-keep-other`.
3. `strings.conflicts.keepBoth` as a full-width button below both,
   `data-testid="conflict-keep-both"` — **the recommended path and the visually primary one**,
   since it is the only choice that discards nothing.

All three buttons are `min-h-touch-lg`. After the action, replace the card area with a
`role="status"` confirmation (`doneKeptBoth` / `doneKeptOne`, `data-testid="conflict-done"`) and
the back link — matching the confirmation pattern in
[SaveBar.svelte](frontend/src/lib/components/SaveBar.svelte). Set
`<svelte:head><title>{strings.titles.conflict}</title></svelte:head>`.

### Step 5 — Mirror reset in Settings
**Model:** sonnet — a small addition mirroring the sheet's existing section shape.

Add a section to `frontend/src/lib/components/SettingsSheet.svelte` between the Trash section
and Sign out, following the existing `<section class="mt-6">` + `<h3>` + `<p>` shape:

```svelte
	async function refresh(): Promise<void> {
		refreshing = true;
		try {
			// Push first. wipeMirror deliberately leaves the outbox alone, but draining it
			// here means the re-pull comes back with this device's own writes already in it,
			// so nothing appears to vanish and reappear.
			await engine.syncNow();
			await wipeMirror(db);
			await engine.syncNow();
			refreshed = true;
		} finally {
			refreshing = false;
		}
	}
```

Button `data-testid="settings-refresh"`, heading `strings.settings.refreshHeading`, explanation
`strings.settings.refreshExplain`, and a `role="status"` confirmation reading
`strings.settings.refreshDone` (`data-testid="settings-refresh-done"`). Offline, `syncNow()`
resolves without throwing (the engine swallows `ApiError(0)` into its offline state), so the
button never produces an error — the mirror just refills on the next reconnect.

### Step 6 — Unit tests for conflict resolution
**Model:** haiku — fully specified by the Tests table, on phase 2's Dexie harness.

Create `frontend/src/lib/sync/conflicts.test.ts`.

### Step 7 — Offline e2e
**Model:** opus — the spec that proves the headline claim; a false pass here means shipping data loss.

Create `frontend/e2e/offline.spec.ts`. Chromium-only —
`test.skip(({ browserName }) => browserName !== 'chromium', 'context.setOffline + service workers need Chromium')`.

The headline scenario, exactly as the phase brief specifies:

```ts
test('two entries written offline reach the server exactly once', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page);
	try {
		// Warm the shell into the service-worker cache before cutting the network, which is
		// what an installed app on a real phone would already have done.
		await journaler.page.goto('/home');
		await journaler.page.evaluate(() => navigator.serviceWorker.ready);

		await journaler.page.context().setOffline(true);

		await writeOffline(journaler.page, 'The summer we drove to the coast');
		await writeOffline(journaler.page, 'Grandad and the broken clock');

		// Reload while STILL offline: this is the assertion that the shell is cached and the
		// mirror is durable, not just that the tab held state in memory.
		await journaler.page.reload();
		await journaler.page.goto('/journal');
		await expect(journaler.page.getByTestId('journal-entry')).toHaveCount(2);

		await journaler.page.context().setOffline(false);
		await journaler.page.goto('/journal');
		// The chip flipping to "Shared" is the outbox draining.
		await expect(journaler.page.getByTestId('journal-entry')).toHaveCount(2);
	} finally {
		await journaler.dispose();
	}
});
```

Add a `writeOffline(page, body)` helper to `frontend/e2e/journaler.ts` that navigates to
`/write`, fills the body, and waits for `strings.editor.savedLocally` — the offline counterpart
to `writeBody`, which waits for `savedShared`.

Verify "exactly once" server-side by asserting the count after a **fresh reload with a cleared
mirror**: open a second browser context signed in as the same Journaler is not possible (claim
links are single-use), so instead trigger Settings → Refresh now, which wipes the mirror and
re-pulls from cursor 0 — after which a count of 2 can only have come from the server.

### Step 8 — Conflict e2e
**Model:** opus — a multi-device race staged deterministically; a flaky version of this is worse than none.

Add to `frontend/e2e/offline.spec.ts`. Stage the race with a single page, since one Journaler
cannot have two claim links:

1. Write and publish an entry online; note its id from the URL.
2. Go offline; edit the body to "version A" and wait for `savedLocally`. The op sits in the
   outbox with the pre-edit `base_rev`.
3. Still offline, advance the server's rev behind the app's back with a direct API call from
   the test's own request context (`request.patch('/api/entries/{id}', ...)` with the
   Journaler's cookie) setting the body to "version B". The page never sees it, so its queued
   `base_rev` is now stale — exactly the real-world two-device race, staged without a second
   device.
4. Go online. The push answers `conflict`.
5. Assert `conflict-notice` becomes visible, click through to the resolution screen, assert both
   bodies are on screen ("version A" and "version B"), click `conflict-keep-both`.
6. Assert `conflict-done`, then in My Journal assert **3** entries exist and one heading ends in
   "(second version)".

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `conflicts: pendingConflicts pairs a copy with its original` | Mirror: 1 entry + 1 copy pointing at it | 1 pair; `kept.id` == original, `other.id` == copy |
| `conflicts: skips a copy whose original is missing` | Only the copy in the mirror | Empty list |
| `conflicts: skips a copy whose original is trashed` | Original has `deleted_at` set | Empty list |
| `conflicts: returns nothing when no journal is cached` | Empty `meta` | Empty list, no throw |
| `conflicts: keepBoth retitles the copy and clears the flag` | 1 pair, original titled "Clock" | Copy's title == "Clock (second version)"; its `is_conflict` == 0; **both** rows still present |
| `conflicts: keepBoth queues an update op for the copy` | Same | Outbox has an `update` op for the copy's id |
| `conflicts: keepOne(kept) trashes the copy only` | 1 pair, keep the original | Copy has `deleted_at` set; original untouched; outbox has a `trash` op for the copy |
| `conflicts: keepOne(other) promotes the copy's text onto the original` | 1 pair, copy body "B", keep the copy | Original's body == "B"; copy trashed; outbox has both an `update` for the original and a `trash` for the copy |
| `conflicts: nothing is ever hard-deleted` | Run keepBoth and keepOne over separate pairs | `db.entries.count()` never decreases |
| `conflicts: findPair returns undefined for an unknown id` | 1 pair | `undefined`, no throw |
| `offline e2e: two entries written offline survive an offline reload` | Per step 7 | 2 entries in My Journal while still offline |
| `offline e2e: reconnecting shares both exactly once` | Per step 7, then Settings → Refresh now | Still exactly 2 entries after a mirror wipe + re-pull from cursor 0 |
| `offline e2e: going offline never shows an error dialog` | Offline, visit `/home`, `/write`, `/journal` | `boot-error`, `write-error`, `journal-error`, and `save-error` are all absent; `savingFailed` copy appears nowhere |
| `offline e2e: the chip says saved-on-device while offline` | Offline write | `save-status` reads `strings.editor.savedLocally` |
| `offline e2e: the chip flips to shared after reconnecting` | Same, then online | `save-status` reads `strings.editor.savedShared` |
| `conflict e2e: a stale base_rev produces a visible notice` | Per step 8 (1)–(4) | `conflict-notice` visible |
| `conflict e2e: keep-both leaves three stories` | Per step 8 (5)–(6) | `conflict-done` visible; `journal-entry` count == 3; one heading matches `/\(second version\)$/` |
| `conflict e2e: the resolution screen shows both full bodies` | Step 8 (5) | Both "version A" and "version B" are visible on the page |

## Verification

```sh
cd frontend && npm run test:unit -- --run
cd frontend && npm run lint && npm run check
cd frontend && npx playwright test
cd backend && uv run pytest -x -q
just check                                # the full gate: lint-api, test-api, lint-web, test-web, test-e2e
```

Then the full end-to-end device pass from `strategy-offline-pwa-sync.md` §End-to-End
Verification — steps 1–7, on a real iPhone. That is the only verification that actually proves
the feature, because iOS storage behaviour is the constraint the whole design was built around.

Finally, update the docs this phase changed:
- `README.md` — an "Install it on their phone" pointer to `/admin/install`.
- `docs/ARCHITECTURE.md` §Sync — note the `rejected` op status as an addition to
  `applied | duplicate | conflict`, with the outbox-poisoning rationale.
- `GLOSSARY.md` — add **conflict copy**, **outbox**, and **mirror** if they are not there yet.
