# Plan: One Person, More Than One Role — Phase 2: Routing & shell access

## Phase Context

Phase 2 of 4. Phase 1 gave the backend an honest picture of a person (`roles`, `journals`,
`default_surface`) and a route to set the surface. Nothing reads it yet, and the two shell
guards still refuse a Steward outright — `(journaler)/+layout.svelte` allows
`!facts.is_steward && facts.has_own_journal`, `(viewer)/+layout.svelte` allows
`!facts.is_steward && facts.has_grants` — so a Steward who writes a journal cannot reach the
Journaler shell by *any* route, and `landingRouteFor` would not send them there anyway.

This phase is the one that actually unblocks the feature: both guards stop excluding Stewards,
`landingRouteFor` honours a validated `default_surface`, the cached offline session carries it,
and the Steward gets a picker to set it.

Run this after `multi-role-people-phase-01.md` is complete and all its tests pass.
Strategy index: `plans/multi-role-people/strategy-multi-role-people.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The pure landing decision (layout navigates, this decides) | `frontend/src/lib/session.ts:45-81` |
| Existing landing coverage this must not regress | `frontend/src/lib/session.test.ts` |
| Facts-based shell guard, already documented as allowing combinations | `frontend/src/lib/shell/guard.ts:35` |
| Offline session cache + the "a session remembered before this field existed" idiom | `frontend/src/lib/sync/session.ts:41-48` (`readAuth`'s `cached.has_grants ?? false`) |
| Where `CachedAuth` is built and written | `frontend/src/routes/+layout.svelte:41-68` (`identity`) |
| Where the root route decision is applied | `frontend/src/routes/+layout.svelte:105-122` (`routeFromRoot`) |
| `/auth/me` response shape | `backend/src/evertold/api/schemas.py:76` (`PersonOut`), `backend/src/evertold/api/auth.py:177` |
| Steward-only admin guard that must NOT change | `frontend/src/routes/admin/+layout.svelte` |
| Person page section layout + `ApiError` handling | `frontend/src/routes/admin/people/[id]/+page.svelte` |
| Guard/landing e2e that must keep passing | `frontend/e2e/shell-guard.spec.ts`, `frontend/e2e/viewer-landing.spec.ts` |

## Approach

The override is applied in one place — `landingRouteFor` — and it **reorders legitimate
destinations, it never invents one**. A stored `'feed'` for somebody whose grant was later
revoked falls through to the ordinary cascade rather than routing them at a shell whose guard
would immediately bounce them back, which with `guardShell`'s `applyDecision` calling
`landingRouteFor` again is a redirect loop, not a bad screen.

The shell guards lose only their `!facts.is_steward` leg. Being a Steward is not evidence you
do not also write or read, and it never protected anything: `/admin`'s own guard
(`routes/admin/+layout.svelte`, `is_steward`) is the check that keeps a Journaler out of the
administration surface, and that one is untouched. The reverse direction — a non-Steward
reaching `/home` or `/feed` without a journal or a grant — is still refused, by the same
`has_own_journal` / `has_grants` legs that refuse it today.

`default_surface` rides on `/auth/me` (already fetched on every boot by `identity()`) rather
than on a new endpoint, and lands in `CachedAuth` so an offline relaunch honours it. `readAuth`
defaults it to `null` for a session remembered before the field existed, exactly as it already
does for `has_grants`.

Considered and rejected: applying the override in `+layout.svelte` rather than in
`landingRouteFor` (the guard calls `landingRouteFor` too, so the two would disagree and the
guard would win); a per-shell "remember where I was" (an elder's app must open the same way
every time — §10).

## Implementation Steps

### Step 1 — Expose `default_surface` on `/auth/me`

**Model:** sonnet — one field on an existing response, in two files.

1. `backend/src/evertold/api/schemas.py`, `PersonOut` (line 76) — add after `phone`:

```python
    # Which app this person opens first when they hold more than one role, or null for
    # "work it out". The SPA's `landingRouteFor` re-validates it against what they can
    # actually reach, so a stale value degrades rather than stranding them.
    default_surface: Literal["admin", "journal", "feed"] | None = None
```

`PersonOut` already has `model_config = ConfigDict(from_attributes=True)`, so `/auth/me` and
`PATCH /auth/me` pick the column up with no route change.

2. `frontend/src/lib/api/auth.ts`, `Person` interface — add:

```ts
	/** Which app they open first when they hold more than one role. `null` = work it out. */
	default_surface: 'admin' | 'journal' | 'feed' | null;
