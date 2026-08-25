# Plan: A Viewer Promoted to Journaler — Phase 3: The warm app notices

## Phase Context

Phase 3 of 3. Phase 1 made the Steward's promotion screen honest and stopped it minting a link
for somebody already signed in; phase 2 made the claim flow read and behave correctly for a
person who already has a device. Both rest on the same promise phase 1's copy now makes out
loud: *"their journal will be waiting the next time they open it."*

Today that promise is only half true. `identity()` — the one place `listJournals()` is ever
called — runs on boot and on a visit to `/`, and nowhere else. An elder's PWA never signs out
and may not be relaunched for weeks, so a promoted Viewer's already-open app keeps the facts it
booted with: no My Journal link, no journaler shell, nothing. This phase makes those facts
refresh when the app comes to the foreground, **without navigating anybody anywhere**.

Run after phases 1 and 2 — the e2e journey at the end asserts their copy.
Strategy index: `plans/viewer-becomes-journaler/strategy-viewer-becomes-journaler.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The function to lift out | `frontend/src/routes/+layout.svelte::identity` (currently line 41) |
| Its callers | `bootStatus` (line 79) and `routeFromRoot` (line 102), same file |
| The cache it writes | `frontend/src/lib/sync/session.ts` — `CachedAuth`, `readAuth`, `rememberAuth`, `adoptIdentity` |
| Journal mirror write | `frontend/src/lib/sync/mirror.ts::putJournals` |
| Why a background failure must not blank the app | `frontend/src/routes/+layout.svelte::routeAfterClaim`'s docstring (line 146) — the precedent this phase follows |
| Journaler shell facts read once at mount | `frontend/src/routes/(journaler)/+layout.svelte` — `hasGrants`/`isSteward`/`ownPersonId`/`ownJournal` (lines 44–57), seeded in `onMount` (line 84) |
| Viewer shell facts read once at mount | `frontend/src/routes/(viewer)/+layout.svelte` — `ownJournal` (line 83), inside the `onMount` IIFE (line 80) |
| Shell entry guard (unchanged by this phase) | `frontend/src/lib/shell/guard.ts::guardShell` |
| Existing shell coverage | `frontend/src/lib/journaler/journalerShell.svelte.test.ts`, `frontend/src/lib/viewer/viewerShell.svelte.test.ts` |
| e2e helpers | `frontend/e2e/steward.ts` (`signInAsSteward`), `frontend/e2e/multi-role.spec.ts` (`claimAsJournaler`, fresh-context pattern), `frontend/e2e/fixtures.ts` |

## Approach

Two moves, and one deliberate non-move.

**A reactive holder for the session facts.** Both shells call `readAuth(db)` once in `onMount`
and copy four fields into local state. Nothing re-reads them, so a mid-session change is
invisible until relaunch. `$lib/boot/authState.svelte.ts` holds the latest `CachedAuth` in a
rune, `identity()` publishes to it on every call, and the shells derive from it instead of
copying. The Dexie cache stays exactly where it is and stays the offline-boot authority — this
is a live view of the same answer, not a second copy of it.

**A foreground refresh.** `identity()` moves out of `+layout.svelte` into `$lib/boot/identity.ts`
(unchanged behaviour, now testable and importable), and gains `refreshIdentity()` — throttled,
single-flight, silent on failure — wired to `visibilitychange`. Journals carry no `rev` and
never arrive through `pull`, so this is the only mechanism that can notice a promotion, a new
grant, or a retired journal without a relaunch.

**The non-move: no navigation, ever.** A refresh that discovers a new journal must not send a
reading elder to `/home` mid-entry. It updates the facts; the shells' cross-links appear on
their own; `guardShell` re-runs at the next navigation as it always has. The converse — a
foreground refresh that reveals a *lost* surface — likewise leaves them where they are until
they navigate. Bouncing somebody out of what they are reading is the worse failure, and it is
named as out of scope in the strategy index.

Considered and rejected: polling on a timer (a request every N minutes forever, on battery, to
catch an event that happens twice in a family's life); piggybacking on the sync engine's pull
(pull is per-`rev` row sync and journals have no `rev`, so it would mean bolting an unrelated
fetch onto the sync loop); and `invalidateAll()` on refresh (these layouts use `onMount`
effects, not `load` functions — it would do nothing).

## Implementation Steps

### Step 1 — The reactive holder

**Model:** sonnet — one small new module; the `.svelte.ts` requirement is the only trap and it
is stated below.

Create `frontend/src/lib/boot/authState.svelte.ts`:

```ts
import type { CachedAuth } from '$lib/sync/session';

