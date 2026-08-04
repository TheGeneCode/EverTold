# Plan: Search — Phase 4: Search UI in both shells

## Notes for future plans (from phase 3 as built)

- **Marks on the wire are UTF-16 code units, not code points.** JS `String.slice` is the only
  consumer of an offset and the device-side highlighter cannot count any other way, so the
  server converts at `service._build_hit` via the new `highlight.to_utf16`. Render a mark with
  a plain `text.slice(start, end)` — no code-point gymnastics — and keep an emoji body in any
  new fixture corpus so a regression cannot hide.
- **`runSearch` clamps to 200 by code point** (`[...query].slice(0, 200)`), matching how
  Pydantic counts `max_length`. The input field does not need its own maxlength for
  correctness; add one only as a courtesy.
- **`EMPTY_RESULT` carries `source: 'server'` even from the device path.** An empty result has
  nothing to attribute, so the source chip must be rendered from `groups.length > 0`, never
  unconditionally — otherwise a mirror search that found nothing claims the server answered.
  It is a shared exported object: never mutate it, spread it.
- **Groups arrive in rank order and hits within a group are already ranked.** Do not re-sort
  in a component; the first group holds the strongest hit because that hit created its bucket.
- **`matched_names` is always `[]` on a device result** — no life-fact seeding client-side. A
  "found because you searched for a person" affordance must degrade to nothing offline rather
  than looking broken.
- **`searchMirror` drops entries whose journal is not in `cachedJournals()`**, the same rule
  `feedItems` follows. A screen that searches before the journals cache is warm shows nothing;
  boot refreshes the cache, so order the page's loads accordingly.