```

### Step 2 — The landing rule

**Model:** opus — this is the routing decision the whole feature turns on, and the failure
mode of getting the validation leg wrong is a redirect loop between `landingRouteFor` and
`guardShell`'s `applyDecision`, not a wrong screen.

Modify `frontend/src/lib/session.ts`.

Extend `LandingFacts` (line 46):

```ts
/** The facts that decide where a person lands. */
export interface LandingFacts {
	is_steward: boolean;
	has_own_journal: boolean;
	/** Can they read somebody else's journal? A Viewer's whole app hangs off this. */
	has_grants: boolean;
	/**
	 * Which app this person's family chose for them, when they hold more than one role.
	 * `null` or `undefined` means "work it out" — and so does a value they can no longer
	 * reach. Optional so a caller that has not been migrated yet still type-checks.
	 */
	default_surface?: 'admin' | 'journal' | 'feed' | null;
}
```

Replace `landingRouteFor` (lines 66-73) with:

```ts
/** Which fact has to be true for a stored surface to be a real destination. */
const SURFACE_ROUTES: Record<
	NonNullable<NonNullable<LandingFacts['default_surface']>>,
	{ route: LandingRoute; reachable: (facts: LandingFacts) => boolean }
> = {
	admin: { route: '/admin', reachable: (facts) => facts.is_steward },
	journal: { route: '/home', reachable: (facts) => facts.has_own_journal },
	feed: { route: '/feed', reachable: (facts) => facts.has_grants }
};

/**
 * Where a signed-in person belongs. Pure, like `decideBootRoute` — `+layout.svelte` does the
 * navigating.
 *
 * A person who holds one role has exactly one answer, and the cascade below is it: a Steward
 * administers, a writer writes, a reader reads.
 *
 * A person who holds more than one is the whole of `FUTURE-IDEAS.md` item 1, and for them the
 * family's stored choice wins — but only over a destination they can *actually reach*. That
 * `reachable` check is not defensive tidiness: `shell/guard.ts::applyDecision` calls this
 * same function to decide where to send somebody who does not belong on the shell they
 * opened, so a surface they have lost access to would send them to a shell that bounces them
 * straight back here, which bounces them straight back there. An override reorders legitimate
 * destinations; it never invents one.
 *
 * Stated over `LandingFacts` rather than over `Person` + `Journal[]` because the offline boot
 * path has only the flags: the persisted session (`$lib/sync/session`) caches exactly these,
 * never the full rows.
 */
export function landingRouteFor(facts: LandingFacts): LandingRoute {
	const chosen = facts.default_surface ? SURFACE_ROUTES[facts.default_surface] : undefined;
	if (chosen !== undefined && chosen.reachable(facts)) return chosen.route;

	if (facts.is_steward) return '/admin';
	if (facts.has_own_journal) return '/home';
	// `/` stays the answer for somebody with neither a journal nor a grant — a person a Steward
	// created but has not yet given anything to see. Sending them to an empty feed would look
	// broken; the root page at least explains itself.
	return facts.has_grants ? '/feed' : '/';
}
```

Extend `decideLandingRoute` (line 75) to pass it through:

```ts
export function decideLandingRoute(person: Person, journals: Journal[]): LandingRoute {
	return landingRouteFor({
		is_steward: person.is_steward,
		has_own_journal: journals.some((journal) => journal.journaler_person_id === person.id),
		has_grants: journals.some((journal) => journal.journaler_person_id !== person.id),
		default_surface: person.default_surface
	});
}
```

### Step 3 — Carry it through the offline session

**Model:** opus — the offline boot path; the `?? null` defaulting for sessions remembered
before this field existed is the same class of bug `has_grants` already carries a comment for,
and getting it wrong strands a returning device.

Modify `frontend/src/lib/sync/session.ts`. Add to `CachedAuth` after `has_grants`:

```ts
	/**
	 * Which app this person's family chose for them. Cached alongside the two flags above
	 * because the offline boot path decides the landing route from these three alone, and a
	 * Steward who writes must relaunch into their journal with no connection, not into admin.
	 * `null` on a session remembered before this field existed.
	 */
	default_surface: 'admin' | 'journal' | 'feed' | null;
```

Extend `readAuth`'s defaulting (line 47):

```ts
	// A session remembered before these fields existed is still a valid session. Defaulting
	// them keeps a returning device booting; the first online boot rewrites the row with the
	// truth. `default_surface: null` is also its real "no choice made" value, so an old row
	// and a new unset one behave identically.
	return { ...cached, has_grants: cached.has_grants ?? false, default_surface: cached.default_surface ?? null };
```

### Step 4 — Feed it from the boot path and the guard

**Model:** sonnet — three small call-site edits, each specified.

1. `frontend/src/routes/+layout.svelte`, in `identity()` (line 50) — add to the `auth` object:

```ts
				default_surface: person.default_surface ?? null,
```

2. Same file, `routeFromRoot` (line 112) — add to the `landingRouteFor` argument:

```ts
				default_surface: auth.default_surface
