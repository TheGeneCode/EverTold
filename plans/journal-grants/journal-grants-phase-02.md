# Plan: Journal Grants — Phase 2: The Steward's control

## Phase Context

Phase 2 of 2. Phase 1 built `GET`/`POST`/`DELETE` `/api/admin/people/{person_id}/grants` and
the `list_grants` / `revoke_viewer` service functions; nothing calls them yet. This phase adds
the "Journals they can read" section to `/admin/people/[id]`, the API client behind it, and
the copy.

Run this after `journal-grants-phase-01.md` is complete and all its tests pass.
Strategy index: `plans/journal-grants/strategy-journal-grants.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| API client conventions (`request<T>`, `ApiError`, one function per route) | `frontend/src/lib/api/admin.ts` |
| Pure-presentation helper split (choose copy, never author it) | `frontend/src/lib/admin/people.ts` |
| Journal list for the picker | `listPeople()` → `AdminPerson[]`, filtered on `role === 'journaler' && journal_id` (exactly as `routes/admin/+page.svelte`'s `journalers` derived does) |
| Section layout, `refresh()`, `ApiError` → `error` state, `working` guards | `frontend/src/routes/admin/people/[id]/+page.svelte` |
| Destructive-action copy pattern (warning always visible, before the tap) | Same file, the re-issue block at lines 236-248 |
| Central strings module (enforced by a test) | `frontend/src/lib/strings.ts`; `frontend/src/lib/strings.hardcoded.test.ts` |
| Component test pattern | `frontend/src/lib/admin/personPage.svelte.test.ts` |
| Steward e2e helpers | `frontend/e2e/steward.ts`, `frontend/e2e/audiences.spec.ts` |

## Approach

The section mirrors the shape the person page already uses: a list of what is true now, a
control to add, and a per-row control to take away, with all copy in `strings.ts` and all
decisions in a pure module (`lib/admin/grants.ts`) so the branch logic is unit-testable
without rendering.

Two decisions worth naming. First, the picker offers *journals*, sourced from the people list
the page already fetches — no new endpoint, and it naturally excludes the person's own journal
because a Journaler's own row is the one whose `journal_id` matches. Second, revoke is not
behind a confirm dialog: `docs/UX-PRINCIPLES.md` forbids unsaved-changes modals and the page
already sets the precedent of an always-visible warning above the button (the re-issue block).
Revoke says what it will and will not do — access ends, nothing anybody wrote is touched — and
that sentence is exactly the one `revoke_viewer`'s docstring makes true.

The section renders for every person, Journaler included: item 1 of `FUTURE-IDEAS.md` is
precisely that a Journaler may also read somebody else's journal, and hiding the control for
them is the bug this feature exists to stop repeating.

Considered and rejected: checkbox-per-journal with a single Save (turns a mis-tick into a
silent revoke, and the API is deliberately per-grant); putting the control on the people list
row (the list is a directory, and every per-person action already lives on the person page).

## Implementation Steps

### Step 1 — API client

**Model:** sonnet — a new interface plus three functions modelled on the file's existing shape.

Modify `frontend/src/lib/api/admin.ts`. Add after the `AdminAudience` interface (line 61):

```ts
/** Mirrors `PersonGrantOut`. One journal this person has been granted read access to. */
export interface PersonGrant {
	journal_id: string;
	journal_title: string;
	journaler_display_name: string;
	journaler_person_id: string;
}
```

Add after `createViewer` (line 81):

```ts
export function listPersonGrants(
	personId: string,
	fetchFn?: typeof fetch
): Promise<PersonGrant[]> {
	return request<PersonGrant[]>(`/admin/people/${personId}/grants`, { fetchFn });
}

/**
 * Give an existing person read access to one more journal.
 *
 * `audience_ids` is deliberately omitted: the server defaults them into the journal's
 * standing audience, which is the same thing `routes/admin/+page.svelte::addViewer` does by
 * hand when creating a Viewer. Sending an empty array would mean something else entirely —
 * granted, but in no group, so nothing to read.
 *
 * Returns the person's full grant list, so callers re-render from the response.
 */
export function grantJournal(personId: string, journalId: string): Promise<PersonGrant[]> {
	return request<PersonGrant[]>(`/admin/people/${personId}/grants`, {
		method: 'POST',
		body: { journal_id: journalId }
	});
}

export function revokeJournal(personId: string, journalId: string): Promise<PersonGrant[]> {
	return request<PersonGrant[]>(`/admin/people/${personId}/grants/${journalId}`, {
		method: 'DELETE'
	});
}
```

### Step 2 — Copy

**Model:** haiku — plain additions to a string table; `strings.copy.test.ts` and
`strings.hardcoded.test.ts` are the verifier.

Modify `frontend/src/lib/strings.ts`, inside the `admin:` object (starts line 74). Add:

```ts
		grantsHeading: 'Journals they can read',
		grantsNone: (name: string) => `${name} can't read anyone's journal yet.`,
		grantsRow: (journaler: string) => `${journaler}'s journal`,
		grantAdd: 'Give them another journal to read',
		grantJournalLabel: 'Whose journal?',
		grantSubmit: 'Give them access',
		grantWorking: 'Giving access…',
		grantNoneToAdd: "They can already read everyone else's journal.",
		grantRevoke: 'Take this away',
		grantRevoking: 'Taking it away…',
		grantRevokeExplain:
			"They'll stop seeing this journal straight away. Nothing anyone wrote is deleted, and you can give it back later.",
