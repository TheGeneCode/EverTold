# Plan: Remove mistakenly-added people — Phase 4: Admin UI + docs

## Notes for future plans (from phase 3)

- `RemovalImpactOut.blocked == "last_steward"` cannot occur for any real, signed-in Steward
  viewing anyone else's page: the viewing Steward is themselves live, and always counts toward
  `people/service.py::_live_steward_count(excluding target)`, so that count can never reach zero
  for a distinct target. It only fires for a Steward viewing *their own* page — where `"self"` is
  checked first and always wins instead. **Reason:** `_removal_block` compares the acting
  identity by value, not by re-validated liveness; a genuinely authenticated actor always counts.
  **How to apply:** don't spend UI-design effort trying to hand-reproduce a `"last_steward"`
  warning while testing by hand — it's unreachable through the app. Render it for type-safety
  and defense-in-depth (e.g. a person page loaded just as a second Steward removes themself
  elsewhere), but expect it to be effectively dead in manual/e2e testing; the two admin backend
  tests that exercise it (`test_admin_remove_person.py::test_delete_last_steward_is_409`,
  `::test_removal_impact_blocked_last_steward`) reach it only via a FastAPI dependency override.
- The four routes and their exact shapes, confirmed working end-to-end: `DELETE
  /api/admin/people/{id}` and `POST /api/admin/people/{id}/restore` both return the full
  `AdminPersonOut` (200, not 204); `GET /api/admin/people/{id}/removal-impact` returns
  `RemovalImpactOut`; `GET /api/admin/people?include_removed=true` returns every person.
  `AdminPersonOut.removed_at` and `PersonJournalOut.retired` are both present and populated as
  described in this phase's own "Critical Reference Files" table above.

## Phase Context