```

3. `frontend/src/lib/shell/guard.ts` — add `default_surface` to **both** fact objects:
   the cached branch gets `default_surface: cached.default_surface`, and the fresh-fetch branch
   gets `default_surface: person.default_surface`.

### Step 5 — Let a Steward into the shells they belong in

**Model:** opus — an access-control edit. Read the reasoning before touching it: `/admin`'s
own guard is what protects the administration surface and it must NOT change.

1. `frontend/src/routes/(journaler)/+layout.svelte`, line 28 — replace the predicate and
   update the docstring above it:

```ts
	/**
	 * Gates the whole shell — a stale bookmark, browser back/forward, or a pasted URL must
	 * never show somebody the Journaler's write button and tab bar when they write nothing
	 * (BACKLOG.md #1, the same gap `admin/+layout.svelte` closed first). Allowed whenever the
	 * signed-in person writes a journal of their own, whatever else they also are — including
	 * a Steward, who may write their own journal (`FUTURE-IDEAS.md` item 1) and previously
	 * could not reach this shell by any route at all.
	 *
	 * `is_steward` is deliberately not consulted. It never protected anything here: being a
	 * Steward is not evidence you do not also write. The check that keeps a non-Steward out of
	 * the administration surface is `routes/admin/+layout.svelte`'s own guard, and that one is
	 * untouched.
	 */
	$effect(() => {
		void guardShell((facts) => facts.has_own_journal).then((ok) => (allowed = ok));
	});
```

2. `frontend/src/routes/(viewer)/+layout.svelte`, line 42 — the same change, keeping that
   file's existing docstring and appending the same two paragraphs:

```ts
		void guardShell((facts) => facts.has_grants).then((ok) => (allowed = ok));
```

3. Verify `frontend/src/routes/admin/+layout.svelte` still guards on `is_steward` and change
   nothing there.

### Step 6 — The Steward's picker

**Model:** sonnet — one API function, copy, and a radio group on an existing page.

1. `frontend/src/lib/api/admin.ts` — add the fields this step needs to `AdminPerson`. Phase 4
   adds `roles` and migrates the call sites; only these two are needed now, and phase 4's step 1
   is written to skip whichever is already present:

```ts
/** Mirrors `PersonJournalOut`. `relation` is what `journal_id` could never tell you. */
export interface PersonJournal {
	journal_id: string;
	journal_title: string;
	journaler_display_name: string;
	relation: 'writes' | 'reads';
}
```

```ts
	/** Every journal they write or may read. Use this, not `journal_id`. */
	journals: PersonJournal[];
	/** Which app they open first, or null for "work it out". */
	default_surface: 'admin' | 'journal' | 'feed' | null;
```

   and:

```ts
/** `null` clears the choice back to "work it out from what they hold". */
export function setDefaultSurface(
	personId: string,
	surface: 'admin' | 'journal' | 'feed' | null
): Promise<AdminPerson> {
	return request<AdminPerson>(`/admin/people/${personId}/surface`, {
		method: 'PATCH',
		body: { default_surface: surface }
	});
}
```

2. `frontend/src/lib/strings.ts`, inside `admin:` — add:

```ts
		surfaceHeading: 'Which app opens first',
		surfaceExplain: (name: string) =>
			`${name} does more than one thing here. Choose what opens when they tap the icon on their phone.`,
		surfaceAuto: 'Work it out for them',
		surfaceAdmin: 'Looking after the family',
		surfaceJournal: 'Their own journal',
		surfaceFeed: "Their family's stories",
