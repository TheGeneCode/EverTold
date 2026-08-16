# Plan: One Person, More Than One Role — Phase 4: Say what is true

## Notes for future plans (from phase 3)

- `people/service.py::give_journal` (the `POST /admin/people/{id}/journal` handler) now sets a
  **bare Steward's** `default_surface` to `"journal"` the moment they gain their first journal,
  but only when nothing was already chosen (`person.default_surface is None`). Without it,
  `landingRouteFor`'s Steward-first cascade (`session.ts`) sent a newly-self-journaled Steward
  straight to `/admin` right after their claim greeted them as a journaler — the mismatch this
  phase's own claim-role fix (`api/auth.py::claim`) would otherwise have introduced. If phase 4
  changes how/when `default_surface` gets read or defaulted, keep this write path in mind — a
  Steward on `/admin/people/[id]` can already see and override it via the existing surface
  radio group (`multiRole` section).
- The person page (`frontend/src/routes/admin/people/[id]/+page.svelte`) gained a new section —
  `{#if person && !writesAJournal}` ("A journal of their own", `data-testid="person-give-journal"`)
  — placed **above** the `multiRole` surface section, which sits above the grants section. Phase
  4's prompts/facts-link and Admin-link changes touch this same file; check the section ordering
  still reads top-to-bottom sensibly once a Steward-who-writes also gets prompts/facts links in
  the header.
- A new dev-seed route exists for e2e tests: `POST /dev/steward` (`EVERTOLD_DEV_SEED_API`-gated)
  creates a **bare** second Steward with no journal — the `/journal`-less twin of the pre-existing
  `/dev/steward-with-journal`. Useful if phase 4's e2e specs need an isolated multi-role Steward
  that starts from zero rather than already-journaled.
- `people/service.py`'s journal+starter-audience helper is `create_journal_with_starter_audience`
  (no leading underscore, dropped in phase 3) — shared by `create_journaler`,
  `create_steward_with_journal`, and `give_journal`. Phase 3 deliberately did *not* re-extract a
  differently-shaped `create_journal_for(session, person, ...)` despite an earlier plan draft
  naming one; this is the one journal-creation path.

## Phase Context

Phase 4 of 4. Phases 1–3 shipped the honest backend shape (`roles`, `journals`), fixed routing
and shell access, and added the "give them a journal" action. Every frontend surface still
reads the **singular** `role` and `journal_id`, so a Steward who also writes is still labelled
"Helper" everywhere, their journal still has no prompts or facts link on their own person page,
and — the real defect — `grantableJournals` filters candidates on `role === 'journaler'`, so
that journal silently vanishes from every other person's grant picker.

This phase migrates the five call sites to `roles`/`journals`, lists every relationship on the
person page, and gives a Steward who writes a way back to `/admin` from the Journaler shell.