Phase 4 of 4. Phases 1–3 built the removal core, closed every read path, and put four endpoints
on the wire — `DELETE /api/admin/people/{id}`, `POST /api/admin/people/{id}/restore`,
`GET /api/admin/people/{id}/removal-impact`, and `GET /api/admin/people?include_removed=true` —
all working and tested, and all unreachable from the app.
This phase gives the Steward the control: a "Remove from the family" section that warns loudly
and hands them an export link before they touch anything irreversible-feeling, and a "Removed"
disclosure at the foot of the people list with Restore. It closes with the docs updates.
Run this after `remove-people-phase-03.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

Strategy index (decisions, naming rationale, out-of-scope list):
`c:/Users/localuser/dev/evertold/plans/remove-people/strategy-remove-people.md`.

## Context

The user's explicit requirement for this phase: when the person being removed **writes a
journal**, the screen must warn heavily and explain the consequences, and it must tell the
Steward how to export the journal *before* they remove them. `docs/UX-PRINCIPLES.md` §7 forbids
modal confirmations, so the warnings and the export link live above the button, in the pattern the
grant-revoke row already established on this same page.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Admin API client + types | `c:/Users/localuser/dev/evertold/frontend/src/lib/api/admin.ts` — `AdminPerson`, `PersonJournal`, `listPeople`, `revokeJournal` (the closest analogous mutation) |
| HTTP helper | `request<T>(path, { method, body, fetchFn })` from `$lib/api/client` |
| Pure presentation helpers | `c:/Users/localuser/dev/evertold/frontend/src/lib/admin/people.ts` (`roleLabel`, `sortPeople`, `writtenJournalId`, `readJournals`, `personLinkSummary`) and `lib/admin/grants.ts::grantableJournals` |
| Copy module (all user-facing strings) | `c:/Users/localuser/dev/evertold/frontend/src/lib/strings.ts` — the `admin: {` block starts at line ~74; grant-revoke copy at lines ~202–205 is the tone to match |
| Person page | `c:/Users/localuser/dev/evertold/frontend/src/routes/admin/people/[id]/+page.svelte` — `refresh()` at line ~72, `writes`/`writesAJournal` deriveds at line ~101, the grant-revoke row at line ~468, the devices section at the end |
| People list page | `c:/Users/localuser/dev/evertold/frontend/src/routes/admin/+page.svelte` — `journalers` derived at line ~24, the people `<ul>` at line ~99, the export link at line ~117 |
| Destructive-action pattern to copy | the grant-revoke `<li>` in the person page: explanation sentence above the tap, `min-h-touch`, `data-testid`, no modal |
| Export page route (the "export first" target) | `resolve('/admin/journals/[id]/export', { id })` — used already at `routes/admin/+page.svelte:121` |
| Vitest component-test precedent | `c:/Users/localuser/dev/evertold/frontend/src/lib/admin/personPage.svelte.test.ts`, `lib/admin/grants.test.ts`, `lib/admin/people.test.ts` |
| e2e precedent | `c:/Users/localuser/dev/evertold/frontend/e2e/admin-grants.spec.ts` and `e2e/revoke.spec.ts`; helpers in `e2e/fixtures.ts`, `e2e/journaler.ts` |

## Approach

The judgment lives in a pure module, `lib/admin/removal.ts`, so the warning set is unit-tested
without a browser: `removalWarnings(impact)` returns the ordered list of sentences that apply,
and the Svelte file only renders them. The person page fetches the impact on load (one extra
Steward-only request, no race with opening a disclosure) and switches its `listPeople()` call to
`listPeople(true)` — without that, the page goes blank the instant the removal succeeds, because
the default listing no longer contains the person it is displaying. The people list fetches once
with `include_removed=true` and splits the result itself, so nobody can appear in both halves.
Two existing pickers get filters they now need: `grantableJournals` must not offer a removed
person's retired journal, and the people list's `journalers` derived must not offer one as a
new Viewer's target.

## Implementation Steps

**Model profile:** 1 opus · 4 sonnet · 1 haiku — assumes `/implement-plan` runs on Sonnet;
`opus` steps escalate to a subagent.

### Step 1 — Copy in `lib/strings.ts`

**Model:** haiku — fully specified literal additions to one object, caught by `npm run check`
(every key below is referenced by name in Steps 3–5) and substantial enough to batch.

In `c:/Users/localuser/dev/evertold/frontend/src/lib/strings.ts`, inside the `admin: {` object, add
the following keys immediately after `surfaceFeed` (or after the last `surface*` key, wherever
that block ends). Match the surrounding tone: plain language, second person, no jargon, never
blame the Steward.

```ts
		removeHeading: 'Take them out of the family',
		removeExplain: (name: string) =>
			`${name} will stop being able to open Evertold, and their name comes off every list. Nothing anyone wrote is deleted, and you can put them back.`,
		removeButton: (name: string) => `Take ${name} out of the family`,
		removeWorking: 'Taking them out…',
		removeDisclose: 'Take them out of the family',
		// Shown when the person writes a journal — the heavy case. Deliberately three separate
		// sentences the Steward reads one at a time, not one long paragraph.
		removeWritesHeading: 'Read this first',
		removeWritesJournal: (name: string, title: string) =>
			`${name} writes ${title}. That journal will stop: no more questions will be sent, and it will disappear from everyone's Evertold.`,
		removeWritesEntries: (count: number, name: string) =>
			count === 1
				? `${name} has written 1 memory. It is not deleted — but nobody in the family will see it any more.`
				: `${name} has written ${count} memories. They are not deleted — but nobody in the family will see them any more.`,
		removeWritesNoEntries: (name: string) =>
			`${name} hasn't written anything yet, so there are no memories to lose.`,
		removeWritesReaders: (count: number) =>
			count === 1
				? '1 person reads this journal. It will vanish from their Evertold.'
				: `${count} people read this journal. It will vanish from their Evertold.`,
		removeExportFirst:
			'If you might want these memories one day, save a copy of the journal before you take them out. You can still do it afterwards — but do it now and you cannot forget.',
		removeExportAction: 'Save a copy of this journal first',
		removeReads: (count: number) =>
			count === 1
				? "They'll stop being able to read 1 journal."
				: `They'll stop being able to read ${count} journals.`,
		removeDevices: (count: number) =>
			count === 1
				? "Their 1 device will be signed out. It won't be signed back in when you put them back — they'll need a new link."
				: `Their ${count} devices will be signed out. They won't be signed back in when you put them back — they'll need new links.`,
		removeBlockedSelf: "You can't take yourself out of the family.",
		removeBlockedLastSteward:
			'There has to be at least one person looking after the family, and right now that is only you.',
		// The removed half of the people list, and the way back.
		removedHeading: 'People you took out',
		removedExplain:
			'They cannot open Evertold and their name is off every list. Everything they were part of is still here, so putting them back gives them the same journals and the same groups.',
		removedOn: (date: string) => `Taken out on ${date}`,
		removedNone: 'Nobody.',
		restoreButton: (name: string) => `Put ${name} back`,
		restoreWorking: 'Putting them back…',
		restoreNote:
			'Their devices stay signed out, so send them a new link. If they write a journal, it comes back with its questions switched off — choose a schedule when you are ready.',
		personRemovedBanner: (name: string) => `${name} is not part of the family right now.`,
```

`npm run format` owns the line breaks in the ternaries — write them plainly and let Prettier
reflow.

### Step 2 — API client additions

**Model:** sonnet — three thin wrappers plus two type edits, modelled on the existing exports in
the same file.

In `c:/Users/localuser/dev/evertold/frontend/src/lib/api/admin.ts`:

**2a** — add `retired: boolean;` to `interface PersonJournal` with the comment
`/** Retired because its writer was removed. Gone from every Viewer's app; entries and export intact. */`.

**2b** — add to `interface AdminPerson`:

```ts
	/** When a Steward took them out of the family, or null. Only `listPeople(true)` returns
	 *  anyone with this set. */
	removed_at: string | null;
```

**2c** — add the new response interface after `PersonGrant`:

```ts
/** Mirrors `RemovalImpactOut`. What removing this person would do — read before the control. */
export interface RemovalImpact {
	person_id: string;
	display_name: string;
	writes_journal_id: string | null;
	writes_journal_title: string | null;
	entry_count: number;
	reader_count: number;
	reads_count: number;
	device_count: number;
	blocked: 'last_steward' | 'self' | null;
}
```

**2d** — change `listPeople` and add the three calls:

```ts
export function listPeople(
	includeRemoved = false,
	fetchFn?: typeof fetch
): Promise<AdminPerson[]> {
	const query = includeRemoved ? '?include_removed=true' : '';
	return request<AdminPerson[]>(`/admin/people${query}`, { fetchFn });
}

export function fetchRemovalImpact(
	personId: string,
	fetchFn?: typeof fetch
): Promise<RemovalImpact> {
	return request<RemovalImpact>(`/admin/people/${personId}/removal-impact`, { fetchFn });
}

/** Take somebody out of the family. Reversible — deletes nothing. Returns them with
 *  `removed_at` set, so the caller re-renders from the response rather than guessing. */
export function removePerson(personId: string): Promise<AdminPerson> {
	return request<AdminPerson>(`/admin/people/${personId}`, { method: 'DELETE' });
}

export function restorePerson(personId: string): Promise<AdminPerson> {
	return request<AdminPerson>(`/admin/people/${personId}/restore`, { method: 'POST' });
}
```

`listPeople`'s existing single-argument callers passed `fetchFn` positionally — grep for
`listPeople(` across `frontend/src` and `frontend/e2e` and update every call site to the new
signature (`listPeople()` stays valid; `listPeople(fetch)` becomes `listPeople(false, fetch)`).
`npm run check` will name any you miss.

### Step 3 — `lib/admin/removal.ts`, the pure judgment

**Model:** sonnet — a new pure module modelled directly on `lib/admin/grants.ts`, with the
warning set fully specified below and its own unit tests in Step 6.

Create `c:/Users/localuser/dev/evertold/frontend/src/lib/admin/removal.ts`:

```ts
import type { AdminPerson, RemovalImpact } from '$lib/api/admin';
import { strings } from '$lib/strings';

/**
 * Pure presentation logic for taking somebody out of the family, split out for the same reason
 * `lib/admin/grants.ts` is: these functions choose which sentence applies, they never author it
 * and they never fetch.
 */

export function isRemoved(person: AdminPerson): boolean {
	return person.removed_at !== null;
}

export function livePeople(people: AdminPerson[]): AdminPerson[] {
	return people.filter((person) => !isRemoved(person));
}

export function removedPeople(people: AdminPerson[]): AdminPerson[] {
	return people.filter(isRemoved);
}

/**
 * Why removal is refused, in words, or null when it is allowed.
 *
 * Read from `impact.blocked`, which the server computes with the same helper `remove_person`
 * raises on — so the sentence on screen and the 409 the button would have produced cannot
 * disagree.
 */
export function removalBlockedReason(impact: RemovalImpact | null): string | null {
	if (impact === null) return null;
	if (impact.blocked === 'self') return strings.admin.removeBlockedSelf;
	if (impact.blocked === 'last_steward') return strings.admin.removeBlockedLastSteward;
	return null;
}

/**
 * Every consequence that applies, heaviest first.
 *
 * The journal comes first and always: the user's requirement for this screen is that removing
 * somebody who *writes* is warned about heavily, in plain sentences, before the control. A
 * Viewer-only removal produces the short list, which is correct — there is nothing heavy about
 * it, and padding it would teach the Steward to skim the one that matters.
 */
export function removalWarnings(impact: RemovalImpact | null): string[] {
	if (impact === null) return [];
	const name = impact.display_name;
	const warnings: string[] = [];
	if (impact.writes_journal_id !== null) {
		warnings.push(
			strings.admin.removeWritesJournal(name, impact.writes_journal_title ?? '')
		);
		warnings.push(
			impact.entry_count === 0
				? strings.admin.removeWritesNoEntries(name)
				: strings.admin.removeWritesEntries(impact.entry_count, name)
		);
		if (impact.reader_count > 0) {
			warnings.push(strings.admin.removeWritesReaders(impact.reader_count));
		}
	}
	if (impact.reads_count > 0) warnings.push(strings.admin.removeReads(impact.reads_count));
	if (impact.device_count > 0) warnings.push(strings.admin.removeDevices(impact.device_count));
	return warnings;
}

/**
 * Whether to offer the "save a copy first" link, and for which journal.
 *
 * Only when there is something to lose: a journal with no memories in it is the mistaken-addition
 * case this whole feature exists for, and offering an export of an empty archive is a step that
 * only teaches the Steward that this screen's advice can be ignored.
 */
export function exportFirstJournalId(impact: RemovalImpact | null): string | null {
	if (impact === null || impact.writes_journal_id === null || impact.entry_count === 0) {
		return null;
	}
	return impact.writes_journal_id;
}
```

Also update `c:/Users/localuser/dev/evertold/frontend/src/lib/admin/grants.ts::grantableJournals`:
add a fourth exclusion to its docstring list and its filter — a removed candidate, whose journal
is retired:

```
 * * **People who are no longer in the family.** A removed person's journal is retired: it has
 *   left every Viewer's app, so offering it as something to grant would put a reader on a journal
 *   they cannot see.
```

Implement it by importing `isRemoved` from `$lib/admin/removal` and adding `!isRemoved(candidate)`
to the existing `.filter(({ candidate, written }) => …)` predicate.

### Step 4 — The person page: Remove / Restore section

**Model:** opus — this is the screen the user asked to be loud, and it carries two traps a
`sonnet` inline pass would plausibly walk into: `refresh()` must switch to
`listPeople(true)` or the page blanks itself the moment removal succeeds, and the warnings must
render *above* the control with no modal (UX-PRINCIPLES §7). It also owns the export-first
affordance, which is the user's stated requirement for this feature.

File: `c:/Users/localuser/dev/evertold/frontend/src/routes/admin/people/[id]/+page.svelte`.

**4a — imports.** Add to the existing `from '$lib/api/admin'` import block:
`fetchRemovalImpact`, `removePerson`, `restorePerson`, and `type RemovalImpact`. Add a new import:

```ts
	import {
		exportFirstJournalId,
		isRemoved,
		removalBlockedReason,
		removalWarnings
	} from '$lib/admin/removal';
```

`resolve` from `$app/paths` and `strings` from `$lib/strings` are already imported.

**4b — state.** Add beside the existing `$state` declarations (near `revoking`):

```ts
	let impact = $state<RemovalImpact | null>(null);
	let removingPerson = $state(false);
	let restoringPerson = $state(false);
```

**4c — `refresh()`.** Two changes inside the existing `Promise.all`:

```ts
			const [allPeople, personLinks, personDevices, personGrants, personImpact] =
				await Promise.all([
					// `true`: once this person is removed they are gone from the default listing, and
					// this page finds itself in that array. Without it the screen blanks the instant
					// the removal succeeds — the Steward's own action making the page look broken.
					listPeople(true),
					listLinks(personId),
					listDevices(personId),
					listPersonGrants(personId),
					fetchRemovalImpact(personId)
				]);
```

and assign `impact = personImpact;` alongside the other assignments. Leave the existing
`catch` alone — one failure putting the whole page into its error state is this page's
established behaviour.

**4d — deriveds.** Add after the existing `writesAJournal` derived:

```ts
	const removed = $derived(person !== null && isRemoved(person));
	const warnings = $derived(removalWarnings(impact));
	const blockedReason = $derived(removalBlockedReason(impact));
	const exportFirst = $derived(exportFirstJournalId(impact));
```

**4e — handlers.** Add after `removeGrant`:

```ts
	async function takeOutOfFamily() {
		if (removingPerson || blockedReason !== null) return;
		removingPerson = true;
		error = '';
		try {
			person = await removePerson(personId);
			// Counts and grants change with the removal (their journal is now retired), so the
			// whole page is re-read rather than patched — the same shape `addGrant` uses.
			await refresh();
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			removingPerson = false;
		}
	}

	async function putBackInFamily() {
		if (restoringPerson) return;
		restoringPerson = true;
		error = '';
		try {
			person = await restorePerson(personId);
			await refresh();
		} catch (caught) {
			error = caught instanceof ApiError ? caught.detail : strings.errors.generic;
		} finally {
			restoringPerson = false;
		}
	}
```

**4f — markup.** Two additions.

First, a banner at the **top** of the `<main>`, immediately after the page heading that shows
`person.display_name`, so a Steward opening a removed person's page is told before they read
anything else:

```svelte
	{#if removed && person}
		<p
			class="rounded-xl border-2 border-neutral-800 bg-neutral-100 p-4 text-lg"
			data-testid="person-removed-banner"
		>
			{strings.admin.personRemovedBanner(person.display_name)}
		</p>
	{/if}
```

Second, a new `<section>` as the **last** section of the page, after the devices section and
inside `<main>`:

```svelte
	<section class="flex flex-col gap-4">
		<h2 class="text-xl font-semibold">
			{removed ? strings.admin.removedHeading : strings.admin.removeHeading}
		</h2>

		{#if removed && person}
			<p>{strings.admin.removedExplain}</p>
			<p class="text-neutral-700">{strings.admin.restoreNote}</p>
			<button
				class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
				onclick={putBackInFamily}
				disabled={restoringPerson}
				data-testid="person-restore"
			>
				{restoringPerson
					? strings.admin.restoreWorking
					: strings.admin.restoreButton(person.display_name)}
			</button>
		{:else if person}
			<p>{strings.admin.removeExplain(person.display_name)}</p>

			{#if blockedReason}
				<p class="text-lg" data-testid="person-remove-blocked">{blockedReason}</p>
			{:else}
				<!-- A plain disclosure, like every other control on this screen. The warnings live
					 INSIDE it, above the button: §7 forbids modal confirmations, so the only place
					 the consequences can be read is next to the thing that causes them. -->
				<details class="rounded-xl border border-neutral-300 p-4">
					<summary
						class="flex min-h-touch items-center text-lg font-semibold"
						data-testid="person-remove-disclose"
					>
						{strings.admin.removeDisclose}
					</summary>

					{#if warnings.length > 0}
						<div class="mt-4 flex flex-col gap-2 rounded-xl border-2 border-neutral-800 p-4">
							<h3 class="text-lg font-semibold">{strings.admin.removeWritesHeading}</h3>
							<ul class="flex flex-col gap-2" data-testid="person-remove-warnings">
								{#each warnings as warning (warning)}
									<li>{warning}</li>
								{/each}
							</ul>
						</div>
					{/if}

					{#if exportFirst}
						<p class="mt-4">{strings.admin.removeExportFirst}</p>
						<a
							class="mt-2 flex min-h-touch items-center underline"
							href={resolve('/admin/journals/[id]/export', { id: exportFirst })}
							data-testid="person-remove-export"
						>
							{strings.admin.removeExportAction}
						</a>
					{/if}

					<button
						class="mt-4 min-h-touch-lg w-full rounded-xl border-2 border-neutral-800 text-lg disabled:opacity-60"
						onclick={takeOutOfFamily}
						disabled={removingPerson}
						data-testid="person-remove"
					>
						{removingPerson
							? strings.admin.removeWorking
							: strings.admin.removeButton(person.display_name)}
					</button>
				</details>
			{/if}
		{/if}
	</section>
```

Invariants this markup must keep: no `confirm()`, no modal, no `window.alert`; every tappable
thing carries `min-h-touch` or `min-h-touch-lg`; the button label is words, never an icon; and
the warnings are rendered before the button in DOM order, not merely positioned above it, so a
screen reader reaches them first.

If the file passes ~1000 lines after this (it starts at 584), extract the whole section into
`frontend/src/lib/admin/RemovePersonSection.svelte` taking `person`, `impact`, `removingPerson`,
`restoringPerson` and the two handlers as props — per CLAUDE.md's modularization rule.

### Step 5 — The people list: Removed disclosure and picker filters

**Model:** sonnet — one new disclosure plus two filter changes, all in one file.

File: `c:/Users/localuser/dev/evertold/frontend/src/routes/admin/+page.svelte`.

**5a** — import `livePeople`, `removedPeople` from `$lib/admin/removal`, and `formatDate` from
`$lib/admin/people`.

**5b** — change `refresh()` to `people = sortPeople(await listPeople(true));` with the comment:

```ts
			// One fetch including removed people, split below: two requests could disagree and
			// show somebody in both halves.
```

**5c** — split the rendering. Add two deriveds:

```ts
	const live = $derived(livePeople(people ?? []));
	const removed = $derived(removedPeople(people ?? []));
```

Change the existing people `<ul>` to iterate `live` instead of `people`, and change the
`{:else if people.length === 0}` empty-state guard to `{:else if live.length === 0}`.

**5d** — fix the new-Viewer journal picker. The `journalers` derived currently offers every person
with a written journal. Change it to skip removed people, since their journal is retired and a
new Viewer granted on it would see nothing:

```ts
	const journalers = $derived(
		livePeople(people ?? [])
			.map((person) => ({ person, journal_id: writtenJournalId(person) }))
			.filter((row) => row.journal_id !== null)
	);
```

**5e** — add the Removed disclosure as the **last** element inside `<main>`, after the two
add-person disclosures:

```svelte
	{#if removed.length > 0}
		<details class="rounded-xl border border-neutral-300 p-4">
			<summary
				class="flex min-h-touch items-center text-lg font-semibold"
				data-testid="admin-removed-people"
			>
				{strings.admin.removedHeading}
			</summary>
			<p class="mt-4">{strings.admin.removedExplain}</p>
			<ul class="mt-4 flex flex-col gap-3">
				{#each removed as person (person.id)}
					<li>
						<a
							class="flex min-h-touch-lg flex-col justify-center rounded-xl border border-neutral-300 p-4"
							href={resolve('/admin/people/[id]', { id: person.id })}
							data-testid="admin-removed-person-row"
						>
							<span class="text-lg font-semibold">{person.display_name}</span>
							<span class="text-neutral-700">
								{person.removed_at ? strings.admin.removedOn(formatDate(person.removed_at)) : ''}
							</span>
						</a>
					</li>
				{/each}
			</ul>
		</details>
	{/if}
```

Restore happens on the person's own page (Step 4), not inline here — one primary action per
screen, and the person page is where the Steward can see what they are putting back.

### Step 6 — Tests and docs

**Model:** sonnet — the unit cases come straight from the table below, but the e2e spec needs the
real `e2e/fixtures.ts` helpers read first, and the docs edits are judgment about wording.

**6a — `c:/Users/localuser/dev/evertold/frontend/src/lib/admin/removal.test.ts`** (new). Vitest,
modelled on `lib/admin/grants.test.ts`. Cover the `removal.ts` rows in the Tests table.

**6b — `c:/Users/localuser/dev/evertold/frontend/src/lib/admin/grants.test.ts`** — add the
removed-candidate case.

**6c — `c:/Users/localuser/dev/evertold/frontend/e2e/remove-people.spec.ts`** (new). Read
`e2e/admin-grants.spec.ts` and `e2e/fixtures.ts` first and reuse their Steward-bootstrap and
person-creation helpers rather than inventing new ones. Cover the two e2e rows below.

**6d — docs.** Three edits:

* `c:/Users/localuser/dev/evertold/docs/FUTURE-IDEAS.md` — item 9 ships. Follow the file's own
  convention for a shipped Tier-1 item (see how item 2's status is reflected there and how item 6
  notes `plans/entry-reactions/`): replace item 9's body with a one-line "Shipped — see
  `plans/complete/18 - remove-people/`" note, and **keep the item number** so item 1's
  "Pairs with item 1" cross-reference and `plans/V2-TIER-1.md`'s references stay valid.
* `c:/Users/localuser/dev/evertold/GLOSSARY.md` — add two terms in the file's existing format:
  **Removed** (a person a Steward took out of the family: cannot sign in, receives no mail, named
  on no list, every grant and group membership preserved so Restore is a true undo; `person.removed_at`)
  and **Retired** (a journal whose writer was removed: no cadence, absent from every Viewer's
  listing and feed, entries/shares/export untouched; `journal.retired_at`).
* `c:/Users/localuser/dev/evertold/README.md` — if it has a Steward-capabilities or admin list,
  add removing and restoring a person to it. If it does not, skip this edit rather than inventing
  a section.

## Tests

Frontend units in `frontend/src/lib/admin/removal.test.ts` unless noted; e2e in
`frontend/e2e/remove-people.spec.ts`. Build `RemovalImpact` fixtures inline as plain objects.

| Test name | Setup | Expected result |
|---|---|---|
| `removalWarnings names the journal, its entry count and its readers` | impact with `writes_journal_id`, `writes_journal_title: 'Mary\'s journal'`, `entry_count: 12`, `reader_count: 3` | 3 warnings (plus device line if set), journal sentence first, and the strings contain "12" and "3" |
| `removalWarnings says nothing was written when the journal is empty` | `writes_journal_id` set, `entry_count: 0` | includes `removeWritesNoEntries`, excludes `removeWritesEntries` |
| `removalWarnings omits the reader line when nobody reads it` | `reader_count: 0` | no reader sentence |
| `removalWarnings for a viewer-only person is short` | `writes_journal_id: null`, `reads_count: 2`, `device_count: 1` | exactly 2 warnings, neither mentioning a journal being written |
| `removalWarnings singularises one memory, one reader, one device` | `entry_count: 1`, `reader_count: 1`, `device_count: 1` | no "1 memories" / "1 people" / "1 devices" in any string |
| `removalWarnings on null impact is empty` | `null` | `[]` |
| `exportFirstJournalId offers the journal only when there are memories` | `entry_count: 3` then `entry_count: 0` then `writes_journal_id: null` | the id, then `null`, then `null` |
| `removalBlockedReason maps self and last_steward` | `blocked: 'self'`, `'last_steward'`, `null` | the two strings, then `null` |
| `livePeople and removedPeople partition the list` | 3 people, 1 with `removed_at` | 2 and 1, and no person in both |
| `grantableJournals skips a removed person's journal` (in `grants.test.ts`) | candidate with a written journal and `removed_at` set | that journal is not offered |
| `admin people list hides removed people from the main list` (e2e) | Steward creates a Viewer, opens their page, expands `person-remove-disclose`, taps `person-remove` | back on `/admin`, `admin-person-row` does not contain the name; `admin-removed-people` expands to a row that does |
| `removing a journaler warns and offers an export link, and restore brings them back` (e2e) | Steward creates a Journaler, writes one entry as them (reuse `e2e/journaler.ts`), returns to their admin page | `person-remove-warnings` names the journal and 1 memory, `person-remove-export` links to `/admin/journals/*/export`; after removing, `person-removed-banner` shows; tapping `person-restore` clears it |
| `personPage.svelte.test.ts` (existing) | no change beyond the new `listPeople(true)` mock signature | must still pass |
| `admin-grants.spec.ts`, `revoke.spec.ts`, `multi-role.spec.ts` (existing e2e) | no change | must still pass — the pickers gained filters that exclude nobody in those fixtures |

## Verification

```
cd c:/Users/localuser/dev/evertold/frontend && npm run test:unit -- --run
cd c:/Users/localuser/dev/evertold/frontend && npm run lint && npm run check
cd c:/Users/localuser/dev/evertold && just build-web
cd c:/Users/localuser/dev/evertold/frontend && npx playwright test --project=desktop-chromium --project=mobile-iphone remove-people.spec.ts
cd c:/Users/localuser/dev/evertold/frontend && npx playwright test --project=desktop-chromium --project=mobile-iphone admin-grants.spec.ts revoke.spec.ts multi-role.spec.ts
cd c:/Users/localuser/dev/evertold/backend && uv run pytest -x -q -n auto
```

Then the full gate, which is what this feature is finished against:

```
cd c:/Users/localuser/dev/evertold && just check
```

Manual smoke test (`just seed` then `just dev`, signed in as the Steward at `/admin`) — walk the
six steps in the strategy index's **End-to-End Verification** section, paying particular attention
to step 5: the warnings must be readable and specific *before* the button, and the export link
must open that journal's export page.
