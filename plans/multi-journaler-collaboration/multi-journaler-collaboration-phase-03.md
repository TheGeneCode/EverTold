## Phase Context
Phase 3 of 5. Phases 1–2 shipped the backend: `telling_group_id` on `EntryOut`/`PromptOut`,
writer-only `PromptOut.also_asked_names`, Viewer asks that accept a client-minted
`telling_group_id` (REST and the outbox prompt `create` op), and the Steward's
`POST /api/admin/shared-questions` (`{text, journal_ids}` → `{prompts: Prompt[]}`). This phase
builds the frontend data layer — types, the Dexie index, the outbox payload, the mirror query,
pure helpers and copy — with no visible UI yet (phases 4–5 mount it).
Strategy: `plans/multi-journaler-collaboration/strategy-multi-journaler-collaboration.md`.
Run after `multi-journaler-collaboration-phase-02.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes
from its checkpoint.

# Plan: Shared questions — frontend data layer

## Context
Linked tellings are found in the reader's own mirror (the pull only ever delivers entries
`visible_entry_filter` allows), so the frontend needs the field mirrored and indexed, a query
over it, and pure helpers that turn rows into "who else told this, and where to read it".

Paths in the steps below that start with `lib/` or `routes/` are relative to `frontend/src/`.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Wire types | `frontend/src/lib/api/entries.ts` (`Entry`, optional `audience_ids?` precedent), `frontend/src/lib/api/prompts.ts` (`Prompt`) |
| Dexie schema | `frontend/src/lib/sync/db.ts` (`version(9)` entries index string, `version(11)` last; `MirrorEntry`, `MirrorJournal`, `toMirrorEntry`) |
| Viewer ask write | `frontend/src/lib/sync/prompts.ts::askQuestion` (~line 145) |
| Client ids | `frontend/src/lib/sync/ids.ts::uuidv7` |
| Mirror queries | `frontend/src/lib/sync/mirror.ts` (741 lines — add, don't restructure) |
| Prompt card copy helpers | `frontend/src/lib/journaler/promptDisplay.ts` (`promptPrivacyNote` pattern) |
| Viewer journal list | `frontend/src/lib/viewer/selection.ts::readableJournals` |
| Admin journal list | `frontend/src/lib/api/admin.ts` (`AdminPerson.journals: PersonJournal[]`, `relation: 'writes' \| 'reads'`, `retired`) |
| Admin compose client | `frontend/src/lib/api/adminPrompts.ts::composeJournalPrompt` |
| Admin pure helpers | `frontend/src/lib/admin/prompts.ts` |
| Copy | `frontend/src/lib/strings.ts` (single `strings` object; `strings.copy.test.ts`, `strings.hardcoded.test.ts`) |
| Mirror test helpers | `frontend/src/lib/sync/test-helpers.ts`, `frontend/src/lib/sync/mirror/helpers.ts` |

## Approach
New wire fields are **optional** (`?: … | null`), following `Entry.audience_ids`: rows mirrored
before this release lack them, and optional typing is the truthful shape while sparing a dozen
fixtures. Dexie gets `version(12)` adding a `telling_group_id` index to `entries` only —
IndexedDB leaves null keys out of an index, which is exactly right for a lookup by a known group
id, and no cursor reset is needed because no group existed before this release. The rules for
which tellings show (published, not trashed, not a conflict copy, not this entry, journal known
to the reader) live in one pure function so both pages in phase 5 share them.

## Implementation Steps
**Model profile:** 0 opus · 5 sonnet · 0 haiku

### Step 1 — Types and the ask write
**Model:** sonnet — additive fields and one optional parameter.
- `lib/api/entries.ts::Entry`: add `telling_group_id?: string | null;` with a one-line doc:
  "Shared-question link (server-set, never written by the client). See lib/tellings.ts."
- `lib/api/prompts.ts::Prompt`: add `telling_group_id?: string | null;` and
  `also_asked_names?: string[] | null;` — doc: "Other Journalers this question also went to.
  Present only for the journal's writer; `null`/absent means not disclosed."
- `lib/sync/prompts.ts::askQuestion`: add a sixth parameter `tellingGroupId: string | null = null`.
  Set `telling_group_id: tellingGroupId` and `also_asked_names: null` on the optimistic row, and
  add `telling_group_id: tellingGroupId` to the enqueued `create` payload. Update the docstring:
  one call per recipient; the caller mints one id for all of them.
- `lib/api/asks.ts::askQuestion` (REST twin): add the same optional parameter and body key only
  if the function is still called anywhere outside tests; otherwise leave it.

### Step 2 — Dexie version 12
**Model:** sonnet — one schema version with a stated rule (`.stores()` replaces a table's whole index list).
In `lib/sync/db.ts`, after `version(11)`:
```ts
// Additive index, no upgrade function: `telling_group_id` links the answers to one shared
// question (lib/tellings.ts). Null keys stay out of the index, which is what a lookup by a
// known group wants. No cursor reset — no group existed before this version, so no mirrored
// row is missing a value it should have. `.stores()` replaces the table's whole index list,
// so version(9)'s entries indexes are restated verbatim.
this.version(12).stores({
	entries:
		'id, journal_id, is_deleted, is_conflict, conflict_of_entry_id, created_at, rev, telling_group_id, [journal_id+is_deleted+created_at+id], [is_deleted+created_at+id]'
});
```
Re-read `version(9)`'s entries string in the file and restate it exactly plus `telling_group_id`
(the string above is the version(9) value at planning time).

### Step 3 — Mirror query and pure helpers
**Model:** sonnet — small pure functions with a specified contract.
- `lib/sync/mirror.ts`: add
  ```ts
  /** Every mirrored entry in this group, unfiltered — `lib/tellings.ts::otherTellings` decides what shows. */
  export async function entriesInTellingGroup(database: EvertoldDb, groupId: string): Promise<MirrorEntry[]> {
  	return database.entries.where('telling_group_id').equals(groupId).toArray();
  }
  ```
  (match the parameter naming/type the neighbouring exported helpers use for the db handle).
- New `lib/tellings.ts`:
  ```ts
  export interface Telling { entryId: string; journalerName: string; own: boolean; heading: string; }

  /** The other tellings of `entry` a reader should see, sorted by journalerName. */
  export function otherTellings(
  	entry: Pick<Entry, 'id' | 'telling_group_id'>,
  	candidates: readonly MirrorEntry[],
  	journals: readonly MirrorJournal[],
  	personId: string
  ): Telling[];
  ```
  Rules: return `[]` when `entry.telling_group_id` is null/undefined. Keep a candidate only if
  `id !== entry.id`, `telling_group_id === entry.telling_group_id`, `status === 'published'`,
  `is_deleted === 0`, `is_conflict === 0`, and its `journal_id` is in `journals` (an unknown
  journal means no name to show — skip it rather than say "someone"). `journalerName` from the
  journal's `journaler_display_name`; `own` = journal's `journaler_person_id === personId`;
  `heading` from `lib/journaler/entryDisplay.ts::entryHeading(candidate)` (the ask page already
  imports it that way). Sort by `journalerName`, then `entryId`.
  ```ts
  export interface AskCandidate { journalId: string; name: string; }

  /** Other journals this person may also send a question to, from the Viewer's mirror. */
  export function alsoAskCandidates(
  	journals: readonly MirrorJournal[], selectedJournalId: string | null, personId: string
  ): AskCandidate[];
  ```
  Uses `readableJournals(journals, personId)`, drops `selectedJournalId`, maps to
  `{ journalId: id, name: journaler_display_name }`, sorted by name.
- `lib/admin/prompts.ts`: add
  `export function stewardAlsoAskCandidates(people: readonly AdminPerson[], currentJournalId: string): AskCandidate[]`
  — every `PersonJournal` with `relation === 'writes'`, `!retired`, `journal_id !== currentJournalId`,
  de-duplicated by `journal_id`, `{ journalId, name: journaler_display_name }`, sorted by name.
  Import `AskCandidate` from `#lib/tellings.ts`.
