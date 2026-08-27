# Plan: Large-journal scaling — Phase 3: Clients and docs

## Phase Context

Phase 3 of 4. Phases 1 and 2 made four REST lists return `{items, has_more, next_offset}`
instead of a bare JSON array. This phase catches the SPA up: the API clients speak the envelope,
the one online screen that reads a genuinely growing list (the Steward's prompt panel) says so
honestly when it is showing a page, and `docs/ARCHITECTURE.md` records the contract so the next
list somebody adds is bounded from the start.

**No paging UI, and no elder-facing change.** The Journaler's `/journal` and the Viewer's
`/journals/[id]` read the Dexie mirror (`frontend/src/lib/sync/entries.ts`), not these endpoints
— their scaling story is `ENGINEERING-IMPROVEMENTS.md` item 10 and is deliberately out of scope.

Run this after `large-journal-scaling-phase-02.md` is complete and all its tests pass.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

Strategy index: `plans/large-journal-scaling/strategy-large-journal-scaling.md`.

## Context

Four clients currently type these endpoints as arrays and would silently receive an object:
`listEntries` (no production caller — both journal screens are mirror-backed — but its types are
what a future caller would trust), `listJournalPrompts`, `listAsks` and `listNotifications`. The
last three *do* have production callers, and TypeScript strict mode will not catch the mismatch
on its own because `request<T>` casts whatever JSON arrives.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The fetch wrapper every client uses | `frontend/src/lib/api/client.ts::request` |
| Clients to change | `frontend/src/lib/api/entries.ts` (line 59), `adminPrompts.ts` (line 35), `asks.ts` (`listAsks`), `notifications.ts` (`listNotifications`) |
| Screens that consume them | `frontend/src/routes/admin/journals/[id]/prompts/+page.svelte` (line ~71), `frontend/src/routes/(viewer)/ask/+page.svelte` (line ~113), `frontend/src/lib/components/NotificationBell.svelte` (line ~32) |
| All user-facing copy | `frontend/src/lib/strings.ts` (`admin:` block, line 74) |
| Vitest suites that will need updating | `lib/api/entries.test.ts`, `lib/api/adminPrompts.test.ts`, `lib/components/NotificationBell.svelte.test.ts`, `lib/viewer/askPage.svelte.test.ts`, `lib/viewer/viewerShell.svelte.test.ts` |
| Server-side contract this mirrors | `backend/src/evertold/api/schemas/entries.py::EntryPageOut` and its phase-2 siblings |
| Doc to update | `docs/ARCHITECTURE.md` (the search section around line 385 documents the `MAX_HITS`/`truncated` contract — put the list-pagination subsection near it) |

## Approach

One shared `Page<T>` interface in a new `frontend/src/lib/api/page.ts`, mirroring the server's
`evertold/paging.py::Page`, so the four clients declare the envelope once. Callers that only
want the rows read `.items` at the call site rather than the client unwrapping for them —
unwrapping would throw away `has_more`, which is precisely the fact the admin screen now needs
to tell the truth. The admin prompt panel gains one line of copy when `has_more` is true; nothing
else changes visually anywhere.

## Implementation Steps

**Model profile:** 0 opus · 4 sonnet · 1 haiku — assumes `/implement-plan` runs on Sonnet.
No escalation needed: every change is type-level or a single call-site edit, and `svelte-check`
plus the vitest suites catch each one.

### Step 1 — `frontend/src/lib/api/page.ts`

**Model:** sonnet — small new module, but it is the type contract every later step reads.

Create `frontend/src/lib/api/page.ts`:

```ts
/**
 * One page of a bounded REST list.
 *
 * Mirrors `Page` in `backend/src/evertold/paging.py`. `has_more` is a fact the server states
 * rather than something a caller infers from a full page: a list that happens to hold exactly
 * one page and a list holding forty are indistinguishable under that inference, and a screen
 * guessing wrong stops at an arbitrary row without saying so.
 */
export interface Page<T> {
	items: T[];
	has_more: boolean;
	/** The `offset` that fetches the next page; null when this page is the last one. */
	next_offset: number | null;
}
```

### Step 2 — Teach the four clients the envelope

**Model:** sonnet — four small, exactly-specified signature changes.

`frontend/src/lib/api/entries.ts` — replace `listEntries` (line 59):

```ts
export function listEntries(
	journalId: string,
	options: {
		status?: 'draft' | 'published' | 'trashed';
		order?: ListOrder;
		limit?: number;
		offset?: number;
	} = {}
): Promise<Page<Entry>> {
	const params = new URLSearchParams();
	if (options.status) params.set('status', options.status);
	if (options.order) params.set('order', options.order);
	if (options.limit !== undefined) params.set('limit', String(options.limit));
	if (options.offset !== undefined) params.set('offset', String(options.offset));
	const query = params.toString();
	return request<Page<Entry>>(`/journals/${journalId}/entries${query ? `?${query}` : ''}`);
}
```

Add `import type { Page } from '$lib/api/page';` to the file. Add a short comment above the
function noting it has no production caller today — the Journaler and Viewer journal screens
read the mirror (`$lib/sync/entries.ts`) — and that it is kept honest for a future one.

`frontend/src/lib/api/adminPrompts.ts` — `listJournalPrompts` gains `limit`/`offset` options and
returns `Promise<Page<Prompt>>`, built the same way.

`frontend/src/lib/api/asks.ts` — `listAsks(fetchFn?)` returns `Promise<Page<Ask>>`; keep the
docstring and add a sentence saying the caller reads `.items`.

`frontend/src/lib/api/notifications.ts` — `listNotifications(fetchFn?)` returns
`Promise<Page<Notification>>`; keep the "online-only by design" docstring verbatim.

Leave `markNotificationRead`, `markAllNotificationsRead`, `askQuestion`, `composeJournalPrompt`
and every other non-list function untouched.

### Step 3 — Update the three consuming screens

**Model:** sonnet — three call sites, each with a failure mode a type error will not catch (an
empty list rendering as "nothing here" rather than as an error).

`frontend/src/lib/components/NotificationBell.svelte` (`load`, ~line 32):

```ts
			notifications = (await listNotifications()).items;
```

The surrounding `try`/`catch` and its "nothing said, nothing cleared" comment stay exactly as
they are.

`frontend/src/routes/(viewer)/ask/+page.svelte` (`refreshAsked`, ~line 113) — the current call is
`listAsks().catch(() => [])`. Replace with:

```ts
			listAsks()
				.then((page) => page.items)
				.catch(() => []),
```

The `.catch(() => [])` is load-bearing (the module comment above it explains that a failing
`listAsks` is the ordinary offline case, not an error worth reporting) — keep the fallback and
keep the comment.

`frontend/src/routes/admin/journals/[id]/prompts/+page.svelte` (`refresh`, ~line 71):

- Add `let promptsTruncated = $state(false);` beside the existing `let prompts = $state<Prompt[]>([]);`
- In `refresh`, after `const [loadedJournal, people, loadedPrompts, facts] = await Promise.all([...])`:

```ts
			prompts = loadedPrompts.items;
			promptsTruncated = loadedPrompts.has_more;
```

- In the template, directly above the pile section, render the truncation line:

```svelte
	{#if promptsTruncated}
		<p class="text-base opacity-80">{strings.admin.promptsTruncated(prompts.length)}</p>
	{/if}
```

Match the surrounding markup's Tailwind classes rather than copying the above verbatim if the
file's existing note/hint paragraphs use a different pair.

### Step 4 — Copy string

**Model:** haiku — a single fully-specified entry in the central strings module, caught by
`svelte-check` if the shape is wrong. Batches with step 5.

`frontend/src/lib/strings.ts`, in the `admin:` block (starts line 74), add beside the other
prompt-panel copy:

```ts
		promptsTruncated: (shown: number) =>
			`Showing the first ${shown} questions. Older ones are further down the list.`,
```

Plain language, no jargon, no counts the screen cannot honour (`docs/UX-PRINCIPLES.md`). All
user-facing copy lives here — do not inline the sentence in the component.

### Step 5 — `docs/ARCHITECTURE.md`: record the contract

**Model:** haiku — prose in a named location summarizing decisions already made. Batches with
step 4.

Add a "REST list pagination" subsection near the existing search section (around line 385, which
documents `MAX_HITS = 50` + `truncated`), covering:

- Every REST list that grows over the life of a journal is bounded: entries, a journal's
  prompts, a person's asks, a person's notifications. Default page 100, hard cap 500, rejected
  with a 422 above the cap.
- The envelope is `{items, has_more, next_offset}`; `has_more` comes from a `limit + 1` fetch,
  never from page fullness.
- Pagination is applied **after** `visible_entry_filter`, never instead of it — no `limit`/
  `offset` combination can surface a row the predicate excludes.
- The lists deliberately left unbounded and their bounds: admin people (family size), reactions
  (per entry), a journal's audiences and life facts (hand-created by a Steward).
- `offset`, not a keyset cursor, and why (the `order="occurred"` sort leads with a `CASE`
  expression). Note that `sync/pull` remains cursor-based on `rev` and is unaffected.
- A pointer to `backend/tests/test_large_journal_perf.py` (phase 4) as the guard on the claim.

Cross-reference the composite index `ix_entry_journal_created` (migration `a4f21c7b9e03`) where
the doc discusses entry storage.

## Tests

Vitest. Run with `cd frontend && npm run test:unit -- --run` (or `just test-web`).

| Test name | Setup | Expected result |
|---|---|---|
| `listEntries sends limit and offset when given` (in `lib/api/entries.test.ts`) | `listEntries('j1', { limit: 25, offset: 50 })` with the existing `requestMock` | `requestMock` called with `/journals/j1/entries?limit=25&offset=50` |
| `listEntries omits paging params when not given` (same file) | `listEntries('j1')` | `requestMock` called with `/journals/j1/entries` — unchanged from today, so an existing caller's URL does not move |
| `listJournalPrompts sends paging params` (in `lib/api/adminPrompts.test.ts`) | `listJournalPrompts('j1', { limit: 10 })` | URL carries `?limit=10` |
| `the bell renders the page's items` (in `lib/components/NotificationBell.svelte.test.ts`) | Mock `listNotifications` resolving `{ items: [two rows], has_more: false, next_offset: null }` | Both rows render; unread count is 2 |
| `the bell stays quiet when the page call fails` (same file) | Mock rejects | No error UI, no crash — pins the existing "quiet failure" behavior through the shape change |
| `the ask list renders the page's items` (in `lib/viewer/askPage.svelte.test.ts`) | Mock `listAsks` resolving an envelope | Asks render as before |
| `the ask list still renders from the mirror when listAsks fails` (same file) | Mock `listAsks` rejects; mirror has rows | Mirror rows render, no error surfaced — the offline case the module comment describes |
| `the prompt panel names a truncated pile` (new or existing admin prompts component test) | Mock `listJournalPrompts` resolving `{ items: [100 prompts], has_more: true, next_offset: 100 }` | `strings.admin.promptsTruncated(100)` text is present |
| `the prompt panel says nothing when the pile fits` (same) | `has_more: false` | That text is absent |

Update every existing mock in the five suites named in the reference table to return an envelope
instead of a bare array; a suite still returning an array should fail, which is the point.

## Verification

```
cd frontend && npm run test:unit -- --run
just lint-web
cd frontend && npx svelte-check --tsconfig ./tsconfig.json
cd backend && uv run pytest -x -q -n auto
```

`svelte-check` with zero errors is the real gate here — it is what proves no consumer is still
treating an envelope as an array.

Optional manual smoke: `just dev-api` + `just dev-web`, sign in as the Steward, open
`/admin/journals/{id}/prompts` on a journal seeded past 100 prompts, and confirm the truncation
line reads correctly at 18px and at the XL type toggle.

These are frontend wiring and doc edits with full vitest coverage — per the user-global workflow
the qa-boundary-tester handoff is at the implementer's discretion here; the `svelte-check` +
vitest + pytest gate above is the minimum.