let current = $state<CachedAuth | null>(null);

/**
 * The session facts every shell reads, held reactively so they can change *during* a session.
 *
 * Both shells used to copy `journal_id`, `has_grants` and `is_steward` out of Dexie once in
 * `onMount` and never look again — correct for a person whose roles are fixed, wrong for the
 * one this feature is about: a Viewer given a journal while their app is open sees nothing
 * change until the PWA is relaunched, and an elder's PWA never signs out.
 *
 * A live view of the Dexie cache, not a second copy of it: `identity()` writes both, `readAuth`
 * stays the offline-boot authority, and nothing here is persisted.
 *
 * The `.svelte.ts` extension is required — runes are only compiled in `.svelte` and `.svelte.ts`
 * files, and a plain `.ts` module using `$state` fails to build. The getter/setter object is
 * required too: a bare `export let current` would export the value, not the reactive binding.
 */
export const authState = {
	get current(): CachedAuth | null {
		return current;
	},
	set(auth: CachedAuth | null): void {
		current = auth;
	}
};
```

### Step 2 — Lift `identity()` out, add the foreground refresh, wire it up

**Model:** opus — the boot path. It decides where every arriving person lands, its failure modes
are the ones documented in `routeAfterClaim` as *silent* (a background failure that blanks a
working app, or a stale `signed_in: false` that wipes a mirror holding an unsent entry), and
"memories are sacred" is the invariant a mistake here breaks. The escalated agent starts cold;
everything it needs is below.

**(a) Create `frontend/src/lib/boot/identity.ts`.** Move `identity()` out of
`frontend/src/routes/+layout.svelte` (currently lines 34–68) **verbatim**, including its
docstring and its `ApiError.status === 0` branch, adding only the `authState.set(...)` publishes
and the `db` import (the route file passes `db` implicitly today via module scope; here it is
imported the same way):

```ts
import { fetchMe, type AuthStatus } from '$lib/api/auth';
import { ApiError } from '$lib/api/client';
import { listJournals } from '$lib/api/journals';
import { authState } from '$lib/boot/authState.svelte';
import { db } from '$lib/sync/db';
import { putJournals } from '$lib/sync/mirror';
import { adoptIdentity, readAuth, rememberAuth, type CachedAuth } from '$lib/sync/session';

/**
 * Who we are, remembered for the next boot and published for this one.
 *
 * A network failure falls back to the persisted answer, which is what lets an elder relaunch in
 * airplane mode and still land in their journal. Any other failure — a 401 above all —
 * propagates, because a server that *answered* outranks anything we cached.
 */
export async function identity(status: AuthStatus): Promise<CachedAuth | null> {
	try {
		const [person, journals] = await Promise.all([fetchMe(), listJournals()]);
		// The server has just named who this device belongs to. If that is somebody other than
		// the last person it belonged to, the mirror and its cursor are theirs and must go before
		// anything reads either. Ordered ahead of `putJournals` deliberately: the handover clears
		// the journal cache too, so refreshing it first would only wipe it.
		await adoptIdentity(db, person.id);
		const own = journals.find((journal) => journal.journaler_person_id === person.id);
		const auth: CachedAuth = {
			status,
			person_id: person.id,
			journal_id: own?.id ?? null,
			is_steward: person.is_steward,
			display_name: person.display_name,
			has_grants: journals.some((journal) => journal.journaler_person_id !== person.id),
			default_surface: person.default_surface ?? null
		};
		await rememberAuth(db, auth);
		// Journals carry no `rev` and never arrive through `pull`, so this is the only place they
		// refresh. The Viewer's feed and switcher render from the cache, which is what lets them
		// name a journal on an offline boot.
		await putJournals(db, journals);
		authState.set(auth);
		return auth;
	} catch (error) {
		if (error instanceof ApiError && error.status === 0) {
			const cached = await readAuth(db);
			authState.set(cached);
			return cached;
		}
		throw error;
	}
}
```

**(b) Add `refreshIdentity` to the same file**, below `identity`:

```ts
/** How long a set of session facts is treated as fresh enough to skip a refresh. */
const REFRESH_INTERVAL_MS = 60_000;

