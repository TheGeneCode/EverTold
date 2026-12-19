## Phase Context
Phase 2 of 2. Phase 1 made the backend return `audience_ids` / `person_ids` on `EntryOut` (lists for
the journal's writer, `null` for everyone else) on every entry route and on sync pull/push. It also
made `set_visibility` keep share rows that name a person whose grant was revoked. This phase carries
those lists in the offline mirror, backfills existing mirrors once, and makes the picker open
pre-ticked. It also removes the picker's one-off `initialSharePersonId` plumbing.
Strategy and decisions: `plans/entry-api-share-targets/strategy-entry-api-share-targets.md`.
Run after `entry-api-share-targets-phase-01.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>`. It resumes from
its checkpoint.

# Plan: Frontend — mirror share targets and pre-tick the picker

## Context
`frontend/src/lib/components/VisibilityOverride.svelte` reads the entry from the Dexie mirror and
opens its "Choose who can see this" checkboxes empty. `set_visibility` replaces the list wholesale,
so a writer adding one person silently drops everyone else. The server now sends the targets. The
client must store them, keep them current through optimistic writes, and seed the picker from them.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Wire `Entry` type | `frontend/src/lib/api/entries.ts` (`export interface Entry`) |
| Optimistic mirror writes | `frontend/src/lib/sync/entries.ts`: `createEntry` (line ~68), `setVisibility` (line ~184) |
| Dexie schema + upgrade precedent | `frontend/src/lib/sync/db.ts`: `version(5).stores({}).upgrade(...)` (line ~228), `CURSOR_KEY` (line ~138), last version is `version(10)` |
| Restart-from-0 safety | `frontend/src/lib/sync/mirror.ts::applyPull` parks rows with pending outbox ops in `deferredPulls`; `engine.ts::drainPull` resync path |
| Pure picker logic | `frontend/src/lib/journaler/visibilityChoice.ts` (`VisibilityTargets`, `decideVisibility`) + `visibilityChoice.test.ts` |
| Narrowed-answer prediction | `frontend/src/lib/journaler/answerAudience.ts` (`AnswerAudience.sharePersonId`) |
| Plumbing to remove | `SaveBar.svelte` prop `initialSharePersonId` (lines ~17, 27, 126); `EntryEditor.svelte:423` |
| Upgrade test harness | `frontend/src/lib/sync/db.test.ts` "EvertoldDb version(5) upgrade" |
| Mirror write tests | `frontend/src/lib/sync/entries.test.ts` |

## Approach
`Entry` gains optional `audience_ids` / `person_ids` (`string[] | null`). `null` means the server did
not disclose them (Viewer), and `undefined` means a mirror row from before this feature. Optimistic
writes keep the mirror in step: `setVisibility` writes the targets it queues, and `createEntry`
writes the targets the client already predicts for a narrowed private-question answer. That
prediction is what replaces the picker's `initialSharePersonId` prop and keeps offline pre-ticking
working before the first sync. A one-time Dexie `version(11)` upgrade resets the sync cursor to 0.
The next pull re-sends every row, so existing custom entries gain their lists. The picker seeds its
selection once per mount from a new pure `initialSelection(entry)`. Ids not in the readers list
(inert revoked people) stay selected and are re-sent; phase 1 lets the server keep them.

## Implementation Steps
**Model profile:** 0 opus · 5 sonnet · 0 haiku

### Step 1 — `Entry` type fields
**Model:** sonnet — type addition.

`frontend/src/lib/api/entries.ts`, inside `export interface Entry`, after `attachments`:
```ts
/**
 * Who a `custom` entry is shared with: audience ids and directly-shared person ids. Writer-only:
 * the server sends `null` to anyone who does not write this journal (`api/entry_out.py`).
 * Optional because mirror rows pulled before the field existed lack it. `sync/db.ts` version(11)
 * re-pulls them once.
 */
audience_ids?: string[] | null;
person_ids?: string[] | null;
```
No change to `setVisibility` (wire) or `EntryDraft`. The server derives narrowed targets itself;
never send these keys on create.

### Step 2 — Keep mirror targets in step on optimistic writes
**Model:** sonnet — two small edits with unit tests.

`frontend/src/lib/sync/entries.ts`:
- `setVisibility`: replace `const updated: Entry = { ...current, visibility };` with
  ```ts
  // Mirror the targets being queued, so the picker reopens on what the writer just chose
  // even offline. Non-custom visibility clears them, exactly as `set_visibility` deletes
  // the share rows.
  const isCustom = visibility === 'custom';
  const updated: Entry = {
  	...current,
  	visibility,
  	audience_ids: isCustom ? [...(targets.audience_ids ?? [])] : [],
  	person_ids: isCustom ? [...(targets.person_ids ?? [])] : []
  };
  ```
- `createEntry`: add a third parameter
  `predicted: { audience_ids?: string[]; person_ids?: string[] } = {}` with a JSDoc line: "Share
  targets the server will derive for this draft (a narrowed private-question answer, per
  `journaler/answerAudience.ts`). Mirror-only: never sent, because the server derives the real
  audience on create." In the `entry` literal, after `attachments: []`, add
  `audience_ids: [...(predicted.audience_ids ?? [])], person_ids: [...(predicted.person_ids ?? [])],`.
  The `enqueue` payload stays `{ journal_id: journalId, ...draft }`, unchanged.

### Step 3 — One-time mirror backfill (Dexie version 11)
**Model:** sonnet — follows the `version(5)` upgrade precedent exactly.

`frontend/src/lib/sync/db.ts`, after the `this.version(10).stores({...})` block:
```ts
// Upgrade only, no schema change. Entries gained writer-only `audience_ids`/`person_ids`
// (`api/entries.ts::Entry`), but rows already mirrored would only receive them when their
// `rev` next moves, and a `custom` entry left without them opens its picker unticked. Resetting
// the cursor makes the next pull restart from 0, the same path a server `resync` takes
// (`engine.ts::drainPull`). `applyPull` parks rows that have pending outbox ops in
// `deferredPulls`, so no unsynced draft is overwritten.
this.version(11)
	.stores({})
	.upgrade(async (tx) => {
		await tx.table('meta').put({ key: CURSOR_KEY, value: 0 });
	});
```
`CURSOR_KEY` is declared in this same file. Confirm it is declared before the class (it is at
line ~138), and check the `meta` row shape `{ key, value }` against `reach.ts::resetCursor`.

### Step 4 — Picker seeds from the entry; remove `initialSharePersonId`
**Model:** sonnet — small Svelte rewiring backed by a pure helper and its tests.

1. `frontend/src/lib/journaler/visibilityChoice.ts`: add `import type { Entry } from
   '#lib/api/entries.ts';` (merge with the existing `Visibility` import) and export:
   ```ts
   /**
    * The selection the picker opens with: the entry's current share targets when it is `custom`
    * and the server disclosed them, otherwise nothing. Ids the readers list cannot show (a person
    * whose grant was revoked) are kept on purpose. Re-sending them preserves the writer's earlier
    * choice (`journals/service.py::set_visibility`). Returns fresh arrays, so mutating the
    * selection never mutates the mirrored entry.
    */
   export function initialSelection(
   	entry: Pick<Entry, 'visibility' | 'audience_ids' | 'person_ids'>
   ): VisibilityTargets {
   	if (entry.visibility !== 'custom') return { audience_ids: [], person_ids: [] };
   	return {
   		audience_ids: [...(entry.audience_ids ?? [])],
   		person_ids: [...(entry.person_ids ?? [])]
   	};
   }
   ```
2. `frontend/src/lib/components/VisibilityOverride.svelte`:
   - Import `initialSelection` alongside `decideVisibility`.
   - Remove the `initialSharePersonId` prop (destructure default, type member, and its JSDoc).
   - Rename `seededInitialShare` to `seeded`, and rewrite its comment: "Seeded from the entry's
     share list at most once per mount. After that, the local sets are what the writer last saved,
     and reseeding from a not-yet-updated `entry` prop could drop a toggle still in flight."
   - Replace the comment above `pickedAudiences` (the one starting "The entry API returns no share
     list…") with: "Pre-ticked from the entry's current share list (`initialSelection`).
     `set_visibility` replaces the list wholesale, so an unticked existing target would silently lose
     access. SvelteSet rather than Set: a plain Set mutated in place is not a new value, so the
     checkboxes would not re-render."
   - In `openPicker`, replace the `initialSharePersonId` block and its comment with:
     ```ts
     if (!seeded) {
     	seeded = true;
     	const start = initialSelection(entry);
     	start.audience_ids.forEach((id) => pickedAudiences.add(id));
     	start.person_ids.forEach((id) => pickedPeople.add(id));
     }
     ```
     (`initialSelection` returns empty for non-custom entries, so there is no `customMode` guard.)
3. `frontend/src/lib/components/SaveBar.svelte`: remove the `initialSharePersonId` prop (default,
   type member + JSDoc) and the `{initialSharePersonId}` attribute on `<VisibilityOverride>`.
4. `frontend/src/lib/components/EntryEditor.svelte`:
   - Delete `initialSharePersonId={audience.sharePersonId}` from `<SaveBar>` (line ~423).
   - In `ensureEntryId`, pass the prediction as `createEntry`'s third argument:
     `audience.sharePersonId !== null ? { person_ids: [audience.sharePersonId] } : {}`.
5. `frontend/src/lib/journaler/answerAudience.ts`: rewrite the `sharePersonId` JSDoc to say:
   "Who a `custom` narrowing shares with, or null. `EntryEditor` hands it to `createEntry`, which
   writes it onto the optimistic mirror row's `person_ids`. That way the picker pre-ticks the asker
   even before the first sync returns the server's own share list." No logic change.

Done check: `grep -rn "initialSharePersonId" frontend/src` returns nothing.

### Step 5 — Tests
**Model:** sonnet — extends existing test files per the Tests table.

Add the cases below to the named existing files, following each file's current setup
(`entries.test.ts` uses a fake-indexeddb `EvertoldDb`; `db.test.ts` copies the version(5) upgrade
harness, opening a raw `Dexie` at `version(10)` with a `meta: 'key'` store holding
`{ key: 'cursor', value: 42 }`, then reopening as `EvertoldDb`).

## Tests
| Test name | Setup | Expected |
|---|---|---|
| `visibilityChoice.test.ts` › `initialSelection returns the custom entry's targets` | `{visibility:'custom', audience_ids:['a1'], person_ids:['p1']}` | `{audience_ids:['a1'], person_ids:['p1']}` |
| › `initialSelection is empty for a non-custom entry even with lists` | `{visibility:'standing', audience_ids:['a1'], person_ids:['p1']}` | both empty |
| › `initialSelection treats undefined (old mirror row) and null (undisclosed) as empty` | custom with fields absent; custom with both `null` | both empty, no throw |
| › `initialSelection returns copies` | push onto result's `person_ids` | the input entry's array is unchanged |
| `entries.test.ts` › `setVisibility custom writes targets to the mirror` | mirror entry; `setVisibility(id,'custom',{audience_ids:['a1'],person_ids:['p1']})` | mirror row lists match; outbox payload unchanged in shape |
| › `setVisibility to private clears mirrored targets` | entry with lists; `setVisibility(id,'private')` | mirror row `audience_ids`/`person_ids` are `[]` |
| › `createEntry writes predicted targets to the mirror but not the outbox` | `createEntry(j,{visibility:'custom'},{person_ids:['asker']})` | mirror row `person_ids == ['asker']`; queued `create` payload has no `person_ids`/`audience_ids` keys |
| › `createEntry without a prediction mirrors empty lists` | `createEntry(j,{})` | `audience_ids == []`, `person_ids == []` |
| `db.test.ts` › `version(11) upgrade resets the sync cursor to 0` | raw Dexie v10 with cursor 42 → reopen as `EvertoldDb` | `meta.get('cursor').value === 0` |

## Verification
- `just check-fast` (lint at 0 warnings + unit tests, both stacks).
- `just check-e2e-smoke e2e/journaler-publish.spec.ts` (the picker's custom path:
  `visibility-choose`, `visibility-option-custom`).
- Smoke (intent, human): as a Journaler in the dev app, share a published entry with one group and
  one person. Close the dialog, reopen "Choose who can see this": both are ticked. Go offline (devtools),
  tick another person, reopen: all three ticked. Answer a private question from a family member
  offline and open the picker: the asker is pre-ticked.
