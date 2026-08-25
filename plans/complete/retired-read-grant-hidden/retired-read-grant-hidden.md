# Plan: Hide retired read-grants on the Steward's people screens (BACKLOG #9)

## Context

`PersonJournalOut.retired` marks a read-grant whose Journaler was removed: the journal has
already left that Viewer's app, but the `Grant` and the `journals` entry stay so the Steward's
screens can render it honestly. Nothing on the frontend reads the flag, so both admin screens
still say "Reads Grandma's journal" for a grant that is gone — copy the app cannot honour, and
made worse by the 2026-08-25 fix that replaced the vague "Reads the journal" with a named
journal (`docs/BACKLOG.md` item 9).

The chosen treatment is **hide**: a retired read-grant stops being named at all, and retirement
surfaces only where `writtenJournalId`'s export-link case already needs it (the removed
Journaler's own page). Hiding also forces a second fix — see Approach.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The filter to change | `frontend/src/lib/admin/people.ts::readJournals` (line 117) |
| Label builder both screens share | `frontend/src/lib/admin/people.ts::relationshipLabels` (line 132) |
| People-list row summary | `frontend/src/lib/admin/people.ts::personSummary` (line 147) |
| Generic per-role fallback | `frontend/src/lib/admin/people.ts::roleLabel` (line 37) — sole consumer is `personSummary` |
| Copy | `frontend/src/lib/strings.ts` `admin` block, lines 92–99 |
| Consumer A (people list) | `frontend/src/routes/admin/+page.svelte:122` (`personSummary`) |
| Consumer B (person page) | `frontend/src/routes/admin/people/[id]/+page.svelte:345-349` (`person-relationships` `<ul>`) |
| **Backend precedent — do not re-derive** | `backend/src/evertold/api/admin.py:129-152` `_person_grants` already drops journals with `retired_at is not None` from the Steward's grants list, and `backend/src/evertold/journals/service.py:144` drops them from the Viewer's own switcher |
| Type carrying the flag | `frontend/src/lib/api/admin.ts::PersonJournal.retired` |
| Unit test fixtures | `frontend/src/lib/admin/people.test.ts` `person()` (line 17) / `journal()` (line 43, `retired: false` default) |

**No backend change is needed.** `_person_grants` already filters retired journals out of the
"Journals they can read" section, so hiding retired reads from the labels makes the two halves
of the person page agree rather than diverge.

## Approach