- `lib/journaler/promptDisplay.ts`: add
  `export function promptAlsoAskedNote(prompt: Prompt): string | null` →
  `null` when `also_asked_names` is null/undefined/empty, else
  `strings.tellings.alsoAsked(prompt.also_asked_names)`.

### Step 4 — Copy and the admin client
**Model:** sonnet — strings plus one request function.
- `lib/strings.ts`: add a top-level `tellings` group (place it after `prompts`):
  - `joinNames: (names: readonly string[]) => string` — "Grandpa", "Grandpa and Ruth",
    "Grandpa, Ruth and Sam" (no Oxford comma). Reuse a list-joining helper if `strings.ts`
    already has one, rather than adding a second. Phase 4 also passes its result as the
    `journalerName` of `AskVisibilityChoice` when a question goes to several people.
  - `alsoAsked: (names: readonly string[]) => string` — built on `joinNames`:
    "Grandpa was asked this too.", "Grandpa and Ruth were asked this too.",
    "Grandpa, Ruth and Sam were asked this too."
  - `alsoAskHeading: 'Ask anyone else too?'`
  - `alsoAskOption: (name: string) => \`Also ask ${name}\``
  - `alsoAskHint: 'Each person answers on their own. They will see who else was asked.'`
  - `alsoAskNotWithStory: 'A question about one story goes to the person who wrote it.'`
  - `otherTellingsHeading: 'Also told by'`
  - `otherTellingLink: (name: string) => \`${name}'s telling\``
  Keep wording plain and kind per `docs/UX-PRINCIPLES.md`; the hardcoded-strings test must stay green.