- **`runSearch` re-throws a 401 and swallows everything else.** The screen needs a real branch
  for "signed out" (the shell's existing handling) separate from the silent device fallback.
- **The ports are duplication on purpose and the two test tables mirror each other.** Any
  change to `highlight.ts` or `ranking.ts` must land in `search/highlight.py` / `ranking.py`
  and both suites, or the snippet a reader sees changes when they reconnect.

## Phase Context

Phase 4 of 5. Phase 3 built `$lib/search/`: `types.ts` (the one `SearchResult` shape),
`highlight.ts` (`terms`, `markAll`, `makeSnippet`), `ranking.ts`, `local.ts`
(`searchMirror` / `searchThisDevice`), `recent.ts` (`readRecent` / `rememberSearch` /
`clearRecent`), and `run.ts` (`runSearch` — server first, device on `ApiError`). All of it is
unit-tested and unreachable from any screen.

This phase gives it a face: one `SearchScreen.svelte` rendered by both shells, the entry
points each shell can afford, and `?q=` highlighting on the two reading views so tapping a
result lands on the match. Strategy index: `plans/search/strategy-search.md`.

Run this after `search-phase-03.md` is complete and all its tests pass. Sized for one
`/implement-plan` session; if a limit interrupts the run, just re-run `/implement-plan` — it
resumes from its checkpoint file.

## Context

Both an 84-year-old writing her memories and her 70-year-old sister reading them need to find
"that story about Ruth", and UX-PRINCIPLES is binding for both (§22). The constraint that
shapes this phase is that the Journaler's tab bar is already full — four tabs plus a
conditional fifth — so search reaches the writer through the header and their own journal
screen, while the Viewer's three-tab bar gets a proper fourth tab.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Everything this phase renders | `$lib/search/run.ts`, `$lib/search/recent.ts`, `$lib/search/types.ts` |
| Result card heading and fuzzy memory date | `import { entryHeading, memoryDateSummary } from '$lib/journaler/entryDisplay'` |
| Draft badge on a Journaler's own result | `import { entryBadge } from '$lib/journaler/entryDisplay'` |
| All copy | `frontend/src/lib/strings.ts` — add a `search: { … }` block |
| Viewer tab bar (add `tab-search`) | `frontend/src/routes/(viewer)/+layout.svelte:146-218` |
| Journaler shell header (add the Search button) | `frontend/src/routes/(journaler)/+layout.svelte:52-61` |
| Journaler's journal screen (add the field) | `frontend/src/routes/(journaler)/journal/+page.svelte` |
| The two reading views to highlight in | `frontend/src/routes/(viewer)/read/[id]/+page.svelte:91-96`, `frontend/src/routes/(journaler)/entries/[id]/+page.svelte` |
| Component-test style | `frontend/src/lib/viewer/feedPage.svelte.test.ts`, `frontend/src/lib/components/NotificationBell.svelte.test.ts`, `frontend/src/lib/components/test-setup.ts` |
| Touch-target and tab classes to copy verbatim | `min-h-touch`, `min-h-touch-lg` as used across both layouts |

## Approach

One component, two routes. `SearchScreen.svelte` owns the input, the recent-searches list, the
states (idle / searching / results / no results), the source chip, and the result cards; the
two `+page.svelte` files are thin wrappers that give it a `homeHref` for the "nothing found,
go back" link and nothing else. Two screens that drift apart is how the Viewer's version ends
up with a fix the Journaler's never got.

Search runs **on submit**, not per keystroke. A debounced live search re-renders while an
elder is still reading the previous result (§10), and on a slow device it also means the
screen is never quite still. The input is a real `<form>` so the iOS keyboard shows "Search"
and Enter works without any key handling.

Highlight marks render as text slices wrapped in `<mark>` — never `{@html}`. That is the whole
reason phase 1 chose offsets over markup, and a small `Marked` snippet component keeps the
slicing in one place rather than repeated in three.

Tapping a result navigates to the reading view with `?q=` appended; that page marks the same
terms in its body and scrolls the first `<mark>` into view. Passing the query rather than an
offset means the reading view highlights correctly even if the entry changed between the
search and the tap.

Rejected: a modal/overlay search. A dialog makes everything behind it inert, and the
`SettingsSheet` experience already showed (see the `afterNavigate` comment in the Journaler
layout) that a `showModal()` surface that also navigates is a source of stuck screens.

## Implementation Steps

### Step 1 — Copy in `frontend/src/lib/strings.ts`
**Model:** haiku — a self-contained copy block against a settled design; every key is referenced by a named test.

Add a `search: { … }` block after the `viewer` block (which ends near line 265). Plain, warm,
no jargon (§9) — "story", never "entry"; "question", never "prompt":

```typescript
search: {
    title: 'Search — Evertold',
    heading: 'Find a story',
    // §18: the placeholder teaches what search is for. A person's name is the example
    // because it is the thing families actually look for, and the thing stemming would
    // otherwise be least reliable at.
    placeholder: 'A name, a place, a few words…',
    label: 'What are you looking for?',
    submit: 'Search',
    clear: 'Clear',
    searching: 'Looking…',
    // The idle state, before anything has been typed.
    idleHint: 'Type a name or a few words and we will find the stories that mention them.',
    recentHeading: 'You looked for',
    recentClear: 'Forget these',
    resultCount: (count: number) => (count === 1 ? '1 story' : `${count} stories`),
    groupHeading: (name: string) => `In ${name}'s journal`,
    // §13 and §18 together: says what happened, then what to try — and suggests the thing
    // most likely to work, which is a person's name.
    noResults: (query: string) => `Nothing here mentions “${query}”.`,
    noResultsHint: 'Try a person’s name, or fewer words.',
    // The status chip. Never an error dialog (§13) — device results are results.
    sourceDevice: 'Showing what is saved on this device.',
    truncated: 'Showing the first 50. Try a few more words to narrow it down.',
    // On a Journaler's own results only; a Viewer never sees a draft.
    badgeDraft: 'Not shared yet',
    open: 'Read this',
    // The Journaler's entry points.
    journalerAction: 'Search',
    journalFieldLabel: 'Look for a story'
},
```

Add `search: 'Search — Evertold'` to the existing `titles` block for consistency with how the
other screens set `<svelte:head><title>`.

### Step 2 — `frontend/src/lib/components/Marked.svelte`
**Model:** opus — the one place the app decides not to render user text as HTML.

A small component that renders text with highlight ranges, and the note explaining why it
exists:

```svelte
<script lang="ts">
	import type { Mark } from '$lib/search/types';

	/**
	 * Text with its matches emphasised — as text nodes, never as HTML.
	 *
	 * This component is the reason phase 1 returns `(start, end)` offsets instead of a
	 * server-rendered `<b>`. The alternative is `{@html}` on a body a family member typed
	 * freely, which is an injection hole in the least-validated field in the product. Here
	 * the text is sliced and the slices are rendered normally; nothing is ever parsed.
	 *
	 * Out-of-range or unsorted marks are ignored rather than throwing: a stale mark from a
	 * result that changed under the reader must degrade to plain text, not to a blank screen.
	 */
	let { text, marks = [] }: { text: string; marks?: readonly Mark[] } = $props();

	const pieces = $derived(split(text, marks));
