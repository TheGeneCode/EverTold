# Plan: Search — Phase 3: Frontend search library

## Notes for future plans (from phase 2 as built)

- **The wire shape is now fixed and pinned by a test.** `test_search_api.py::HIT_KEYS`
  asserts the exact key set of a hit. Adding a field to `SearchHitOut` fails that test until
  it is edited too — deliberate, so nothing reaches the wire by accident. A hit carries
  `entry_id`, `journal_id`, `title`, `title_marks`, `snippet`, `matched_names`, `status`, the
  four `occurred_*` fields, and `created_at`. **No `body`** — a result list is not a reading
  view, so a card that wants full text must fetch the entry.
- **`marks` arrive as JSON arrays of two ints (`[[0, 4]]`), not objects.** Half-open
  `[start, end)` code-point offsets. The TS port must round-trip these exactly and slice with
  them directly; never build HTML server-side or client-side from them except as `<mark>`
  around a plain-text slice.
- **`source` is `"server"` here; the device path must emit the identical shape with
  `"device"`** — same type, same key set, `truncated` included. One component renders both.
- **`MAX_QUERY_LEN = 200` lives in `evertold/api/search.py` and 201 chars is a 422.** The
  client must clamp its input to 200 rather than let a paste become a failed request; there
  is no friendlier server-side behaviour to lean on.
- **Empty / whitespace / punctuation-only `q` is 200 with `groups: []`**, and missing `q` is
  too. The client should not special-case those into "don't call" for correctness reasons —
  only to save a request.
- **`truncated`, not pagination.** There is no offset parameter and adding one needs
  `MAX_CANDIDATES` rethought first. The UI says "showing the first 50".
- **Trash is invisible to everybody including the Journaler; drafts are visible to their
  writer only.** The device-side Dexie scan must reproduce both rules, because a Journaler's
  mirror *does* hold their trashed entries (that is what the 30-day trash screen lists).
- **The permission proof lives at `tests/test_search_visibility.py`** and runs the phase-2
  oracle against the endpoint over 15 random worlds. Any change to what search returns has to
  keep `returned ⊆ oracle_visible` true; if a future phase adds a filter or a second route,
  extend that file rather than starting a fresh matrix from the same code.
- **Four files were already unformatted on `main` before phase 2** and were left alone:
  `api/viewer.py`, `prompts/service.py`, `tests/test_notifications.py`,
  `tests/test_viewer_asks.py`. `just lint-api` fails on those for reasons unrelated to search.

## Phase Context

Phase 3 of 4. Phase 1 built the backend search core; phase 2 exposed it as
`GET /api/search?q=` returning `SearchOut` — `{ query, source, groups[], truncated }` where
each group carries `journal_id` / `journal_title` / `journaler_display_name` and hits carry
`entry_id`, `title`, `title_marks`, `snippet: { text, marks }`, `matched_names`, `status`, the
four `occurred_*` fields, and `created_at`.

This phase builds `$lib/search/`: the TypeScript ports of the highlighter and ranker (same
test tables as their Python originals), a Dexie-mirror scan that produces the identical shape
with `source: 'device'`, per-device recent searches, and the online-first orchestration both
shells will call. Vitest only — no components, no routes. Strategy index:
`plans/search/strategy-search.md`.

Run this after `search-phase-02.md` is complete and all its tests pass. Sized for one
`/implement-plan` session; if a limit interrupts the run, just re-run `/implement-plan` — it
resumes from its checkpoint file.

## Context