let lastRefreshedAt = 0;
let inFlight: Promise<CachedAuth | null> | null = null;

/**
 * Re-ask who we are, for an app that is already running.
 *
 * A promotion (`FUTURE-IDEAS.md` item 1), a new grant, or a retired journal all change what a
 * person can reach, and none of them arrive through `pull` — journals carry no `rev`. Without
 * this, an elder's PWA keeps whatever it booted with, and an elder's PWA never signs out.
 *
 * Three properties, each load-bearing:
 *
 * * **Throttled.** `visibilitychange` fires on every app switch; a family flicking between apps
 *   must not produce a request each time.
 * * **Single-flight.** Two triggers must not both call `adoptIdentity`/`putJournals`, which
 *   write the mirror.
 * * **Silent on failure.** The shell is already on screen and usable. A background refresh that
 *   throws must leave the last known facts exactly as they are — blanking a working app because
 *   the network blinked is the worse answer, and it is the same reasoning `routeAfterClaim`
 *   states for not routing its failures through `bootStatus`. Revocation stays the boot gate's
 *   job, where the answer is awaited.
 *
 * Returns the facts in hand, refreshed or not. **Never navigates** — a refresh that discovers a
 * new journal must not pull a reading elder out of the entry they are in. The shells derive
 * their cross-links from `authState`, and `guardShell` re-runs at the next navigation.
 *
 * `now` is injectable so the throttle is testable without fake timers.
 */
export async function refreshIdentity(now: number = Date.now()): Promise<CachedAuth | null> {
	const known = authState.current;
	// Never booted: the boot path owns the first fetch, and `identity()` needs an `AuthStatus`
	// that only `fetchAuthStatus` can supply.
	if (known === null) return null;
	if (inFlight !== null) return inFlight;
	if (now - lastRefreshedAt < REFRESH_INTERVAL_MS) return known;

	lastRefreshedAt = now;
	inFlight = identity(known.status)
		.catch(() => known)
		.finally(() => {
			inFlight = null;
		});
	return inFlight;
}

/** Test seam only: forget the throttle so each case starts clean. */
export function resetIdentityRefresh(): void {
	lastRefreshedAt = 0;
	inFlight = null;
}
```

**(c) `frontend/src/routes/+layout.svelte`.** Delete the local `identity` function (lines
34–68) and its now-unused imports (`fetchMe`, `listJournals`, `adoptIdentity`, `rememberAuth`,
`putJournals`, and `readAuth`/`CachedAuth` **only if** nothing else in the file still uses them —
`bootStatus` still calls `readAuth`, so keep that one). Import instead:

```ts
	import { identity, refreshIdentity } from '$lib/boot/identity';
```

`bootStatus` and `routeFromRoot` keep calling `identity(status)` unchanged.

Add this effect beside the existing `engine.start()` effect (line 180):

```svelte
	/**
	 * Foreground refresh. Journals never arrive through `pull`, so this is the only way an app
	 * that is already open learns it has been given one (`FUTURE-IDEAS.md` item 1) — or has lost
	 * a grant. Deliberately does not navigate: the shells read `authState` and update in place.
	 */
	$effect(() => {
		if (!ready) return;
		const onVisible = () => {
			if (document.visibilityState !== 'visible') return;
			void refreshIdentity();
		};
		document.addEventListener('visibilitychange', onVisible);
		return () => document.removeEventListener('visibilitychange', onVisible);
	});