Filter `retired` entries out of `readJournals`, which is semantically exact ("journals this
person may read" — a retired one they may not) and whose only consumer is `relationshipLabels`,
so one edit fixes both screens. This mirrors the backend's own rule at `admin.py:129-152`.

Hiding alone is not enough. Once a Viewer's only grant is retired, `relationshipLabels` returns
`[]` and `personSummary` falls back to `roleLabel` → `strings.admin.roleViewer` =
**"Reads the journal"** — the exact vague copy item #8's fix removed, and still false. The
person page meanwhile renders an empty `<ul>`. So a second change: a new
`strings.admin.readsNothing` and a shared `personRelationshipLines()` that both screens call, so
"they read nothing right now" is stated once, in one place. This also fixes the same wrong
sentence today for a Viewer whose grant was *revoked* rather than retired.

Deliberately left alone: `writtenJournalId` (a removed Journaler's own page must keep naming
their retired journal so the export link resolves — that page already carries
`person-removed-banner`), `person_roles` on the backend (a Viewer with no live grant is still a
Viewer; restoring the Journaler un-retires the journal at `people/service.py:525` and the grant
was never deleted, so the label comes back on its own), and `roleLabel` itself (it stays the
"we only know the role" answer for a stale payload with no `journals` array).

## Implementation Steps

**Model profile:** 0 opus · 6 sonnet · 0 haiku — assumes `/implement-plan` runs on Sonnet. No
escalation needed: every step is a small, fully-specified edit to pure presentation logic with a
Vitest backstop, and nothing here touches a silent-failure invariant (no dates, no async, no
persistence, no migration).

### Step 1 — Add the honest fallback string
**Model:** sonnet — one-line copy addition next to the labels it joins.

File: `frontend/src/lib/strings.ts`. In the `admin` block, immediately after
`isSteward: 'Looks after the family',` (line 99), add:

```ts
		// A person who holds the Viewer role but has no live grant right now — either the
		// Steward revoked it, or its Journaler was removed and the journal retired
		// (`PersonJournal.retired`, hidden by `admin/people.ts::readJournals`). `roleViewer`
		// used to stand in here and said "Reads the journal", which is the one thing that is
		// not true of them.
		readsNothing: 'No journal to read right now',
```

Leave `roleViewer` (line 94) in place — `roleLabel` still uses it for the stale-payload case.

### Step 2 — Hide retired reads and add the shared fallback line
**Model:** sonnet — pure functions, fully specified, covered by Step 4's tests.

File: `frontend/src/lib/admin/people.ts`.

**2a.** Replace `readJournals` (lines 115–118, including its doc comment) with:

```ts
/**
 * Journals this person may *read*, right now. Empty for somebody who only writes.
 *
 * `retired` entries are excluded, not marked: a journal is retired because its Journaler was
 * removed, which already took it out of that Viewer's switcher and feed
 * (`journals/service.py::list_journals` filters the same column), so naming it here states
 * access the Viewer does not have. The Steward's grants section below already agrees —
 * `api/admin.py::_person_grants` drops the same rows server-side. The entry stays in
 * `person.journals` so the *removed Journaler's* own page can still resolve its export link.
 *
 * Restoring the Journaler un-retires the journal and the label returns on its own: the `Grant`
 * is never deleted, only the journal's `retired_at` is stamped.
 */
export function readJournals(person: AdminPerson | null): PersonJournal[] {
	return person?.journals?.filter((entry) => entry.relation === 'reads' && !entry.retired) ?? [];
}
```

**2b.** `relationshipLabels` is unchanged. Directly above `personSummary`, add:

```ts
/**
 * The lines that describe this person, never empty.
 *
 * `relationshipLabels` returns `[]` for somebody with a role but nothing to name — a Viewer
 * whose last grant was revoked, or one whose only grant is now retired. Both screens need a
 * sentence there, and it must not be `roleViewer` ("Reads the journal"), which is precisely
 * the claim that is false for them.
 *
 * The `journals`-array check is the distinction that matters: an array that is present and
 * carries no live read is a person we *know* reads nothing. An array missing entirely is a
 * stale or older-server payload where we know only the role — `roleLabel` is the honest answer
 * to that, and stays the fallback.
 */
export function personRelationshipLines(person: AdminPerson): string[] {
	const labels = relationshipLabels(person);
	if (labels.length > 0) return labels;
	const roles = person.roles?.length ? person.roles : [person.role];
	if (person.journals !== undefined && roles.includes('viewer')) {
		return [strings.admin.readsNothing];
	}
	return [roleLabel(person)];
}
```

**2c.** Rewrite `personSummary` (lines 142–150, doc comment included) to delegate, so the two
screens cannot drift:

```ts
/**
 * The people list's one-line role summary: `personRelationshipLines`, joined. The person's own
 * page renders the same lines as a list, so the row and the page never describe somebody
 * differently.
 */
export function personSummary(person: AdminPerson): string {
	return strings.admin.roleJoin(personRelationshipLines(person));
}
```

### Step 3 — Render the shared lines on the person page
**Model:** sonnet — small swap, but it is the second of the two consumers and must not be missed.

File: `frontend/src/routes/admin/people/[id]/+page.svelte`.

- In the `$lib/admin/people` import block (lines 44–49), replace `relationshipLabels` with
  `personRelationshipLines`, keeping the list alphabetical:
  `deviceStatusLabel, linkStatusLabel, personRelationshipLines, writtenJournalId`.
- At line 347, change `{#each relationshipLabels(person) as label, index (index)}` to
  `{#each personRelationshipLines(person) as label, index (index)}`.

`frontend/src/routes/admin/+page.svelte` needs **no** change — it already calls `personSummary`.

### Step 4 — Update and extend the unit tests
**Model:** sonnet — two existing assertions invert, which needs care rather than bulk generation.

File: `frontend/src/lib/admin/people.test.ts`. Import `personRelationshipLines` alongside the
existing names.

**Two existing tests now assert the old, wrong copy and must be rewritten, not deleted:**

1. In `describe('relationshipLabels')`, the test
   `'names a retired read journal exactly like a live one — `.retired` is never consulted (documents a gap)'`
   (line 601). Rename to `'omits a retired read journal — the Viewer no longer has that access'`
   and change the expectation to `expect(relationshipLabels(viewer)).toEqual([])`. Keep the
   fixture; rewrite the comment to cite `api/admin.py::_person_grants` as the matching
   server-side rule instead of describing a gap.
2. In `describe('personSummary')`, the test
   `'falls back to roleLabel when there is nothing to name, so the row is never blank'`. Rename
   to `'says the Viewer reads nothing rather than "Reads the journal" when no grant is live'`
   and change the expectation to `expect(personSummary(viewer)).toBe(strings.admin.readsNothing)`.

Then add the new cases from the Tests table below, in a new `describe('personRelationshipLines')`
block placed between the `relationshipLabels` and `personSummary` blocks.

### Step 5 — Update the two component tests
**Model:** sonnet — same inversion at the DOM layer, across two files.

**File: `frontend/src/lib/admin/adminPage.svelte.test.ts`.**

- Rewrite `'names a retired read journal exactly like a live one, with no indication access is gone (documents a gap)'`
  (line 191) as `'stops naming a read journal once its Journaler is removed'`: same fixture,
  assert `expect(row).not.toHaveTextContent(strings.admin.readsJournal('Grandma'))` **and**
  `expect(row).toHaveTextContent(strings.admin.readsNothing)`.
- Rewrite `'falls back to the generic role label for a Viewer with no current grant, so the row is never blank'`
  — its `expect(row).toHaveTextContent(strings.admin.roleViewer)` is now wrong. Rename to
  `'tells the Steward a Viewer with no grant reads nothing, rather than "Reads the journal"'`
  and assert `strings.admin.readsNothing`.

**File: `frontend/src/lib/admin/personPage.svelte.test.ts`.**

- Rewrite `"names a retired read journal exactly like a live one, on this person's own page too (documents a gap)"`
  (line 649) as
  `"stops naming a read journal on this person's own page once its Journaler is removed"`: same
  fixture, assert
  `expect(relationships).not.toHaveTextContent(strings.admin.readsJournal('Grandma'))` and
  `expect(relationships).toHaveTextContent(strings.admin.readsNothing)`.
- Leave `'does not repeat the generic role badge above the named relationships list'` untouched
  — its fixture has a live (`retired: false`) grant, so the fallback never fires and
  `queryByText(strings.admin.roleViewer)` still finds nothing.
- `'renders multiple read-journal entries in journals-array order, not alphabetised (documents current behaviour)'`
  also uses `retired: false` throughout and is unaffected. Confirm, do not edit.

Note: `personPage.svelte.test.ts` has no `journal()` factory — it inlines full `PersonJournal`
literals, so every new fixture there must spell out `retired` explicitly.

### Step 6 — Close the backlog entry
**Model:** sonnet — doc edit that must match the house style of the entries around it.

File: `docs/BACKLOG.md`.

- Delete the whole of
  `### 9. A retired read-grant is shown identically to a live one on both admin people screens`
  (lines 60–91) and the now-empty `## P2 — Copy the app cannot honour` heading above it
  (line 58), together with its surrounding `---` separators.
- Extend the closed-items paragraph in the preamble (the sentence ending "…item 9 below is a gap
  found while fixing it, not the same defect.", lines 20–23) so it records item 9 as closed
  instead: retired read-grants are now hidden from `relationshipLabels` via
  `frontend/src/lib/admin/people.ts`'s `readJournals`, matching the server-side rule already in
  `backend/src/evertold/api/admin.py::_person_grants`, and a Viewer with no live grant reads
  `strings.admin.readsNothing` rather than the generic "Reads the journal".
- Do **not** renumber the remaining items (7 and 8) — the file's own note records the numbering
  as fixed on 2026-08-14 and the entries cross-reference each other by number.

## Tests

Shared fixtures: `person()` / `journal()` in `frontend/src/lib/admin/people.test.ts` (lines 17
and 43); `journal()` in `adminPage.svelte.test.ts` (line 27); inline `PersonJournal` literals in
`personPage.svelte.test.ts`.

| Test name | Setup | Expected result |
|---|---|---|
| `readJournals` — `drops a retired entry and keeps a live one from the same person` | `person({ journals: [journal({ journal_id: 'j2', journaler_display_name: 'Sibling', relation: 'reads' }), journal({ journal_id: 'j3', journaler_display_name: 'Gone', relation: 'reads', retired: true })] })` | one entry, `journal_id === 'j2'` |
| `readJournals` — `leaves a retired writes entry out of scope` | `person({ journals: [journal({ relation: 'writes', retired: true })] })` | `[]` — it was never a read, and `writtenJournalId` still finds it |
| `relationshipLabels` — `omits a retired read journal — the Viewer no longer has that access` (rewrite of the line-601 gap test) | viewer, single `reads` entry with `retired: true` | `[]` |
| `relationshipLabels` — `still names a live read alongside a retired one` | viewer with one `retired: false` (`'Sibling'`) and one `retired: true` (`'Gone'`) reads entry | `[strings.admin.readsJournal('Sibling')]` |
| `relationshipLabels` — `still names the journal a removed Journaler writes` | `person({ roles: ['journaler'], journals: [journal({ relation: 'writes', retired: true })] })` | `[strings.admin.writesJournal]` — the export-link carve-out |
| `personRelationshipLines` — `says the Viewer reads nothing when their only grant is retired` | viewer, single `reads` entry `retired: true` | `[strings.admin.readsNothing]` |
| `personRelationshipLines` — `says the Viewer reads nothing when their grant was revoked` | `person({ role: 'viewer', roles: ['viewer'], journal_id: null, journals: [] })` | `[strings.admin.readsNothing]` |
| `personRelationshipLines` — `falls back to roleLabel when the journals array is missing entirely` | viewer fixture with `delete (stale as { journals?: unknown }).journals`, the same shape as the existing line-522 test | `[roleLabel(stale)]` — a stale payload is not evidence they read nothing |
| `personRelationshipLines` — `never adds the fallback for a Steward whose only retired grant is hidden` | `person({ role: 'steward', roles: ['steward'], is_steward: true, journal_id: null, journals: [journal({ relation: 'reads', retired: true })] })` | `[strings.admin.isSteward]` — no `readsNothing`, they hold no Viewer role |
| `personSummary` — `says the Viewer reads nothing rather than "Reads the journal" when no grant is live` (rewrite) | viewer, `journals: []` | `strings.admin.readsNothing` |
| adminPage — `stops naming a read journal once its Journaler is removed` (rewrite of line 191) | `listPeople` → one viewer "Bea" with a `retired: true` reads entry for "Grandma" | `admin-person-row` does **not** contain `readsJournal('Grandma')`; does contain `readsNothing` |
| adminPage — `tells the Steward a Viewer with no grant reads nothing, rather than "Reads the journal"` (rewrite) | viewer, `journals: []` | row contains `readsNothing`, not `roleViewer` |
| personPage — `stops naming a read journal on this person's own page once its Journaler is removed` (rewrite of line 649) | viewer with one inline `reads` `PersonJournal`, `retired: true` | `person-relationships` does **not** contain `readsJournal('Grandma')`; contains `readsNothing`; exactly one `<li>` |
| personPage — `still names the journal a removed Journaler writes, so the export link keeps its context` | `person({ roles: ['journaler'], journals: [{ journal_id: 'journal-own', journal_title: "Grandma's journal", journaler_display_name: 'Grandma', relation: 'writes', retired: true }] })` | `person-relationships` contains `strings.admin.writesJournal` |

## Verification

```powershell
cd frontend
npm run test:unit -- --run src/lib/admin/people.test.ts src/lib/admin/adminPage.svelte.test.ts src/lib/admin/personPage.svelte.test.ts
npm run test:unit -- --run
npm run check
npm run lint
```

The full Vitest run matters here, not just the three files: `personSummary` and
`relationshipLabels` have callers beyond the admin suite. `npm run check` must be 0 errors and
`npm run lint` 0 warnings.

Then hand the change to the **qa-boundary-tester** agent per the user-global workflow.

Manual smoke test (`npm run dev` with the demo seed, signed in as the Steward):

1. `/admin` — a Viewer who reads a live journal still reads "Reads &lt;Journaler&gt;'s journal".
2. Remove that Journaler from their own person page.
3. Back on `/admin`, the Viewer's row now reads "No journal to read right now · N devices · …",
   and their own page's "What they do here" list says the same — while the "Journals they can
   read" section below it is empty, as it already was.
4. Restore the Journaler; both screens name the journal again with no further action.