The Journaler's device must find a memory with no network — that is the whole point of the
mirror — and a Viewer's cached entries should be searchable too. Building that as a *second*
kind of search would give the family two behaviours that disagree about what "matches" means.
Instead, one result shape, one highlighter, one ranker, and the only difference is a `source`
field that the status chip reads.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The originals to port | `backend/src/evertold/search/highlight.py`, `backend/src/evertold/search/ranking.py`, `backend/src/evertold/search/query.py` |
| HTTP client (`ApiError`, `/api` prefix, cookies) | `import { request, ApiError } from '$lib/api/client'` |
| Mirror-only reads — the rule offline search must follow | `import { listAllEntries } from '$lib/sync/entries'` |
| Cached journal names for device results | `import { cachedJournals } from '$lib/sync/journals'` |
| Who is signed in (for "exclude my own journal"? — see Approach) | `import { readAuth } from '$lib/sync/session'`, `db` from `'$lib/sync/db'` |
| Mirror row shape | `import type { MirrorEntry, MirrorJournal } from '$lib/sync/db'` |
| localStorage module to model `recent.ts` on | `frontend/src/lib/journaler/prefs.ts`, `frontend/src/lib/journaler/storage.ts` |
| Composition-from-the-mirror precedent | `frontend/src/lib/viewer/feed.ts` (`feedItems`) and its test |
| Dexie test harness | `frontend/src/lib/sync/test-helpers.ts`, `frontend/src/lib/sync/test-setup.ts` |
| Copy | `frontend/src/lib/strings.ts` |

## Approach

`types.ts` declares the one result shape, written to match `SearchOut` field-for-field so the
API module needs no mapping layer — the server response *is* a `SearchResult`. The offline
path builds the same object by hand.

`highlight.ts` and `ranking.ts` are line-for-line ports of the Python. That duplication is
deliberate and is the one exception to the zero-duplication rule worth naming in the code: the
alternative is the server and the device disagreeing about where a match starts, which shows
up as a snippet that highlights the wrong word after a reconnect. The test tables are copied
across too, so the two implementations are pinned to the same cases.

`local.ts` scans `listAllEntries()`. It makes **no visibility decision** — the mirror only ever
holds what `visible_entry_filter` let through on the last pull, and re-deriving the predicate
on the client is exactly the second read path `plans/mvp/phase-09-search.md` warns against. It
does apply the same two product rules the server does: trash out, drafts in.

`run.ts` tries the server, and on any `ApiError` (including the offline one the client throws
with status `0`) falls back to the mirror. Server-first, not mirror-first: revoking a grant
changes no entry's `rev`, so an incremental pull revisits nothing and a device keeps stale
rows until the next cursor-0 re-mirror. Fresh results when they are available, stale ones only
when nothing better exists, and `source` always says which.

Rejected: a debounced live-search store. It would re-run on every keystroke, and on an elder's
device that is a screen that changes while they are still reading it (UX-PRINCIPLES §10). The
UI in phase 4 searches on submit.

## Implementation Steps

### Step 1 — `frontend/src/lib/search/types.ts`
**Model:** sonnet — a fully-specified interface file, checked by `svelte-check` and every downstream import.

```typescript
/**
 * One result shape for both sources.
 *
 * The field names match `SearchOut` in `backend/src/evertold/api/schemas.py` exactly, so
 * `$lib/api/search.ts` returns the parsed body unmapped. The offline path in `local.ts`
 * constructs the same object, which is what lets one component render either.
 */

/** Half-open `[start, end)` character offsets. Sorted, non-overlapping. */
export type Mark = readonly [number, number];

export interface Snippet {
	readonly text: string;
	readonly marks: readonly Mark[];
}

export interface SearchHit {
	readonly entry_id: string;
	readonly journal_id: string;
	readonly title: string | null;
	readonly title_marks: readonly Mark[];
	readonly snippet: Snippet;
	/** Life-fact names that put this entry here. Empty for an ordinary text match. */
	readonly matched_names: readonly string[];
	readonly status: 'draft' | 'published';
	readonly occurred_precision: OccurredPrecision;
	readonly occurred_start: string | null;
	readonly occurred_end: string | null;
	readonly era_label: string | null;
	readonly created_at: string;
}

export interface SearchGroup {
	readonly journal_id: string;
	readonly journal_title: string;
	readonly journaler_display_name: string;
	readonly hits: readonly SearchHit[];
}

/**
 * `source` is not decoration. Server results are current; device results come from a mirror
 * that a revoked grant does not tombstone — no entry's `rev` changes, so an incremental pull
 * revisits nothing and stale rows survive until the next cursor-0 re-mirror. The chip that
 * reads this field is how the app stays honest about which one the reader is looking at.
 */
export interface SearchResult {
	readonly query: string;
	readonly source: 'server' | 'device';
	readonly groups: readonly SearchGroup[];
	readonly truncated: boolean;
}

export const EMPTY_RESULT: SearchResult = { … };
```