</script>

{#each pieces as piece, index (index)}{#if piece.marked}<mark
			class="rounded bg-yellow-200 px-0.5 text-neutral-900">{piece.text}</mark
		>{:else}{piece.text}{/if}{/each}
```

`split(text, marks)` returns `{ text, marked }[]`: walk the sorted marks, emit the gap before
each as unmarked and the range as marked, emit the tail. Skip any mark where
`start < 0 || end > text.length || start >= end` or where `start` is before the previous
`end`. Keep the `{#each}` on one line as written — whitespace between the blocks would insert
spaces into the middle of words.

### Step 3 — `frontend/src/lib/components/SearchScreen.svelte`
**Model:** opus — the whole screen's state machine, and the one place the source chip can lie.

Props: `{ homeHref: string; homeLabel: string; showDraftBadge?: boolean }`.

State: `query` (bound to the input), `result: SearchResult | null`, `busy: boolean`,
`submitted: string` (the query the current `result` is for), `recent: string[]`.

`onMount`: `recent = readRecent()`.

`async function submit(event)`: `event.preventDefault()`; trim; return if empty; set
`busy = true`; `submitted = trimmed`; `rememberSearch(trimmed)`; `recent = readRecent()`;
`result = await runSearch(trimmed)`; `busy = false`. Wrap in `try/finally` so a re-thrown 401
still clears `busy` — the root layout handles the redirect, but a spinner that never stops is
worse than the error.

Markup, in order:

1. `<svelte:head><title>{strings.titles.search}</title></svelte:head>`
2. `<h1>` — `strings.search.heading`, `text-2xl font-semibold`, matching the reading views.
3. The form. A `<label for>` carrying `strings.search.label` (visible, not sr-only — §5 wants
   real labels), an `<input type="search" inputmode="search" enterkeyhint="search">` at
   `min-h-touch-lg w-full rounded-2xl border-2 border-neutral-400 px-4 text-xl`,
   `data-testid="search-input"`, `autocomplete="off"`. Then a full-width submit button styled
   like the reading view's Ask button (`min-h-touch-lg w-full rounded-2xl bg-neutral-900 …`),
   `data-testid="search-submit"`, disabled while `busy`, label `strings.search.submit` or
   `strings.search.searching`.
4. **Recent searches** — only when `result === null && recent.length > 0`. A heading and a
   list of buttons (`data-testid="search-recent"`), each of which sets `query` and submits.
   Plus a `search-recent-clear` button calling `clearRecent()`. Hidden once there are results:
   the screen has one job at a time (§7).
5. **Idle hint** — `strings.search.idleHint` when `result === null && recent.length === 0`.
6. **The source chip** — when `result?.source === 'device'`, render
   `strings.search.sourceDevice` with `role="status"`, `data-testid="search-source"`, styled as
   a quiet chip (`rounded-full bg-neutral-100 px-3 py-1 text-neutral-700`), never red, never a
   dialog (§13). Nothing at all when the source is the server: "this is normal" needs no chip.
7. **Truncation note** — `strings.search.truncated` when `result.truncated`,
   `data-testid="search-truncated"`.
8. **No results** — when `result !== null && result.groups.length === 0`:
   `strings.search.noResults(submitted)`, then `strings.search.noResultsHint`, then a link to
   `homeHref` labelled `homeLabel` so the screen is never a dead end (§7).
   `data-testid="search-empty"`.
9. **Groups** — `{#each result.groups as group (group.journal_id)}`: an `<h2>` of
   `strings.search.groupHeading(group.journaler_display_name)` (`data-testid="search-group"`)
   and the hits. Render the heading even for a single group: a Viewer holding one grant still
   benefits from knowing whose journal the story is in, and a heading that appears only
   sometimes is the reflow §10 forbids.
10. **Hit cards** — an `<a>` per hit, `data-testid="search-hit"`, href
    `\`${readHrefFor(hit)}?q=${encodeURIComponent(submitted)}\``, at least `min-h-touch-lg`,
    `rounded-2xl border border-neutral-300 p-4`, containing: the title as
    `<Marked text={entryHeading(hit)} marks={hit.title_marks} />` in `text-xl font-semibold`;
    the draft badge when `showDraftBadge && hit.status === 'draft'`; `memoryDateSummary(hit)`
    in `text-neutral-600`; and `<Marked text={hit.snippet.text} marks={hit.snippet.marks} />`
    in `text-lg leading-relaxed`.

`readHrefFor` comes in as part of the props so each shell routes to its own reading view —
add `readHref: (hit: SearchHit) => string` to the props rather than branching inside the
component.

`entryHeading` and `memoryDateSummary` take an `Entry`; widen their parameter types in
`frontend/src/lib/journaler/entryDisplay.ts` to the structural subsets they actually use
(`Pick<Entry, 'title'>` and `Pick<Entry, 'occurred_precision' | 'occurred_start' |
'occurred_end' | 'era_label'>`) so a `SearchHit` satisfies them with no adapter. That widening
is backwards-compatible — every existing caller passes a full `Entry`.

### Step 4 — The two routes
**Model:** sonnet — two thin wrappers whose only content is props already specified above.

`frontend/src/routes/(viewer)/search/+page.svelte`:

```svelte
<script lang="ts">
	import { resolve } from '$app/paths';
	import SearchScreen from '$lib/components/SearchScreen.svelte';
	import { strings } from '$lib/strings';
	import type { SearchHit } from '$lib/search/types';

	/**
	 * The Viewer's search. A wrapper, not a second screen: the Journaler's `/search` renders
	 * the same component with different links, so a fix lands on both at once.
	 */
	const readHref = (hit: SearchHit) => resolve('/(viewer)/read/[id]', { id: hit.entry_id });
</script>

<SearchScreen {readHref} homeHref={resolve('/feed')} homeLabel={strings.viewer.readBack} />
```

`frontend/src/routes/(journaler)/search/+page.svelte`: the same, with
`resolve('/(journaler)/entries/[id]', { id: hit.entry_id })`, `homeHref={resolve('/journal')}`,
`homeLabel={strings.journal.backToJournal}`, and `showDraftBadge`. A Journaler sees their own
drafts in results, so the badge is theirs alone.

Both route groups resolve to the bare path `/search`, which would collide — SvelteKit route
groups do not change the URL, exactly as the comment at the top of
`(viewer)/read/[id]/+page.svelte` records. Put the Journaler's at
`(journaler)/find/+page.svelte` (`/find`) and keep `/search` for the Viewer, or give the
Viewer `/search` and the Journaler `/journal/search`. **Use `/find` for the Journaler** and
say why in its docstring — the shorter, more findable URL belongs to the shell where search is
a primary tab.

### Step 5 — Entry points in both shells
**Model:** opus — touches the elder-facing navigation both shells are judged on.

**Viewer** (`frontend/src/routes/(viewer)/+layout.svelte`): add a fourth `<a>` to the `<nav>`,
between the journal tab and the Ask tab, `href={resolve('/search')}`,
`data-testid="tab-search"`, `aria-current` via `isActive('/search')`, label
`strings.search.journalerAction` (i.e. "Search"). Copy the class list from `tab-ask` verbatim.
Icon: a magnifier, same 24×24 stroke set as its neighbours —
`<circle cx="11" cy="11" r="7" /><path d="m16.5 16.5 4 4" />`.

**Journaler** (`frontend/src/routes/(journaler)/+layout.svelte`): the header currently holds
only the Settings button (lines 52-61). Add a Search link **before** it so the pair reads
left-to-right in the order they are used, same `min-h-touch rounded-xl border
border-neutral-400 px-4` styling, `href={resolve('/find')}`, `data-testid="journaler-search"`,
label `strings.search.journalerAction`. Leave the tab bar untouched, and add a comment saying
so:

```svelte
<!-- Search lives here rather than in the tab bar. The bar already carries four tabs and a
	 conditional fifth (Family); a sixth would put five-and-a-bit tabs on a 375px screen and
	 would reflow the moment a grant appears, which §8 budgets against and §10 forbids. The
	 writer's own doorway to search is this button and the field on My Journal. -->
```

**Journaler's journal screen** (`frontend/src/routes/(journaler)/journal/+page.svelte`): above
the entry list, a single-field form — label `strings.search.journalFieldLabel`, an input at
`min-h-touch-lg w-full … text-xl`, `data-testid="journal-search-field"` — that navigates to
`/find?q=…` on submit. This is the doorway that matters: the writer looking for an old story
is already on the screen that lists them.

`SearchScreen` must therefore read `page.url.searchParams.get('q')` on mount and run that
search immediately, so arriving from the journal field lands on results rather than on an
empty box with the words already typed.

### Step 6 — `?q=` highlighting on the two reading views
**Model:** opus — DOM measurement and scroll behaviour, where a wrong guard silently does nothing.

In both `frontend/src/routes/(viewer)/read/[id]/+page.svelte` (the body `<p>` at lines 91-96)
and `frontend/src/routes/(journaler)/entries/[id]/+page.svelte`:

- Read `const q = $derived(page.url.searchParams.get('q') ?? '')`.
- Replace the raw `{entry.body}` with
  `<Marked text={entry.body} marks={markAll(entry.body, terms(q))} />` when `q` is non-empty,
  and leave the plain render otherwise. Keep `whitespace-pre-wrap` on the wrapper — `Marked`
  emits text nodes, so the writer's own paragraph breaks survive exactly as before. Note that
  `markAll` runs on the *uncollapsed* body here, unlike `makeSnippet`, because the reading view
  shows the real thing.
- Scroll the first mark into view once the body has rendered:

```typescript
	// Runs after the marks are in the DOM, and only ever scrolls *down to* a match — never
	// away from one. A `?q=` that matches nothing (the story was edited between the search
	// and the tap) leaves the page exactly where it opened rather than jumping to the top,
	// because arriving somewhere unexpected is worse than arriving without the highlight.
	$effect(() => {
		if (entry === null || q === '') return;
		const first = bodyEl?.querySelector('mark');
		first?.scrollIntoView({ block: 'center', behavior: 'auto' });
	});
```

`behavior: 'auto'`, not `'smooth'`: §6 forbids motion on elder-facing screens beyond what is
necessary, and a smooth scroll on a long body is a screen that moves while somebody is
starting to read it.

### Step 7 — Component tests
**Model:** sonnet — five described suites over a settled component API, each assertion named in the Tests table.

Create `frontend/src/lib/components/Marked.svelte.test.ts` and
`frontend/src/lib/components/SearchScreen.svelte.test.ts`, plus
`frontend/src/lib/search/searchPage.svelte.test.ts` covering the two routes' wiring.
Model on `frontend/src/lib/viewer/feedPage.svelte.test.ts`; `$lib/search/run` is stubbed with
`vi.mock` in every case so no suite touches the network or Dexie.

## Tests

Setup: `frontend/src/lib/components/test-setup.ts` (jsdom + Svelte testing-library), already
wired in `vitest.config.ts`.

| Test name | Setup | Expected result |
|---|---|---|
| `Marked renders unmarked text verbatim` | `text: 'Ruth', marks: []` | one text node, no `<mark>` |
| `Marked wraps each range` | `'Ruth and Ruth'`, `[[0,4],[9,13]]` | two `<mark>`, both reading `Ruth` |
| `Marked does not introduce whitespace` | `'wedding'`, `[[0,3]]` | `textContent === 'wedding'` exactly |
| `Marked ignores out-of-range marks` | `'Ruth'`, `[[0,99]]` | plain text, no throw |
| `Marked ignores overlapping marks` | `'Ruth'`, `[[0,4],[2,4]]` | one `<mark>`, no duplicated characters |
| `Marked never renders raw HTML` | `text: '<img src=x onerror=1>'`, `marks: []` | `innerHTML` contains `&lt;img`; no `img` element in the DOM |
| `SearchScreen searches on submit` | fill input, click submit; `runSearch` stubbed | `runSearch` called once with the trimmed query |
| `SearchScreen does not search per keystroke` | type five characters, no submit | `runSearch` not called |
| `SearchScreen renders a hit card` | stub returns one group, one hit | `search-hit` present with the title, snippet, and memory date |
| `SearchScreen links a hit with the query` | as above, `submitted = 'ruth'` | href ends `?q=ruth` |
| `SearchScreen shows the device chip` | stub returns `source: 'device'` | `search-source` visible with `strings.search.sourceDevice` |
| `SearchScreen hides the chip for server results` | stub returns `source: 'server'` | `search-source` absent |
| `SearchScreen shows the truncation note` | stub returns `truncated: true` | `search-truncated` visible |
| `SearchScreen empty state names the query` | stub returns `groups: []` | `search-empty` contains the query and the hint, plus a link to `homeHref` |
| `SearchScreen shows recent searches before any result` | `localStorage` seeded with two | two `search-recent` buttons |
| `SearchScreen hides recent searches once results exist` | search, then check | no `search-recent` |
| `SearchScreen re-searches from a recent button` | click one | `runSearch` called with that query |
| `SearchScreen clears recent searches` | click `search-recent-clear` | list gone, `localStorage` key cleared |
| `SearchScreen runs a q param on mount` | mount at `/find?q=ruth` | `runSearch` called with `ruth` without any interaction |
| `SearchScreen shows the draft badge only when asked` | hit with `status: 'draft'`, `showDraftBadge` true then false | badge present, then absent |
| `SearchScreen clears busy after a rejected search` | `runSearch` rejects | submit button re-enabled, label back to `strings.search.submit` |
| `viewer search page links to the viewer reading view` | render the route | hit href starts `/read/` |
| `journaler find page links to the journaler entry view` | render the route | hit href starts `/entries/` |
| `viewer layout renders a search tab` | render `(viewer)/+layout.svelte` | `tab-search` present, href `/search`, ≥48px min height class |
| `journaler layout renders a header search link` | render `(journaler)/+layout.svelte` | `journaler-search` present, href `/find`; tab bar still has exactly its previous tabs |

## Verification

```
cd frontend && npm run test:unit -- --run src/lib/components src/lib/search
cd frontend && npm run lint && npm run check
just test-web
just build-web
```

`npm run check` must be 0 errors / 0 warnings. Then a manual smoke against `just dev-api` +
`just dev-web` using the dev seed:

1. As a Viewer: **Search** tab → type a name → results grouped under the Journaler's name with
   the name highlighted in each snippet.
2. Tap a result → the reading view opens with the match highlighted and scrolled into view.
3. Back, search again → the previous query appears under "You looked for".
4. As a Journaler: the header **Search** button and the field on My Journal both land on
   `/find`, the field carrying the typed words straight into results. The tab bar is unchanged.
5. Type `<b>hi</b>` into the box, wrapping a word one of your entries actually contains — the
   tags are dropped, the box is rewritten to the bare word, and the same results come back as
   typing the word plainly. Then type `<b>` alone: nothing to search for, and the empty state
   names it as literal text, never as markup.