```

### Step 3 — Presentation helpers

**Model:** sonnet — small pure module, but `grantableJournals`' exclusions are the logic the
whole section hangs on.

Create `frontend/src/lib/admin/grants.ts`:

```ts
import type { AdminPerson, PersonGrant } from '$lib/api/admin';

/**
 * Pure presentation logic for the grant section, split out for the same reason
 * `lib/admin/people.ts` is: these functions choose which journal or which line of copy
 * applies, they never author it and they never fetch.
 */

/** One journal a Steward could hand somebody, named by its writer. */
export interface GrantableJournal {
	journal_id: string;
	journaler_display_name: string;
}

/**
 * Which journals are still on offer for this person.
 *
 * Three exclusions, and each one is a real bug if it is missed:
 *
 * * **Their own journal.** The server refuses it with a 409 (`SelfGrantError`), so offering
 *   it would be a control that exists only to fail.
 * * **Journals they already read.** `grant_viewer` is idempotent, so re-granting is harmless
 *   — but an option that does nothing is one an elder's helper has to think about (§19).
 * * **People with no journal.** `AdminPerson.journal_id` is also set for a *viewer* (it is
 *   the journal they were invited to read), so filtering on `journal_id` alone would offer
 *   another Viewer's invitation as if it were a journal to hand out.
 */
export function grantableJournals(
	people: AdminPerson[],
	person: AdminPerson | null,
	grants: PersonGrant[]
): GrantableJournal[] {
	const held = new Set(grants.map((grant) => grant.journal_id));
	return people
		.filter(
			(candidate) =>
				candidate.role === 'journaler' &&
				candidate.journal_id !== null &&
				candidate.id !== person?.id &&
				!held.has(candidate.journal_id)
		)
		.map((candidate) => ({
			journal_id: candidate.journal_id as string,
			journaler_display_name: candidate.display_name
		}))
		.sort((a, b) => a.journaler_display_name.localeCompare(b.journaler_display_name));
}
```

### Step 4 — The section on the person page

**Model:** sonnet — a new section in an existing file, following that file's own established
state/`refresh`/error shape.

Modify `frontend/src/routes/admin/people/[id]/+page.svelte`.

1. Extend the `$lib/api/admin` import with `listPersonGrants`, `grantJournal`, `revokeJournal`
   and `type PersonGrant`; add `import { grantableJournals } from '$lib/admin/grants';`.
2. Add state beside the existing declarations:

```ts
	let people = $state<AdminPerson[]>([]);
	let grants = $state<PersonGrant[]>([]);
	let grantJournalId = $state('');
	let granting = $state(false);
	let revokingGrant = $state('');
```

3. In `refresh()`, add `listPersonGrants(personId)` to the `Promise.all` and assign both the
   full people list and the grants:

```ts
			const [allPeople, personLinks, personDevices, personGrants] = await Promise.all([
				listPeople(),
				listLinks(personId),
				listDevices(personId),
				listPersonGrants(personId)
			]);
			people = allPeople;
			person = allPeople.find((candidate) => candidate.id === personId) ?? null;
			links = personLinks;
			devices = personDevices;
			grants = personGrants;
```

4. Add a derived list and two handlers:

```ts
	const grantable = $derived(grantableJournals(people, person, grants));

	async function addGrant(event: SubmitEvent) {
		event.preventDefault();
		if (grantJournalId === '') return;
		granting = true;
		error = '';
		try {
			grants = await grantJournal(personId, grantJournalId);
			grantJournalId = '';
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			granting = false;
		}
	}

	async function removeGrant(journalId: string) {
		revokingGrant = journalId;
		error = '';
		try {
			grants = await revokeJournal(personId, journalId);
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			revokingGrant = '';
		}
	}