Import `OccurredPrecision` from `$lib/api/entries` if it is exported there; otherwise declare
the union inline to match the `Entry` type in that file.

### Step 2 — `frontend/src/lib/search/highlight.ts`
**Model:** opus — a port whose off-by-one would be invisible until a snippet highlights the wrong word.

Port `backend/src/evertold/search/highlight.py`: `terms(query)` (the `query.py` tokeniser —
`/[^\W_]+/gu`, lowercased, capped at 12), `markAll(text, terms)`, `makeSnippet(text, terms,
radius = 90)`. Same constants (`SNIPPET_RADIUS = 90`, `ELLIPSIS = '…'`), same merge-overlaps
behaviour, same word-boundary widening, same "no match returns the opening unmarked".

Open the file with the note that earns the duplication:

```typescript
/**
 * The highlighter, ported from `backend/src/evertold/search/highlight.py`.
 *
 * Two implementations of one algorithm is a cost paid on purpose. The alternative is the
 * server and the device disagreeing about where a match begins — which surfaces as a snippet
 * that emphasises the wrong word the moment a reader comes back online, on the same screen,
 * for the same query. The Python test table is copied into `highlight.test.ts` so both are
 * pinned to the same cases; change one, change both.
 */
```

Note for the port: JavaScript string indices are UTF-16 code units and Python's are code
points, so an emoji in a body offsets the two. Add a test for it (Tests table) and, if they
diverge, prefer the JS behaviour and document it — the marks are consumed by JS `slice`, so
UTF-16 offsets are what the renderer needs. The server must then produce UTF-16-compatible
offsets: keep bodies with astral characters in the test corpus so the divergence cannot go
unnoticed.

### Step 3 — `frontend/src/lib/search/ranking.ts`
**Model:** sonnet — a mechanical port with a table-driven test file as the backstop.

Port `backend/src/evertold/search/ranking.py`: the `Candidate` interface, `merge(...passes)`,
`tier(candidate)`, `rank(candidates)`. Same tiering (title or name hit → 0, body → 1), same
comparator order (tier, scored-before-unscored, bm25 ascending, `created_at` descending,
`entry_id` descending). `fts_score` is always `null` on this side — the mirror has no bm25 —
which the docstring should say, so a reader does not hunt for where it gets set.

### Step 4 — `frontend/src/lib/search/local.ts`
**Model:** opus — the mirror-only rule and the drafts/trash rule both live here, and both are quiet failures if wrong.

```typescript
/**
 * Searching this device's mirror.
 *
 * Makes **no visibility decision.** The mirror holds exactly what `visible_entry_filter` let
 * through on the last pull, so a client-side permission check would be a second copy of a
 * predicate that deliberately exists in one place on the server — the same reason there is no
 * `/feed` endpoint. What this does apply are the two product rules the server applies for the
 * same reasons: trash out (a memory you put away is not offered back), drafts in (an
 * unfinished story is exactly what its writer is hunting for).
 */
export function searchMirror(
	entries: readonly MirrorEntry[],
	journals: readonly MirrorJournal[],
	query: string
): SearchResult;
```