Run this after `multi-role-people-phase-03.md` and `plans/journal-grants/journal-grants-phase-02.md`
are both complete and all their tests pass.
Strategy index: `plans/multi-role-people/strategy-multi-role-people.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The five call sites to migrate | `frontend/src/lib/admin/people.ts` (`roleLabel`, `sortPeople`), `frontend/src/lib/admin/grants.ts` (`grantableJournals`), `frontend/src/routes/admin/+page.svelte` (`journalers`), `frontend/src/routes/admin/people/[id]/+page.svelte` (prompts/facts links, export link) |
| Pure-presentation split to preserve | `frontend/src/lib/admin/people.ts`'s module docstring: "these functions choose which piece of copy applies, they never author it" |
| Role sort order | `frontend/src/lib/admin/people.ts:78` (`ROLE_ORDER`), which `people/service.py::person_roles` was written to match |
| The Journaler shell's header (Search + Settings, wraps at 200% scale) | `frontend/src/routes/(journaler)/+layout.svelte:74-96` |
| Why a sixth tab is not an option | The comment at `(journaler)/+layout.svelte:77-80`, and `docs/UX-AUDIT.md` findings #2 and #4 |
| Central strings module, enforced by a test | `frontend/src/lib/strings.ts`; `frontend/src/lib/strings.hardcoded.test.ts` |
| Existing coverage of these helpers | `frontend/src/lib/admin/people.test.ts`, `frontend/src/lib/admin/grants.test.ts` |

## Approach

`roleLabel` becomes a *list* of labels joined by the copy module, because "Helper" and "Writer"
are both true and picking one is what has been wrong. `sortPeople` ranks on the *most-defining*
role a person holds — the first entry of `roles`, which `person_roles` already orders
`journaler, viewer, steward` for exactly this — so a Steward who writes sorts with the writers,
which is where the family looks for them.

Two new helpers carry the "which journal do you mean" question that `journal_id` could never
answer: `writtenJournalId(person)` for "the journal they write" (prompts, facts, export links)
and `readJournals(person)` for "journals they read". Every call site that used to guess now
asks.

The Journaler shell gets an Admin link in the header, rendered only for a Steward — the mirror
image of the Viewer shell's existing `viewer-back-to-own`, and for the identical reason stated
in that file: a screen must never be a dead end (§7). It goes in the header rather than the tab
bar because the bar already carries four tabs and a conditional fifth, and a sixth would reflow
at large font scale — the constraint the tab-bar comment and `UX-AUDIT.md` finding #2 both
record.

Considered and rejected: dropping `role` and `journal_id` from `AdminPersonOut` in this phase
(they are still the sort key and the primary label; removing them buys nothing once every
caller has stopped *guessing* with them); putting the Admin link in the Settings sheet (a
Steward switching surfaces is a navigation, not a setting, and the sheet is already the trash
and export drawer).

## Implementation Steps

### Step 1 — Client types

**Model:** haiku — three fields transcribed from `AdminPersonOut`; `npm run check` is the
verifier.

Modify `frontend/src/lib/api/admin.ts`. Add above `AdminPerson`:

```ts
/** Mirrors `PersonJournalOut`. `relation` is what `journal_id` could never tell you. */
export interface PersonJournal {
	journal_id: string;
	journal_title: string;
	journaler_display_name: string;
	relation: 'writes' | 'reads';
}
```

Add to `AdminPerson`, replacing the comment above `role`:

```ts
	/** Every role they hold, most-defining first. A person may hold two or three. */
	roles: ('steward' | 'journaler' | 'viewer')[];
	/** Every journal they write or may read. Use this, not `journal_id`. */
	journals: PersonJournal[];
	/** Which app they open first, or null for "work it out". */
	default_surface: 'admin' | 'journal' | 'feed' | null;
	/** The *primary* role, by the historical steward-first cascade. Sorts the people list;
	 *  describe a person with `roles`. */
	role: 'steward' | 'journaler' | 'viewer';
	/** The journal that primary role concerns. Prefer `writtenJournalId` / `readJournals`. */
	journal_id: string | null;
```

(`default_surface` may already be present from phase 2 step 6 — do not duplicate it.)

### Step 2 — Presentation helpers

**Model:** sonnet — rewrites two exported functions other modules depend on; every case is
pinned in `people.test.ts`.

Modify `frontend/src/lib/admin/people.ts`.

Replace `roleLabel` (lines 27-30) with:

```ts
/**
 * What this person is to the family, in as many words as it takes.
 *
 * A list, not a choice. `roleLabel` used to return one label from a cascade that checked
 * `is_steward` first, so a Steward who also wrote a journal read as "Helper" on every screen
 * and their journal was nowhere — `docs/FUTURE-IDEAS.md` item 1's most visible symptom.
 *
 * Falls back to the singular `role` for a response that predates `roles`, so a cached page or
 * an older server never renders a blank.
 */
export function roleLabel(person: AdminPerson): string {
	const roles = person.roles?.length ? person.roles : [person.role];
	const labels = roles.map((role) => {
		if (role === 'steward') return strings.admin.roleSteward;
		return role === 'journaler' ? strings.admin.roleJournaler : strings.admin.roleViewer;
	});
	return strings.admin.roleJoin(labels);
}
```

Replace `roleRank` (lines 80-82) with:

```ts
/**
 * Rank on the *most-defining* role they hold, which is the first entry of `roles` —
 * `people/service.py::person_roles` orders them `journaler, viewer, steward` to match
 * `ROLE_ORDER` here, precisely so a Steward who also writes sorts with the writers rather
 * than to the bottom of the list where nobody looks for them.
 */
function roleRank(person: AdminPerson): number {
	const primary = person.roles?.[0] ?? person.role;
	return ROLE_ORDER[primary];
}
```

Add two helpers at the end of the file:

```ts
/** The journal this person *writes*, or null. Never a journal they were merely invited to. */
export function writtenJournalId(person: AdminPerson | null): string | null {
	return person?.journals?.find((entry) => entry.relation === 'writes')?.journal_id ?? null;
}