```

5. Add the section to the markup, between the contact section (ends line 309) and the devices
   section:

```svelte
	<section class="flex flex-col gap-4">
		<h2 class="text-xl font-semibold">{strings.admin.grantsHeading}</h2>

		{#if grants.length === 0}
			<p data-testid="grant-empty">{strings.admin.grantsNone(person?.display_name ?? '')}</p>
		{:else}
			<ul class="flex flex-col gap-3">
				{#each grants as grant (grant.journal_id)}
					<li
						class="flex flex-col gap-2 rounded-xl border border-neutral-300 p-4"
						data-testid="grant-row"
					>
						<span class="text-lg">{strings.admin.grantsRow(grant.journaler_display_name)}</span>
						<!-- The warning is above the tap, not a dialog after it: §7 forbids modal
							 confirmations, and this is the one sentence that makes the action safe to
							 take — nothing anybody wrote is touched. -->
						<span class="text-neutral-700">{strings.admin.grantRevokeExplain}</span>
						<button
							class="min-h-touch w-full rounded-xl border border-neutral-400 disabled:opacity-60"
							onclick={() => removeGrant(grant.journal_id)}
							disabled={revokingGrant === grant.journal_id}
							data-testid="grant-revoke"
						>
							{revokingGrant === grant.journal_id
								? strings.admin.grantRevoking
								: strings.admin.grantRevoke}
						</button>
					</li>
				{/each}
			</ul>
		{/if}

		<!-- A plain disclosure, not a modal — the same pattern the people list uses for its
			 two create forms. -->
		<details class="rounded-xl border border-neutral-300 p-4">
			<summary class="flex min-h-touch items-center text-lg" data-testid="grant-add">
				{strings.admin.grantAdd}
			</summary>
			{#if grantable.length === 0}
				<p class="mt-4" data-testid="grant-none-to-add">{strings.admin.grantNoneToAdd}</p>
			{:else}
				<form class="mt-4 flex flex-col gap-4" onsubmit={addGrant}>
					<label class="flex flex-col gap-2">
						<span>{strings.admin.grantJournalLabel}</span>
						<select
							class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
							bind:value={grantJournalId}
							data-testid="grant-journal"
							required
						>
							{#each grantable as journal (journal.journal_id)}
								<option value={journal.journal_id}>{journal.journaler_display_name}</option>
							{/each}
						</select>
					</label>
					<button
						class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
						type="submit"
						disabled={granting}
						data-testid="grant-submit"
					>
						{granting ? strings.admin.grantWorking : strings.admin.grantSubmit}
					</button>
				</form>
			{/if}
		</details>
	</section>
```

### Step 5 — Unit tests

**Model:** haiku — cases and expectations are fully enumerated in the Tests table.

Create `frontend/src/lib/admin/grants.test.ts` for the pure helper, and extend
`frontend/src/lib/admin/personPage.svelte.test.ts` with the rendering cases, following that
file's existing fetch-mocking setup.

### Step 6 — e2e

**Model:** sonnet — a new Playwright spec that has to drive two browser contexts and the
Viewer's journal switcher.

Create `frontend/e2e/admin-grants.spec.ts`, using the helpers in `frontend/e2e/steward.ts` and
`frontend/e2e/viewer.ts` and modelled on `frontend/e2e/audiences.spec.ts`.

## Tests

Frontend unit fixtures: Vitest + `@testing-library/svelte`, per
`frontend/src/lib/admin/personPage.svelte.test.ts`.

| Test name | Setup | Expected result |
|---|---|---|
| `grantableJournals excludes the person's own journal` | `people` includes Journaler J; `person` is J | J's journal is not in the result |
| `grantableJournals excludes journals already granted` | Journalers A and B; `grants` holds A | Only B is returned |
| `grantableJournals excludes viewers that carry a journal_id` | A `role: 'viewer'` person whose `journal_id` is set | Not returned — a Viewer's `journal_id` is an invitation, not a journal to hand out |
| `grantableJournals sorts by journaler name` | Journalers "Ruth", "Alan" | Alan first |
| `grantableJournals returns [] when there is nothing to offer` | Only the person themself is a journaler | `[]` |
| `person page lists granted journals` | `listPersonGrants` resolves two grants | Two `grant-row` elements, each naming its journaler |
| `person page shows the empty line with no grants` | `listPersonGrants` resolves `[]` | `grant-empty` present, no `grant-row` |
| `person page shows the revoke explanation before the button` | One grant | The `grantRevokeExplain` copy is rendered in the same row as `grant-revoke` |
| `granting re-renders from the response` | `grantJournal` resolves a two-entry list | Two `grant-row` elements, `grant-journal` reset to `''` |
| `revoking re-renders from the response` | Two grants, `revokeJournal` resolves one | One `grant-row` |
| `a failed grant surfaces the server's detail` | `grantJournal` rejects with `ApiError(409, 'They already write this journal.')` | `admin-error` carries that exact text; the grant list is unchanged |
| `the add form is replaced by an explanation when nothing is grantable` | Only journal is the person's own | `grant-none-to-add` present, no `grant-journal` select |

e2e (`frontend/e2e/admin-grants.spec.ts`):

| Test name | Setup | Expected result |
|---|---|---|
| `a Steward grants an existing Viewer a second journal` | Two Journalers with published standing entries, one Viewer invited to the first | After granting from `/admin/people/[id]`, the Viewer's shell shows `journal-switcher` with two options and `/feed` carries entries from both |
| `revoking removes the second journal from the reader's app` | As above, then revoke | The switcher disappears (one journal left) and the revoked journal's `/journals/<id>` no longer renders its entries |

## Verification

```powershell
cd frontend; npm run lint
cd frontend; npm run check
cd frontend; npm run test:unit -- src/lib/admin
cd frontend; npx playwright test e2e/admin-grants.spec.ts e2e/viewer-no-leak.spec.ts e2e/ux-rules.spec.ts
```

`ux-rules.spec.ts` and `a11y.spec.ts` are in scope because this adds a `<select>`, a
`<details>` and two buttons to an elder-adjacent admin screen — touch targets and label
association are asserted there, not here.