```

3. `frontend/src/routes/admin/people/[id]/+page.svelte` — add a section between the header and
   the link section. It renders **only when the person holds more than one role**, because for
   everybody else there is nothing to choose and §19 counts a control with one answer as
   clutter. Until phase 4 lands, gate it on `person.journals.length + (person.is_steward ? 1 : 0) > 1`;
   phase 4 replaces that with `person.roles.length > 1`.

```svelte
	{#if person && multiRole}
		<section class="flex flex-col gap-4">
			<h2 class="text-xl font-semibold">{strings.admin.surfaceHeading}</h2>
			<p class="text-neutral-700">{strings.admin.surfaceExplain(person.display_name)}</p>
			<div class="flex flex-col gap-2" role="radiogroup" aria-label={strings.admin.surfaceHeading}>
				{#each surfaceOptions as option (option.value ?? 'auto')}
					<label class="flex min-h-touch items-center gap-3">
						<input
							type="radio"
							name="default-surface"
							checked={person.default_surface === option.value}
							onchange={() => chooseSurface(option.value)}
							data-testid={`surface-${option.value ?? 'auto'}`}
						/>
						<span>{option.label}</span>
					</label>
				{/each}
			</div>
		</section>
	{/if}
```

with, in the script block:

```ts
	const surfaceOptions = [
		{ value: null, label: strings.admin.surfaceAuto },
		{ value: 'admin' as const, label: strings.admin.surfaceAdmin },
		{ value: 'journal' as const, label: strings.admin.surfaceJournal },
		{ value: 'feed' as const, label: strings.admin.surfaceFeed }
	];

	const multiRole = $derived(
		person !== null && person.journals.length + (person.is_steward ? 1 : 0) > 1
	);

	async function chooseSurface(surface: 'admin' | 'journal' | 'feed' | null) {
		error = '';
		try {
			person = await setDefaultSurface(personId, surface);
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		}
	}
```

Autosave on change, no Save button — UX-PRINCIPLES: autosave everywhere, and the contact
section on this same page already sets that precedent.

### Step 7 — Tests

**Model:** haiku for `session.test.ts` (pure function, cases fully enumerated below);
**sonnet** for the e2e spec, which has to drive a sign-out/sign-in round trip.

Extend `frontend/src/lib/session.test.ts` and `frontend/src/lib/admin/personPage.svelte.test.ts`,
and create `frontend/e2e/multi-role.spec.ts`.

## Tests

Vitest, per `frontend/src/lib/session.test.ts`.

| Test name | Setup | Expected result |
|---|---|---|
| `single-role people are unaffected by the override field` | `{is_steward: true, has_own_journal: false, has_grants: false}`, no `default_surface` | `/admin` — every existing case in this file still passes untouched |
| `an omitted default_surface falls through to the cascade` | Journaler, `default_surface: undefined` | `/home` |
| `a null default_surface falls through to the cascade` | Steward who also writes, `default_surface: null` | `/admin` (the historical answer) |
| `a Steward who writes can be sent to their journal` | `{is_steward: true, has_own_journal: true, ...}`, `'journal'` | `/home` |
| `a Journaler who reads can be sent to the feed` | `{has_own_journal: true, has_grants: true}`, `'feed'` | `/feed` |
| `an unreachable surface falls back rather than stranding` | `{is_steward: false, has_own_journal: true, has_grants: false}`, `'feed'` | `/home`, **not** `/feed` — the redirect-loop case |
| `an unreachable admin surface falls back` | Non-steward Journaler, `'admin'` | `/home` |
| `an override cannot rescue somebody with nothing` | `{is_steward: false, has_own_journal: false, has_grants: false}`, `'journal'` | `/` |
| `decideLandingRoute passes the person's surface through` | `Person` with `default_surface: 'journal'`, journals include their own | `/home` |
| `readAuth defaults default_surface for an old row` | `db.meta` row with no `default_surface` key | `readAuth` returns `default_surface: null`, not `undefined` |
| `the surface picker is hidden for a single-role person` | `AdminPerson` with one `journals` entry, `is_steward: false` | No `surface-auto` element |
| `the surface picker renders for a Steward who writes` | `is_steward: true`, one `writes` journal | Four radios; the one matching `default_surface` is checked |
| `choosing a surface PATCHes and re-renders from the response` | `setDefaultSurface` resolves with `default_surface: 'journal'` | The `surface-journal` radio is checked; no full page refetch |

Playwright (`frontend/e2e/multi-role.spec.ts`), using `frontend/e2e/steward.ts`:

| Test name | Setup | Expected result |
|---|---|---|
| `a Steward who writes can reach the Journaler shell` | Steward with a journal (seeded directly, or via phase 3's route once it exists) | Navigating to `/home` renders `tab-write`; it is not redirected to `/admin` |
| `the landing surface decides where they open` | Same person, surface set to "Their own journal" | Signing out and back in lands on `/home`; setting it back to "Looking after the family" lands on `/admin` |
| `a non-Steward still cannot reach /admin` | Journaler | `/admin` redirects to `/home` — `shell-guard.spec.ts`'s guarantee, re-asserted here |
| `a Journaler with no grants still cannot reach /feed` | Pure Journaler | `/feed` redirects to `/home` |

## Verification

```powershell
cd backend; uv run pytest tests/test_auth.py tests/test_admin_people_roles.py -q
cd backend; uv run ruff check src
cd frontend; npm run lint
cd frontend; npm run check
cd frontend; npm run test:unit -- src/lib/session.test.ts src/lib/admin
cd frontend; npx playwright test e2e/multi-role.spec.ts e2e/shell-guard.spec.ts e2e/viewer-landing.spec.ts e2e/auth.spec.ts e2e/offline.spec.ts
```

`offline.spec.ts` is in the list because step 3 changes what a remembered session carries; an
offline relaunch reading a pre-existing `meta` row is the regression to watch for.