/** Journals this person may *read*. Empty for somebody who only writes. */
export function readJournals(person: AdminPerson | null): PersonJournal[] {
	return person?.journals?.filter((entry) => entry.relation === 'reads') ?? [];
}
```

Import `type PersonJournal` from `$lib/api/admin` alongside the existing type imports.

### Step 3 — Fix the grant picker

**Model:** sonnet — the defect this phase exists to close; `grants.test.ts` gains the case.

Modify `frontend/src/lib/admin/grants.ts`. Replace `grantableJournals`' filter/map with:

```ts
export function grantableJournals(
	people: AdminPerson[],
	person: AdminPerson | null,
	grants: PersonGrant[]
): GrantableJournal[] {
	const held = new Set(grants.map((grant) => grant.journal_id));
	return people
		.map((candidate) => ({
			candidate,
			// The journal they *write*, never one they were invited to read. Reading
			// `candidate.journal_id` was the bug: it is also set for a viewer (it is their
			// invitation), and it is the *primary* journal, so a Steward who also writes —
			// whose primary role is "steward" — had their journal silently vanish from every
			// other person's picker.
			written: writtenJournalId(candidate)
		}))
		.filter(
			({ candidate, written }) =>
				written !== null && candidate.id !== person?.id && !held.has(written)
		)
		.map(({ candidate, written }) => ({
			journal_id: written as string,
			journaler_display_name: candidate.display_name
		}))
		.sort((a, b) => a.journaler_display_name.localeCompare(b.journaler_display_name));
}
```

Update the docstring's second bullet to name `writtenJournalId` instead of the
`role === 'journaler'` check, and import `writtenJournalId` from `$lib/admin/people`.

### Step 4 — Copy

**Model:** haiku — string-table additions; `strings.copy.test.ts` is the verifier.

Modify `frontend/src/lib/strings.ts`, inside `admin:`:

```ts
		roleJoin: (labels: string[]) => labels.join(' and '),
		relationshipsHeading: 'What they do here',
		writesJournal: 'Writes their own journal',
		readsJournal: (journaler: string) => `Reads ${journaler}'s journal`,
		isSteward: 'Looks after the family',
```

and inside `journaler:`:

```ts
		backToAdmin: 'Look after the family',
```

### Step 5 — Migrate the admin screens

**Model:** sonnet — four small call-site swaps plus one new list, all specified.

1. `frontend/src/routes/admin/+page.svelte` — replace the `journalers` derived:

```ts
	const journalers = $derived(
		(people ?? [])
			.map((person) => ({ person, journal_id: writtenJournalId(person) }))
			.filter((row) => row.journal_id !== null)
	);