Implementation: `terms(query)` from `highlight.ts`; return `EMPTY_RESULT` when empty. Filter
`entry.is_deleted === 0`. A candidate matches when the raw trimmed query, or every term,
appears in `\`${entry.title ?? ''} ${entry.body}\`.toLowerCase()`. Build `Candidate`s with
`title_hit` from the title text, `body_hit` from the body, `name_hit: false` (the device has
no life-fact seeding — say so in a comment; facts *are* mirrored, but a device-side name pass
is scope this phase does not need and phase 4's chip already flags device results as lesser).
`rank()` them, cap at 50 with `truncated`, build hits with `markAll`/`makeSnippet`, group by
journal using the `journals` list, and drop any entry whose journal is not cached — the same
call `feedItems` makes, and for the same reason: a nameless group tells a reader nothing.

Then the wrapper both shells call:

```typescript
/** Read the mirror and search it. The device-side half of `runSearch`. */
export async function searchThisDevice(query: string): Promise<SearchResult> {
	const [entries, journals] = await Promise.all([listAllEntries(), cachedJournals()]);
	return searchMirror(entries, journals, query);
}
```

### Step 5 — `frontend/src/lib/api/search.ts` and `frontend/src/lib/search/run.ts`
**Model:** opus — the fallback rule decides what a reader is shown when the network is unreliable rather than absent.

`$lib/api/search.ts`:

```typescript
import { request } from '$lib/api/client';
import type { SearchResult } from '$lib/search/types';

/** Everything the caller may read that matches `query`, from the server. */
export function searchEntries(query: string, fetchFn?: typeof fetch): Promise<SearchResult> {
	return request<SearchResult>(`/search?q=${encodeURIComponent(query)}`, { fetchFn });
}
```

`$lib/search/run.ts`:

```typescript
/**
 * Search the server, and fall back to this device when it cannot be reached.
 *
 * Server first, not mirror first. Revocation does not tombstone — removing somebody from an
 * audience changes no entry's `rev`, so an incremental pull revisits nothing and an
 * already-open device keeps stale mirror rows until the next cursor-0 re-mirror. Device
 * results can therefore include a memory that is no longer shared with this reader. Fresh
 * results whenever they exist; stale ones only when there is nothing better; and `source`
 * always says which, so the chip can too.
 *
 * Every failure is a fallback, not an error — `ApiError` covers offline (status 0) and 5xx
 * alike, and both mean the same thing to somebody looking for a memory. A 401 is the one
 * exception: it is re-thrown, because a signed-out person searching their mirror would be
 * shown results the app can no longer vouch for.
 */
export async function runSearch(query: string): Promise<SearchResult> {
	if (terms(query).length === 0) return EMPTY_RESULT;
	try {
		return await searchEntries(query);
	} catch (error) {
		if (error instanceof ApiError && error.status === 401) throw error;
		return searchThisDevice(query);
	}
}
```

### Step 6 — `frontend/src/lib/search/recent.ts`
**Model:** sonnet — small and fully specified, with a test file covering the cap and the dedupe.

Model on `frontend/src/lib/journaler/prefs.ts` (same `localStorage` access pattern, same
SSR-safe guard):

```typescript
const KEY = 'evertold:recent-searches';
/** Five is what fits on screen above the fold without pushing the input up. */
const MAX_RECENT = 5;

/** Most recent first. Returns [] on a device that has never searched, or in SSR. */
export function readRecent(): string[];

/**
 * Remember a search. Case-insensitively de-duplicated and moved to the front, so searching
 * "Ruth" twice leaves one entry rather than two, and the list stays a shortcut rather than a
 * log. Blank queries are not remembered.
 *
 * Never synced. A search history is not a memory, and it is the one thing in this app that
 * is genuinely per-device.
 */
export function rememberSearch(query: string): void;

/** Forget everything. Wired to a "Clear" control on the search screen in phase 4. */
export function clearRecent(): void;
```

### Step 7 — Vitest suites
**Model:** haiku — five test files transcribed from the Tests table; every case fails loudly if the port drifted.

Create `highlight.test.ts`, `ranking.test.ts`, `local.test.ts`, `run.test.ts`,
`recent.test.ts` under `frontend/src/lib/search/`. `local.test.ts` builds `MirrorEntry` rows
directly (see `frontend/src/lib/viewer/feed.test.ts` for the fixture style); `run.test.ts`
stubs `$lib/api/search` and `$lib/search/local` with `vi.mock`.

## Tests

Setup: `frontend/vitest.config.ts` already picks up `src/lib/**/*.test.ts`. Dexie-touching
suites use `frontend/src/lib/sync/test-setup.ts`; the pure suites need no setup.

| Test name | Setup | Expected result |
|---|---|---|
| `markAll finds every occurrence` | `markAll('Ruth and Ruth', ['ruth'])` | `[[0,4],[9,13]]` — identical to `test_mark_all_finds_every_occurrence` |
| `markAll merges overlapping spans` | `markAll('Ruthie', ['ruth','ruthie'])` | `[[0,6]]` |
| `markAll is case-insensitive` | `markAll('RUTH', ['ruth'])` | `[[0,4]]` |
| `makeSnippet windows around the first match` | 600-char body, match at 400 | contains the match, `…` both ends, marks re-based |
| `makeSnippet returns the opening when nothing matched` | body with no term | opening text, `marks == []`, no leading `…` |
| `makeSnippet collapses whitespace` | body with newlines and double spaces | single-spaced output |
| `makeSnippet marks slice back to the term` | property-ish loop over 20 body/term pairs | `text.slice(s,e).toLowerCase() === term` every time |
| `makeSnippet handles astral characters` | body containing an emoji before the match | marks slice to the term (pins the UTF-16 vs code-point divergence) |
| `terms matches the Python tokeniser` | the exact inputs from `test_tokens_splits_on_punctuation` and `test_tokens_caps_at_max` | identical output |
| `rank puts a title hit above a better-scoring body hit` | mirrors `test_rank_title_hit_beats_better_scoring_body_hit` | title hit first |
| `rank breaks score ties by recency` | mirrors `test_rank_recency_breaks_score_tie` | newer first |
| `rank is stable across shuffles` | 10 shuffles of identical-but-for-id candidates | same order every time |
| `merge ORs hit flags` | mirrors `test_merge_ors_hit_flags` | one candidate, both flags |
| `searchMirror excludes trashed entries` | mirror with `is_deleted: 1` matching entry | not in results |
| `searchMirror includes drafts` | mirror with `status: 'draft'` matching entry | in results |
| `searchMirror drops entries whose journal is not cached` | matching entry, empty `journals` array | `groups == []` |
| `searchMirror groups by journal` | two journals, one matching entry each | two groups, names from `journals` |
| `searchMirror reports source device` | any match | `source === 'device'` |
| `searchMirror caps at 50 with truncated` | 60 matching entries | 50 hits total, `truncated === true` |
| `searchMirror returns empty for a blank query` | `'   '` | `EMPTY_RESULT` |
| `runSearch returns server results when online` | `searchEntries` resolves | that result, untouched, `source === 'server'` |
| `runSearch falls back to the device when offline` | `searchEntries` rejects `new ApiError(0, '…')` | device result, `searchThisDevice` called once |
| `runSearch falls back on a 500` | `searchEntries` rejects `new ApiError(500, '…')` | device result |
| `runSearch rethrows a 401` | `searchEntries` rejects `new ApiError(401, '…')` | rejects; `searchThisDevice` **not** called |
| `runSearch short-circuits a blank query` | `runSearch('  ')` | `EMPTY_RESULT`; neither path called |
| `rememberSearch de-duplicates case-insensitively` | remember `Ruth`, then `ruth` | one entry, `'ruth'` first |
| `rememberSearch caps at five` | remember six distinct queries | five, newest first, oldest dropped |
| `rememberSearch ignores blanks` | `rememberSearch('   ')` | list unchanged |
| `readRecent survives a corrupt value` | `localStorage` holds `'not json'` | `[]`, no throw |

## Verification

```
cd frontend && npm run test:unit -- --run src/lib/search
cd frontend && npm run lint && npm run check
just test-web
```

`npm run check` (svelte-check) must report 0 errors and 0 warnings — `types.ts` is the
contract phase 4's components are typed against, and a loose `any` here becomes an unchecked
render there.

Cross-check the two ports against each other before finishing:

```
cd backend && uv run pytest tests/test_search_highlight.py tests/test_search_ranking.py -q
cd frontend && npm run test:unit -- --run src/lib/search/highlight.test.ts src/lib/search/ranking.test.ts
```

Both suites cover the same table; if one passes and the other does not, the port drifted.