```

### Step 3 — The Journaler shell derives its facts

**Model:** sonnet — a mechanical `let` → `$derived` swap on one file, with a named test backstop.

`frontend/src/routes/(journaler)/+layout.svelte`. Import `authState` from
`$lib/boot/authState.svelte`, keep the `readAuth`/`db` imports.

Replace the four declarations (`hasGrants` line 44, `isSteward` line 48, `ownPersonId` and
`ownJournal` lines 56–57) with derivations, keeping each existing docstring and adding the
sentence noted:

```ts
	/**
	 * Whether this writer can also read somebody else's journal. Drives a fifth tab, and it is a
	 * property of the *person*, not of the current screen — so the tab never appears or
	 * disappears between visits (§10). A pure Journaler's four-tab bar is untouched.
	 *
	 * Derived rather than copied at mount: a grant given (or a journal received) while the app is
	 * open now shows up on the next foreground, with no relaunch (`$lib/boot/identity.ts`).
	 */
	const hasGrants = $derived(authState.current?.has_grants ?? false);
	/** Whether this writer also looks after the family. A property of the *person*, not of
	 *  the screen, so the link never appears or disappears between visits (§10). */
	const isSteward = $derived(authState.current?.is_steward ?? false);
	const ownPersonId = $derived(authState.current?.person_id ?? null);
	const ownJournal = $derived(authState.current?.journal_id ?? null);
```

In `onMount` (line 84), replace the `void readAuth(db).then(...)` block with a seed:

```ts
		// Seed from Dexie only when the boot path has not published yet — a hard refresh straight
		// into a journaler URL with no connection has no `identity()` answer to read, and the tab
		// bar is the elder's whole map of the app (§2): it must be complete on an offline boot,
		// not one tab short until the network answers.
		void (async () => {
			if (authState.current === null) authState.set(await readAuth(db));
		})();
```

`refreshWaiting` reads `ownJournal`, which can now arrive *after* mount, so add beside the
existing `engine.subscribe` effect:

```ts
	// The badge needs the journal id, which can land after mount — an offline Dexie seed, or a
	// foreground refresh that has just discovered this person writes one.
	$effect(() => {
		if (ownJournal === null) return;
		void refreshWaiting();
	});
```

### Step 4 — The Viewer shell derives its facts

**Model:** sonnet — the same swap on the sibling file.

`frontend/src/routes/(viewer)/+layout.svelte`. Import `authState` from
`$lib/boot/authState.svelte`. Replace `let ownJournal = $state(false)` and its assignment inside
the `onMount` IIFE (line 83) with:

```ts
	/**
	 * Whether this reader also writes a journal of their own — the "back to my journal" link.
	 *
	 * Derived rather than copied at mount so a Viewer given a journal while their app is open
	 * (`FUTURE-IDEAS.md` item 1) sees the link on the next foreground, with no relaunch.
	 */
	const ownJournal = $derived(authState.current?.journal_id != null);
```

and rewrite the IIFE to seed `authState` instead of reading into locals:

```ts
		void (async () => {
			if (authState.current === null) authState.set(await readAuth(db));
			const auth = authState.current;
			if (auth === null) return;
			// Cache first so an offline boot still names the journal in the tab, then correct it
			// from the server when there is a connection.
			adopt(await cachedJournals(), auth.person_id);
			const { journals: fresh } = await refreshJournals();
			adopt(fresh, auth.person_id);
		})();