```

and update the `<option>` to `value={row.journal_id}` / `{row.person.display_name}`. Import
`writtenJournalId` from `$lib/admin/people`.

2. `frontend/src/routes/admin/+page.svelte` — the per-row export link (line 116) becomes
   `{#if writtenJournalId(person)}` with `id: writtenJournalId(person) as string`.

3. `frontend/src/routes/admin/people/[id]/+page.svelte` — the prompts and facts links
   (line 174) become `{#if writes}` where `const writes = $derived(writtenJournalId(person));`,
   with `id: writes`.

4. Same file — the phase-2 `multiRole` derived becomes the honest check now that `roles` is
   wired: `const multiRole = $derived((person?.roles.length ?? 0) > 1);`.

5. Same file — add a "What they do here" list to the header section, under `roleLabel`:

```svelte
			<ul class="flex flex-col gap-1 text-neutral-700" data-testid="person-relationships">
				{#if writes}
					<li>{strings.admin.writesJournal}</li>
				{/if}
				{#each readJournals(person) as entry (entry.journal_id)}
					<li>{strings.admin.readsJournal(entry.journaler_display_name)}</li>
				{/each}
				{#if person.is_steward}
					<li>{strings.admin.isSteward}</li>
				{/if}
			</ul>
```

### Step 6 — A way back from the Journaler shell

**Model:** sonnet — one conditional link in the header, mirroring the Viewer shell's existing
`viewer-back-to-own`.

Modify `frontend/src/routes/(journaler)/+layout.svelte`.

1. In `onMount`, alongside the existing `readAuth` call:

```ts
		// Whether this writer also looks after the family. A property of the *person*, not of
		// the screen, so the link never appears or disappears between visits (§10). Read from
		// the cached session for the same reason `hasGrants` is: the header must be complete on
		// an offline boot, not one control short until the network answers.
		void readAuth(db).then((auth) => {
			hasGrants = auth?.has_grants ?? false;
			isSteward = auth?.is_steward ?? false;
		});
```

with `let isSteward = $state(false);` declared beside `hasGrants`.

2. In the header, before the Search link:

```svelte
		{#if isSteward}
			<!-- Only for a Steward who also writes: phase 2 let them into this shell, and §7 says
				 a screen must never be a dead end. The header, not a sixth tab — the bar already
				 carries four and a conditional fifth, and a sixth reflows at 200% font scale
				 (docs/UX-AUDIT.md finding #2). The Viewer shell's `viewer-back-to-own` is the
				 mirror image of this. -->
			<a
				class="flex min-h-touch items-center rounded-xl border border-neutral-400 px-4"
				href={resolve('/admin')}
				data-testid="journaler-back-to-admin"
			>
				{strings.journaler.backToAdmin}
			</a>
		{/if}
```

### Step 7 — Tests

**Model:** haiku — every case, its setup and its expectation is in the table below; all three
target files already exist.

Extend `frontend/src/lib/admin/people.test.ts`, `frontend/src/lib/admin/grants.test.ts`,
`frontend/src/lib/admin/personPage.svelte.test.ts` and
`frontend/src/lib/journaler/journalerShell.svelte.test.ts`; extend
`frontend/e2e/multi-role.spec.ts`.

## Tests

Vitest, per the existing test modules named above.

| Test name | Setup | Expected result |
|---|---|---|
| `roleLabel names one role unchanged` | `roles: ['journaler']` | The existing "Writer" copy — every current `people.test.ts` case still passes |
| `roleLabel names both roles for a Steward who writes` | `roles: ['journaler', 'steward']` | Both labels, joined by `roleJoin` |
| `roleLabel names both for a Journaler who reads` | `roles: ['journaler', 'viewer']` | Both labels |
| `roleLabel falls back to the singular role` | `roles: []`, `role: 'viewer'` | The Viewer label, not a blank |
| `sortPeople puts a Steward who writes with the writers` | Steward-who-writes (`roles[0] === 'journaler'`) + a pure Viewer + a bare Steward | Order: steward-who-writes, viewer, bare steward |
| `sortPeople is unchanged for single-role people` | The existing fixture | Byte-identical to today's expectation |
| `writtenJournalId returns the written journal` | One `writes` and one `reads` entry | The `writes` id |
| `writtenJournalId returns null for a pure Viewer` | Only `reads` entries | `null` |
| `readJournals excludes the written one` | One of each | Only the `reads` entry |
| `grantableJournals offers a Steward-who-writes' journal` | Candidate with `role: 'steward'` and a `writes` journal | **Offered** — the regression this phase closes |
| `grantableJournals still excludes a Viewer's invitation` | Candidate with `role: 'viewer'`, `journal_id` set, no `writes` entry | Not offered |
| `grantableJournals still excludes the person's own journal` | Existing case | Unchanged |
| `person page lists every relationship` | `writes` A, `reads` B, `is_steward: true` | Three `person-relationships` items, in that order |
| `person page shows the prompts link for a Steward who writes` | Steward with a `writes` journal | `person-prompts-link` and `person-facts-link` present, pointing at that journal |
| `admin people list offers a Steward-who-writes in the viewer form` | People list includes one | Their name appears as an `admin-viewer-journal` option |
| `journaler shell shows the admin link for a Steward` | `readAuth` resolves `is_steward: true`, `journal_id` set | `journaler-back-to-admin` present |
| `journaler shell hides it for an ordinary writer` | `is_steward: false` | Absent — a pure Journaler's header is untouched |

e2e (`frontend/e2e/multi-role.spec.ts`):

| Test name | Setup | Expected result |
|---|---|---|
| `a Steward who writes is labelled as both` | Steward with a journal | `/admin` row shows both labels; their person page lists "Writes their own journal" and "Looks after the family" |
| `their journal can be granted to somebody else` | Steward with a journal + a Viewer | The Viewer's grant picker offers the Steward's journal, and granting it works end to end |
| `the Journaler shell links back to admin` | Steward, surface = "Their own journal" | Landing on `/home`, `journaler-back-to-admin` navigates to `/admin` and the admin shell renders |

## Verification

```powershell
cd frontend; npm run lint
cd frontend; npm run check
cd frontend; npm run test:unit
cd frontend; npx playwright test e2e/multi-role.spec.ts e2e/admin-grants.spec.ts e2e/shell-guard.spec.ts e2e/a11y.spec.ts e2e/ux-rules.spec.ts
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
```

The full frontend unit run (not just `src/lib/admin`) is deliberate: step 2 changes two
exported functions that `routes/admin/+page.svelte` and the person page both render from, and
`strings.hardcoded.test.ts` scans every `.svelte` file for the copy added in steps 4–6.

Then update `docs/FUTURE-IDEAS.md`: strike Tier 1 items 1 and 2, and rewrite the remaining
"Viewer promoted to Journaler" scenario as its own entry naming
`POST /admin/people/{person_id}/journal` as the mechanism it now only needs to be pointed at.