- `lib/api/adminPrompts.ts`: add
  ```ts
  export function composeSharedQuestion(journalIds: string[], text: string): Promise<{ prompts: Prompt[] }> {
  	return request<{ prompts: Prompt[] }>('/admin/shared-questions', {
  		method: 'POST',
  		body: { text, journal_ids: journalIds }
  	});
  }
  ```

### Step 5 — Vitest
**Model:** sonnet — cases from the table.
New `lib/tellings.test.ts`; extend `lib/sync/prompts.test.ts` (askQuestion payload),
`lib/admin/prompts.test.ts`, `lib/journaler/promptDisplay.test.ts`, and add one Dexie case to
`lib/sync/mirror/entries.test.ts` (or the nearest mirror entries test) using its existing helpers.

## Tests
| Test name | Setup | Expected |
|---|---|---|
| `otherTellings returns [] without a group` | entry with `telling_group_id` null | `[]` |
| `otherTellings filters drafts, trash, conflicts, self, unknown journals` | 6 candidates, one per rule + one valid | only the valid one |
| `otherTellings marks own and sorts by name` | candidates in reader's own journal and two others | `own: true` on the reader's; order by journalerName |
| `alsoAskCandidates drops own and selected journal` | 3 journals incl. reader's own; one selected | the one remaining |
| `stewardAlsoAskCandidates writes-only, not retired, not current, deduped` | people with reads/writes/retired/current/duplicate | one entry per eligible journal |
| `promptAlsoAskedNote` | `null`, `[]`, `['Grandpa']`, `['Grandpa','Ruth','Sam']` | `null`, `null`, singular, three-name list |
| `strings.tellings.joinNames` | 1, 2, 3 names | "A", "A and B", "A, B and C" |
| `askQuestion queues telling_group_id` | call with a group id | outbox payload and mirror row carry it; `also_asked_names` null |
| `askQuestion default has no group` | existing call shape | payload `telling_group_id: null` |
| `entriesInTellingGroup uses the index` | 3 mirrored entries, two in "g" | returns the two |

## Verification
- `just check-fast`