```

The journal *switcher* list is untouched: it still reloads on mount only. Refreshing it on
foreground is named as out of scope in the strategy index — do not add it here.

### Step 5 — Unit tests

**Model:** haiku — every case, its setup and its expectation are in the Tests table below, and
the shell tests extend files that already mount these layouts with a mocked `readAuth`.

Create `frontend/src/lib/boot/identity.test.ts`. Extend
`frontend/src/lib/journaler/journalerShell.svelte.test.ts` and
`frontend/src/lib/viewer/viewerShell.svelte.test.ts`.

Call `resetIdentityRefresh()` in a `beforeEach` for every `identity.test.ts` case — the
throttle is module state and leaks between tests otherwise. Mock `$lib/api/auth`'s `fetchMe`
and `$lib/api/journals`'s `listJournals` with `vi.mock`, following whatever mocking style
`journalerShell.svelte.test.ts` already uses for the same modules.

### Step 6 — The journey, end to end

**Model:** sonnet — a new spec composed from helpers that already exist.

Create `frontend/e2e/viewer-promotion.spec.ts`. Reuse `signInAsSteward` from
`frontend/e2e/steward.ts` and the fresh-browser-context claim pattern from
`frontend/e2e/multi-role.spec.ts` (`claimAsJournaler`, and the `browser.newContext()` +
`context.dispose()` shape). Create the Viewer through the admin API the Steward is already
signed in to — `page.request.post('/api/admin/people/viewer', { data: { display_name, journal_id, audience_ids } })` — rather than adding a dev-seed route.

Simulate the foreground with `page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))`.
`document.visibilityState` is `'visible'` in a Playwright page, so the handler runs; the 60s
throttle is not a problem because the refresh under test is the *first* one after boot.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `identity publishes the facts it fetched` | `fetchMe` → person, `listJournals` → one journal they write | `authState.current.journal_id` is that journal's id, `has_grants` false |
| `identity publishes the cached answer when the network is gone` | `fetchMe` rejects with `ApiError` status 0; Dexie holds a `CachedAuth` | `authState.current` is the cached row; no throw |
| `identity rethrows a 401` | `fetchMe` rejects with `ApiError` status 401 | rejects; `authState.current` unchanged |
| `refreshIdentity does nothing before boot` | `authState.current` is null | resolves null; `fetchMe` never called |
| `refreshIdentity skips inside the throttle window` | one refresh at `t`, another at `t + 59_000` | `fetchMe` called once |
| `refreshIdentity refreshes past the throttle window` | one at `t`, another at `t + 61_000` | `fetchMe` called twice |
| `refreshIdentity is single-flight` | two calls before the first resolves | `fetchMe` called once; both resolve to the same value |
| `refreshIdentity keeps the known facts when the refresh fails` | `fetchMe` rejects 401 | resolves to the previously known `CachedAuth`; `authState.current` unchanged; no rejection |
| `refreshIdentity publishes a newly granted journal` | first fetch has no own journal, second has one | `authState.current.journal_id` is set after the second |
| `the Viewer shell shows no My Journal link for a pure reader` | `authState` seeded with `journal_id: null` | `viewer-back-to-own` has count 0 |
| `the Viewer shell grows the link when a journal arrives` | mounted as above, then `authState.set({ …, journal_id: 'j1' })` | `viewer-back-to-own` becomes visible with no navigation and no remount |
| `the Journaler shell grows the Family tab when a grant arrives` | mounted with `has_grants: false`, then set true | the `/feed` tab appears |
| `the Journaler shell seeds from Dexie when nothing was published` | `authState.current` null, `readAuth` resolves a row | the tab bar renders complete on mount |

e2e (`frontend/e2e/viewer-promotion.spec.ts`):

| Test name | Setup | Expected result |
|---|---|---|
| `a reader promoted while their app is open sees their journal on the next foreground` | Viewer claims in a fresh context and sits on `/feed`; the Steward promotes them in the main context; the Viewer's page dispatches `visibilitychange` | `viewer-back-to-own` appears without a reload, and the feed content on screen is unchanged |
| `the Steward is told no link is needed for a reader who already has a device` | Same Viewer, promotion screen | `give-journal-delivery` reads the "nothing for you to send" copy and `link-url` has count 0 after promoting (phase 1) |
| `a reader with no device still gets a link, and it greets them as a writer` | Viewer created but never claimed, then promoted | `link-url` visible; opening it in a fresh context shows the journaler greeting and lands on `/home` (phases 1 + 2) |
| `re-claiming on a device already signed in says welcome back` | Viewer with a live session, promoted, issued a link via "Send them a link", redeemed in the same context | `join-greeting` reads the returning copy (phase 2) |

## Verification

```powershell
cd frontend; npm run lint; npm run check
cd frontend; npm run test:unit -- src/lib/boot src/lib/journaler src/lib/viewer src/lib/session.test.ts
cd frontend; npm run test:unit
cd frontend; npx playwright test e2e/viewer-promotion.spec.ts e2e/multi-role.spec.ts e2e/shell-guard.spec.ts e2e/offline.spec.ts e2e/device-handover.spec.ts
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
```

`offline.spec.ts` and `device-handover.spec.ts` are in the list because step 2 touches the two
paths they own: the airplane-mode relaunch (`identity`'s `status === 0` fallback) and
`adoptIdentity`'s mirror wipe when a device changes hands. `shell-guard.spec.ts` is there
because both shells' fact-reading changed and its whole job is proving a mismatched person never
sees the wrong shell.
