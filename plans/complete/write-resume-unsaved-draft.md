# Plan: `/write` resumes the most recent unfinished story

## Context

`docs/UX-AUDIT.md` Findings #10 (ticketed in `docs/FUTURE-IDEAS.md` › "`/write` does not resume
the most recent local-only draft"): the Write tab hard-codes `entry={null}`, so an elder who
walks away mid-story and comes back taps Write, gets a blank page, and has to find their own
words again through My Journal → Read → Change this. The draft is never lost — it is listed and
badged "Not saved yet" — but the writer has to already know that to get back to it.

This makes `/write` open the newest unfinished story instead, with a calm inline banner above
the editor that says why, a way to dismiss it, a "don't show me this again" tick, and a
"Start a new story instead" link so Write can still mean a blank page when that is what the
writer wants.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The screen being changed | `frontend/src/routes/(journaler)/write/+page.svelte` |
| The editor and its seed-once contract | `frontend/src/lib/components/EntryEditor.svelte` |
| Dismissible inline notice precedent (amber, `role="status"`, never a dialog) | `frontend/src/lib/components/ConflictNotice.svelte` |
| Mirror-only entry list, already newest-first, trash + unresolved conflicts filtered | `listEntries` — `frontend/src/lib/sync/entries.ts` |
| Local device preference + throwing-storage guard | `readTextSize`/`writeTextSize` in `frontend/src/lib/journaler/prefs.ts`, `safeStorage` in `frontend/src/lib/journaler/storage.ts` |
| Pure display/selection helpers for entries | `frontend/src/lib/journaler/entryDisplay.ts` (pattern to mirror for `resumeDraft.ts`) |
| Mirror-only prompt read for the answering heading | `getPrompt` — `frontend/src/lib/sync/prompts.ts` |
| Journal id, cache-first so Write opens offline | `ownJournalId` — `frontend/src/lib/journaler/ownJournal.ts` |
| Centralised copy + the audits that police it | `frontend/src/lib/strings.ts`, `strings.copy.test.ts`, `strings.hardcoded.test.ts` |
| Route-page unit-test harness (mount a `+page.svelte`, real Dexie, stubbed engine) | `frontend/src/lib/journaler/questionsPage.svelte.test.ts` |
| Wire-shaped fixtures | `makeEntry`, `makePrompt` — `frontend/src/lib/sync/test-helpers.ts` |
| e2e journaler helpers | `signInAsNewJournaler`, `writeBody`, `openOnlyEntry` — `frontend/e2e/journaler.ts` |

## Approach

`/write` resolves one question before it renders anything: *is there an unfinished story to
pick up?* The answer comes from the mirror alone (`listEntries`), so it is the same code path
offline — the state Findings #10 was actually reported from. The newest `status: 'draft'` row
with words in it wins, ordered by `updated_at` (most recently *worked on*, which is not the
same as most recently created), and it is handed to `EntryEditor` as its `entry` prop. Nothing
about the editor, the autosave engine, or the outbox changes: resuming from Write becomes
byte-for-byte the same operation as resuming from `/entries/[id]/edit`, which is the whole
reason this is safe.

The explanation is an inline amber banner modelled on `ConflictNotice.svelte`, **not** a modal.
UX-PRINCIPLES §11 bans the unsaved-changes modal outright and §13 makes this class of message a
status rather than a dialog; a `<dialog>` here would take focus and stand between an elder and
their own words on the one screen that must never do that. The banner carries the sentence, an
✕, a "don't show me this again" tick, and the escape hatch.

Two rejected alternatives, recorded so they are not re-litigated. **Redirecting `/write` to
`/entries/[id]/edit?resumed=1`** would reuse the existing edit screen for free, but it turns the
back button into a trap: back lands on `/write`, which redirects forward again. **Suppressing
the resume itself** when "don't show me this again" is ticked was rejected because the tick
belongs to the *explanation*, not the behaviour — someone who has learned what Write does still
wants Write to do it.

The escape hatch is a query param (`/write?new=1`) rather than component state, so it survives
a reload and a back-navigation, matching how `?prompt=` already works on this screen.

### Precedence on `/write`, in order

1. `?new=1` → always a blank story. No resume, no banner.
2. `?prompt=<id>` → answering that specific question. Resume **only** if the newest resumable
   draft's `answered_prompt_id === <id>` (so tapping the same question twice continues one
   answer instead of forking two); otherwise a blank story, no banner.
3. Otherwise → resume the newest resumable draft, banner unless suppressed.

### What counts as "resumable"

A `MirrorEntry` from `listEntries(journalId)` (which has already dropped trashed rows and
unresolved conflict copies) where:

- `status === 'draft'`, and
- `body.trim() !== ''` **or** `(title ?? '').trim() !== ''`.

The emptiness guard is load-bearing: an entry whose text the writer deleted down to nothing
would otherwise resume as a blank page under a banner claiming there was a story there, which
is the one thing §13 forbids — copy that is not true.

## Implementation Steps

**Model profile:** 1 opus · 6 sonnet · 0 haiku

### Step 1 — Copy in the central strings module

**Model:** sonnet — small, but the copy audits constrain both the wording and the key names.

File: `C:\Users\localuser\dev\evertold\frontend\src\lib\strings.ts`

Insert a new `resumeDraft` block immediately **after** the `journal: { … }` block (which ends
at the line `backToJournal: 'Back to My Journal'` / `},`, currently around line 964–965) and
before `conflicts: {`:

```ts
	// The banner `/write` shows when it has picked up an unfinished story rather than opening a
	// blank page. §13: it says plainly what happened and that nothing was lost, and it is a
	// status strip, never a dialog — §11 bans the unsaved-changes modal outright.
	resumeDraft: {
		notice: (date: string) =>
			`You were writing this on ${date} and have not shared it with your family yet. Pick up where you left off — nothing was lost.`,
		dismiss: 'Close this message',
		neverAgain: "Don't show me this again",
		startNew: 'Start a new story instead'
	},
```

Constraints these strings already satisfy — do not lose them when editing:

- `strings.copy.test.ts` › "no elder-facing string uses a glossary term as if it were English"
  bans, case-insensitively and on word boundaries: `prompt`, `audience`, **`entry`**,
  **`entries`**, `journaler`, `viewer`, `steward`, `sync`, `mirror`, `outbox`, `revision`,
  `tombstone`, `claim token`, `device session`. Say **story**, never "entry" or "draft entry".
- `strings.copy.test.ts` › "success copy names what happened for the family" scopes itself to
  leaf **paths** matching `publish.*` or `/confirm|saved/i`. `resumeDraft.*` matches none of
  them — keep it that way, i.e. do not rename a key to something like `resumeDraft.savedNotice`.
- The error-copy audits scope to paths starting `errors.` or ending `Error`/`errors`. Not
  applicable here.
- `walkStrings` calls the 1-arg `notice` with the placeholder `'Sam'`, so the rendered audit
  value is "You were writing this on Sam and have not shared it…". That still passes every
  check above; no allowlist entry is needed.

### Step 2 — The "don't show me this again" preference

**Model:** sonnet — a direct copy of the `readTextSize`/`writeTextSize` shape already in the file.

File: `C:\Users\localuser\dev\evertold\frontend\src\lib\journaler\prefs.ts`

This module currently documents itself as "The XL text toggle". Widen the module docstring to
"Local, device-scoped preferences for the person writing" (keeping the existing sentence about
why the text size is never server-side), then append:

```ts
const RESUME_NOTICE_KEY = 'evertold.resumeNoticeOff';

/**
 * Whether the writer has asked not to see the "you were writing this" banner again.
 *
 * Suppresses only the *explanation*, never the resume itself: somebody who has learned what
 * Write does still wants Write to do it. Device-scoped for the same reason the text size is —
 * it is a property of the phone somebody writes on, and an elder must not wait on a network
 * round trip to stop being told something they already know.
 */
export function readResumeNoticeSuppressed(): boolean {
	try {
		return safeStorage()?.getItem(RESUME_NOTICE_KEY) === 'off';
	} catch {
		return false;
	}
}

/**
 * Remember the tick. A storage that will not take it is not an error the writer can act on:
 * the banner is dismissed for this session either way, and it is a footnote, not their story.
 */
export function suppressResumeNotice(): void {
	try {
		safeStorage()?.setItem(RESUME_NOTICE_KEY, 'off');
	} catch {
		// See above — a preference that cannot be remembered is still honoured right now.
	}
}
```

`safeStorage` is already imported at the top of this file; do not add a second import. Default
on a throwing or absent storage is `false` (**show** the banner) — the fail-safe direction is
explaining too often, never leaving an elder wondering why their blank page has words in it.

### Step 3 — The pure selection rule

**Model:** sonnet — a pure function with a named analogue (`entryDisplay.ts`) and a full test table.

New file: `C:\Users\localuser\dev\evertold\frontend\src\lib\journaler\resumeDraft.ts`

```ts
import type { MirrorEntry } from '$lib/sync/db';

/**
 * Which unfinished story `/write` should pick up, or none.
 *
 * Pure, and separate from the screen for the same reason `entryDisplay.ts` is: "what counts as
 * a story worth resuming" is a rule with edges (an emptied draft, a story answering a
 * different question, two drafts written the same second) and those edges deserve a unit test
 * that does not need a mounted component to reach them.
 *
 * The caller passes rows from `listEntries`, which has already dropped trashed rows and
 * unresolved conflict copies. This function only narrows further; it never widens.
 */

/** A draft with words in it. */
function hasWords(entry: MirrorEntry): boolean {
	return entry.body.trim() !== '' || (entry.title ?? '').trim() !== '';
}

/**
 * Most recently *worked on* first — `updated_at`, not `created_at`.
 *
 * Deliberately not `mirror.ts`'s `newestFirst`: that one orders by `created_at` because it has
 * an online twin whose SQL says `created_at desc`. There is no server list here, and a story
 * started last week and edited this morning is the one somebody means by "what I was writing".
 * Ties fall back to `created_at` and then to a descending id (UUIDv7, so descending id is
 * newest-minted), which makes the order total and the tests deterministic.
 */
function lastWorkedOnFirst(a: MirrorEntry, b: MirrorEntry): number {
	if (a.updated_at !== b.updated_at) return b.updated_at.localeCompare(a.updated_at);
	if (a.created_at !== b.created_at) return b.created_at.localeCompare(a.created_at);
	return b.id.localeCompare(a.id);
}

/**
 * The story `/write` resumes, or `null` for a blank page.
 *
 * `answeredPromptId` is the `?prompt=` on the URL. When it is set the writer came here to
 * answer one specific question, so only a draft already linked to that question may be
 * resumed — otherwise tapping a question would drop somebody into an unrelated half-story,
 * and tapping the same question twice would fork two answers to it.
 */
export function pickResumableDraft(
	entries: MirrorEntry[],
	answeredPromptId: string | null = null
): MirrorEntry | null {
	const candidates = entries
		.filter((entry) => entry.status === 'draft' && hasWords(entry))
		.sort(lastWorkedOnFirst);
	const newest = candidates[0] ?? null;
	if (newest === null) return null;
	if (answeredPromptId !== null && newest.answered_prompt_id !== answeredPromptId) return null;
	return newest;
}
```

### Step 4 — The banner component

**Model:** sonnet — a close structural copy of `ConflictNotice.svelte` with a fixed markup spec.

New file: `C:\Users\localuser\dev\evertold\frontend\src\lib\components\ResumeDraftNotice.svelte`

Props: `{ writtenOn: string; onclose: () => void; onnevershow: () => void; newHref: string }`.

- `writtenOn` — an already-formatted date string, so the component authors no copy and no
  locale logic. The page passes `new Date(draft.updated_at).toLocaleDateString()`.
- `onclose` — dismiss for this visit only.
- `onnevershow` — tick the box: persist the preference **and** dismiss. Fires on the checkbox's
  `change` only when it becomes checked; unticking it does nothing (the banner is already gone,
  and there is no elder-facing screen for un-suppressing it — that is a deliberate v1 limit,
  recorded in Step 7's docs note).
- `newHref` — the "Start a new story instead" target, resolved by the caller.

Markup requirements:

- Root `<div role="status" aria-live="polite" class="no-print mb-4 rounded-xl border border-amber-300 bg-amber-50 p-4" data-testid="resume-draft-notice">` — same amber, same `no-print`,
  same `role="status"` as `ConflictNotice.svelte`. Amber because nothing is wrong and nothing
  was lost; `role="status"` because it must announce without stealing focus.
- The sentence: `<p>{strings.resumeDraft.notice(writtenOn)}</p>`.
- The ✕ button: `type="button"`, `class="min-h-touch min-w-touch …"` (§4 — ≥48px targets;
  `min-h-touch` is the project's existing utility, see `ConflictNotice.svelte` and
  `SaveBar.svelte`), `aria-label={strings.resumeDraft.dismiss}`, content `✕`,
  `data-testid="resume-draft-dismiss"`, `onclick={onclose}`.
- The tick: a `<label class="mt-3 flex min-h-touch items-center gap-3">` wrapping
  `<input type="checkbox" class="h-6 w-6" data-testid="resume-draft-never" onchange={…}>` and
  `<span>{strings.resumeDraft.neverAgain}</span>`. The label wraps the input so the words are
  part of the target (§4).
- The escape hatch: `<a class="mt-3 inline-flex min-h-touch items-center underline" href={newHref} data-testid="resume-draft-new">{strings.resumeDraft.startNew}</a>`.

Every visible string comes from `strings` — `strings.hardcoded.test.ts` scans
`lib/components/**/*.svelte` for two-or-more-word prose in text nodes and in literal
`aria-label=` / `placeholder=` / `title=` / `alt=` / `label=` attributes. A bare `✕` text node
is fine (the allowlist permits pure-punctuation/symbol literals), and `aria-label={…}` in
mustache form is not matched by the attribute regex, which only sees `aria-label="…"`.

### Step 5 — Wire the Write screen

**Model:** opus — the seed-once contract, the remount key, and the three-way param precedence are
the silent-failure class: get any of them wrong and the screen still renders, just with the
wrong story or a stale one.

File (rewrite the `<script>` and the markup below it):
`C:\Users\localuser\dev\evertold\frontend\src\routes\(journaler)\write\+page.svelte`

Context the escalated agent needs, stated in full because this step must stand alone:

- **`EntryEditor.svelte` seeds once and never re-reads the prop.** Its line
  `const seed = untrack(() => entry);` takes ownership at mount; from then on the autosave
  engine is the only writer. Therefore the editor **must not mount before the resume decision
  is made**, or it will seed `null` and the resumed story will never appear. Gate the render on
  a `resumeResolved` flag, and wrap `<EntryEditor …>` in `{#key resumed?.id ?? 'new'}` so an
  in-SPA navigation between `/write` and `/write?new=1` remounts it with the right seed instead
  of keeping the old one.
- **`data-testid="entry-editor"` must stay on the editor and must remain the screen's readiness
  signal.** `frontend/e2e/screens.ts` declares `{ id: 'journaler-write', path: '/write', ready: 'entry-editor' }`, and both `frontend/e2e/ux-rules.spec.ts` ("controls stay in the same place
  between visits") and `frontend/e2e/a11y.spec.ts` walk the screen on that testid. That testid
  lives inside `EntryEditor.svelte`; do not add a second one.
- **`data-testid="write-loading"` and `data-testid="write-error"` must survive**, with the same
  copy (`strings.errors.loading`, `strings.errors.offline`) — the loading branch now also
  covers "the resume decision is still pending".
- **Existing `?prompt=` parsing must not change shape.** The current `|| null` (not `??`) is
  deliberate: a bare `?prompt=` parses as `''`, which is not absent but must behave like it.
  `frontend/e2e/email-digest.spec.ts:245` navigates to `/write?prompt=does-not-exist` and
  expects the plain composer.
- `listEntries(journalId)` is `frontend/src/lib/sync/entries.ts` → `listMirrorEntries`, which is
  mirror-only (never a network call) and already filters trashed rows and unresolved conflict
  copies. Reading it is what keeps Write openable in airplane mode, which is the state
  Findings #10 was reported from.
- `resolve` comes from `$app/paths`. `resolve('/write')` is the route id for this screen; the
  query string must be appended by hand, and the `svelte/no-navigation-without-resolve` lint
  rule only recognises `resolve(...)` as the whole argument — see the identical situation in
  `frontend/src/routes/(journaler)/journal/+page.svelte`'s `find()` for the exact
  `// eslint-disable-next-line svelte/no-navigation-without-resolve` precedent. Here the value
  goes into an `href`, so write `const newHref = \`${resolve('/write')}?new=1\`;` and carry the
  same disable comment if the rule fires on it.

Replacement `<script lang="ts">`:

```ts
	import { page } from '$app/state';
	import { resolve } from '$app/paths';
	import EntryEditor from '$lib/components/EntryEditor.svelte';
	import ResumeDraftNotice from '$lib/components/ResumeDraftNotice.svelte';
	import { ownJournalId } from '$lib/journaler/ownJournal';
	import { readResumeNoticeSuppressed, suppressResumeNotice } from '$lib/journaler/prefs';
	import { pickResumableDraft } from '$lib/journaler/resumeDraft';
	import type { MirrorEntry, MirrorPrompt } from '$lib/sync/db';
	import { db } from '$lib/sync/db';
	import { listEntries } from '$lib/sync/entries';
	import { getPrompt } from '$lib/sync/prompts';
	import { readAuth } from '$lib/sync/session';
	import { strings } from '$lib/strings';

	let journalId = $state<string | null>(null);
	let failed = $state(false);
	let answeredPrompt = $state<MirrorPrompt | null>(null);
	let journalerPersonId = $state<string | null>(null);

	// `|| null` (not `??`), deliberately: a bare `?prompt=` with no value parses as `''`, which
	// is not "absent" but must behave like it — an empty id would otherwise reach `createEntry`
	// and `markAnswered` as a real-looking value instead of "no prompt linked".
	const answeredPromptId = $derived(page.url.searchParams.get('prompt') || null);
	/** The escape hatch from the banner: Write still has to be able to mean a blank page. */
	const forceNew = $derived(page.url.searchParams.get('new') === '1');
	// eslint-disable-next-line svelte/no-navigation-without-resolve
	const newHref = `${resolve('/write')}?new=1`;

	/** The unfinished story this visit picked up, or null for a blank page. */
	let resumed = $state<MirrorEntry | null>(null);
	/**
	 * The editor seeds its text once, at mount (`EntryEditor.svelte`'s `untrack`), so it must
	 * not render until this is true — a mount before the mirror answers would seed a blank page
	 * and the resumed story would never appear.
	 */
	let resumeResolved = $state(false);
	let showNotice = $state(false);

	$effect(() => {
		// Cache first, so Write opens with no connection — the one screen an elder is most
		// likely to reach for in airplane mode.
		ownJournalId()
			.then((id) => {
				if (id === null) failed = true;
				else journalId = id;
			})
			.catch(() => (failed = true));
		readAuth(db)
			.then((auth) => (journalerPersonId = auth?.person_id ?? null))
			.catch(() => (journalerPersonId = null));
	});

	$effect(() => {
		const id = journalId;
		const blank = forceNew;
		const promptId = answeredPromptId;
		if (id === null) return;

		resumeResolved = false;
		if (blank) {
			resumed = null;
			showNotice = false;
			resumeResolved = true;
			return;
		}
		// Mirror-only, like every other read on this screen: offline is the state this whole
		// feature exists for, and a network miss must never cost somebody their blank page.
		listEntries(id)
			.then((entries) => {
				resumed = pickResumableDraft(entries, promptId);
				showNotice = resumed !== null && !readResumeNoticeSuppressed();
			})
			.catch(() => {
				// A mirror that will not open is not something the writer can act on. Fall through
				// to the ordinary blank page rather than putting an error above their story.
				resumed = null;
				showNotice = false;
			})
			.finally(() => (resumeResolved = true));
	});

	/**
	 * The question shown above the title, if there is one. On a resume it comes from the story
	 * itself, so picking up a half-written answer still shows what was asked.
	 *
	 * Note this is *only* the display link. `answeredPromptId` — the prop that actually links a
	 * new story to a question at create time — is left untouched, because a resumed story was
	 * already linked (or deliberately not) when it was minted.
	 */
	const contextPromptId = $derived(answeredPromptId ?? resumed?.answered_prompt_id ?? null);

	$effect(() => {
		const id = contextPromptId;
		if (id === null) {
			answeredPrompt = null;
			return;
		}
		// Mirror-only, same as every other prompt read (sync/prompts.ts): a miss here just
		// means today's plain Write, never a dialog.
		getPrompt(id)
			.then((prompt) => (answeredPrompt = prompt ?? null))
			.catch(() => (answeredPrompt = null));
	});

	function dismissNotice(): void {
		showNotice = false;
	}

	function neverShowNotice(): void {
		suppressResumeNotice();
		showNotice = false;
	}
```

Replacement markup:

```svelte
<svelte:head><title>{strings.titles.write}</title></svelte:head>

{#if journalId && resumeResolved}
	<h1 class="mt-4 text-2xl font-semibold">{strings.journaler.tabWrite}</h1>
	{#if showNotice && resumed}
		<ResumeDraftNotice
			writtenOn={new Date(resumed.updated_at).toLocaleDateString()}
			onclose={dismissNotice}
			onnevershow={neverShowNotice}
			{newHref}
		/>
	{/if}
	<!-- The editor seeds its text once at mount, so it has to be rebuilt when the story it is
		 seeded from changes — navigating from /write to /write?new=1 without this would keep
		 the resumed words on screen under a blank page's URL. -->
	{#key resumed?.id ?? 'new'}
		<EntryEditor
			entry={resumed}
			{journalId}
			{answeredPromptId}
			{answeredPrompt}
			{journalerPersonId}
		/>
	{/key}
{:else if failed}
	<p class="mt-4" data-testid="write-error">{strings.errors.offline}</p>
{:else}
	<p class="mt-4" data-testid="write-loading">{strings.errors.loading}</p>
{/if}
```

Two properties to verify by reading, not by assuming:

1. `EntryEditor`'s `answeredPromptId` prop is used **only** inside `ensureEntryId`, which
   returns early when `entryId !== null`. A resumed story sets `entryId` from its seed, so the
   prop cannot re-link or re-`markAnswered` an existing story. Passing it through unchanged is
   therefore safe and keeps the `?prompt=` + blank-page path exactly as it was.
2. `answeredPrompt` feeds `answerAudienceFor` → `SaveBar`'s `notice` and `initialSharePersonId`.
   Read `SaveBar.svelte`: `initialSharePersonId` only pre-ticks the audience picker's first
   open and `notice` is display-only — neither writes visibility. Showing the question above a
   resumed answer therefore changes no stored state.

### Step 6 — Unit tests

**Model:** sonnet — bulk generation from the Tests table against an established harness.

**New file** `C:\Users\localuser\dev\evertold\frontend\src\lib\journaler\resumeDraft.test.ts` — plain
Vitest, no DOM. Build rows with `makeEntry` from `$lib/sync/test-helpers` spread with
`{ is_deleted: 0 as const, is_conflict: 0 as const }` to make a `MirrorEntry`, exactly as
`EntryEditor.svelte.test.ts` does for `makePrompt`. Cover every row of the Tests table below
whose subject is `pickResumableDraft`.

**New file**
`C:\Users\localuser\dev\evertold\frontend\src\lib\journaler\writePage.svelte.test.ts` — mount the
route page, modelled line-for-line on
`frontend/src/lib/journaler/questionsPage.svelte.test.ts`:

```ts
import WritePage from '../../routes/(journaler)/write/+page.svelte';
```

with the same mock set that file uses:

```ts
vi.mock('$app/paths', () => ({ resolve: (path: string) => path }));
vi.mock('$lib/sync/engine', () => ({
	engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
}));
vi.mock('$lib/sync/api', () => ({ syncPull: vi.fn(), syncPush: vi.fn() }));
```

plus a `$app/state` mock exposing a settable `page.url`, so each test can drive `/write`,
`/write?new=1` and `/write?prompt=…`:

```ts
const url = { current: new URL('http://localhost/write') };
vi.mock('$app/state', () => ({ page: { get url() { return url.current; } } }));
```

`localStorage` does not exist in the `node` test environment — stub it per test with
`vi.stubGlobal('localStorage', { getItem: …, setItem: … })` and `vi.unstubAllGlobals()` in
`afterEach`, the pattern `frontend/src/lib/journaler/prefs.test.ts` already uses. Seed the
signed-in session with `rememberAuth(db, { … journal_id: JOURNAL … })` and rows with
`putEntry(db, makeEntry({ … }))`, clearing `db.entries`, `db.outbox`, `db.prompts` and
`db.meta` in `beforeEach`.

### Step 7 — e2e coverage and the docs the ticket lives in

**Model:** sonnet — one Playwright case plus three prose edits, each against a named anchor.

**e2e** — append to
`C:\Users\localuser\dev\evertold\frontend\e2e\journaler-write.spec.ts`:

```ts
test('coming back to Write picks up the unfinished story and says so', async ({ browser, page }) => {
	const journaler = await signInAsNewJournaler(browser, page, 'Resume');
	try {
		const app = journaler.page;
		const body = `Half a memory about the orchard — ${uniqueName('resume')}`;

		await app.getByTestId('home-write').click();
		await writeBody(app, body);

		// Leave and come back the way an elder does: a tab tap, then the Write tab again.
		await app.getByTestId('tab-journal').click();
		await app.getByTestId('tab-write').click();

		await expect(app.getByTestId('entry-body')).toHaveValue(body);
		await expect(app.getByTestId('resume-draft-notice')).toBeVisible();

		// The escape hatch really reaches a blank page, and the banner goes with it.
		await app.getByTestId('resume-draft-new').click();
		await expect(app.getByTestId('entry-body')).toHaveValue('');
		await expect(app.getByTestId('resume-draft-notice')).toBeHidden();
	} finally {
		await journaler.dispose();
	}
});
```

`uniqueName` is already imported in that file from `./steward`; `writeBody` and
`signInAsNewJournaler` from `./journaler`.

**Regression note to check while here, not to fix speculatively:** `writeOffline` in
`frontend/e2e/journaler.ts` does `page.goto('/write')` and then fills the body. Every current
caller (`edge-states.spec.ts:183`, and the `journaler-publish.spec.ts` tests) starts from a
`signInAsNewJournaler` with an empty journal, so no draft exists to resume and behaviour is
unchanged. `aFamily` (`frontend/e2e/viewer.ts`) writes nothing at all, so the
`ux-rules.spec.ts` placement walk and the `a11y.spec.ts` walk both still see `/write` with no
banner and identical bounding boxes across all three visits. If a future helper needs a
guaranteed blank composer it should navigate to `/write?new=1`; do not change `writeOffline`
now.

**Docs:**

1. `C:\Users\localuser\dev\evertold\docs\FUTURE-IDEAS.md` — delete the whole "Known gap: `/write`
   does not resume the most recent local-only draft" bullet (currently the third bullet under
   "Ticketed from the elder-UX audit (phase 13)", lines ~172–177). That file's own header says
   it is for capability the app does not have yet; this one now exists.
2. `C:\Users\localuser\dev\evertold\docs\UX-AUDIT.md` — in the Findings row `| 10 | polish
   (downgraded from serious) | Write local draft | …` (line ~241), replace the trailing
   "Ticketed: `docs/FUTURE-IDEAS.md` › …" sentence with a resolution sentence naming
   `plans/complete/write-resume-draft/` and stating the behaviour that shipped: `/write`
   resumes the most recently worked-on unfinished story, explains it in a dismissible amber
   status strip (never a modal — §11), and keeps a blank page reachable at `/write?new=1`.
3. `C:\Users\localuser\dev\evertold\README.md` — if and only if it already documents the Write
   screen's behaviour, add one sentence there. Grep for `"/write"` first; if the screen has no
   prose entry, add nothing rather than inventing a section.

Also record the one deliberate v1 limit in the `ResumeDraftNotice.svelte` docstring: once
"Don't show me this again" is ticked there is no elder-facing way to un-tick it (clearing site
data is the only reset). That is the same shape as every other `evertold.*` local preference
and is not worth a settings row for a banner somebody has explicitly asked never to see again.

## Tests

Shared fixtures: `frontend/src/lib/sync/test-helpers.ts` (`makeEntry`, `makePrompt`).

| Test name | Setup | Expected |
|---|---|---|
| `pickResumableDraft` — returns the most recently *worked on* draft | Two drafts: A `created_at` 2026-01-01 / `updated_at` 2026-03-01; B `created_at` 2026-02-01 / `updated_at` 2026-02-02 | Returns A — `updated_at` wins over `created_at` |
| `pickResumableDraft` — ignores published stories | One `status: 'published'` row with a body, no drafts | `null` |
| `pickResumableDraft` — ignores an emptied draft | One draft with `body: '   '` and `title: null` | `null` |
| `pickResumableDraft` — keeps a titled draft with an empty body | One draft with `body: ''`, `title: 'The orchard'` | Returns that row |
| `pickResumableDraft` — returns null for an empty list | `[]` | `null` |
| `pickResumableDraft` — ties break on `created_at` then descending id | Two drafts, identical `updated_at`, identical `created_at`, ids `a…`/`b…` | Returns the `b…` row |
| `pickResumableDraft` — with a prompt id, resumes only a matching answer | Newest draft `answered_prompt_id: 'q1'`; call with `'q1'` | Returns that draft |
| `pickResumableDraft` — with a prompt id, refuses an unrelated draft | Newest draft `answered_prompt_id: null`; call with `'q1'` | `null` (blank page) |
| `pickResumableDraft` — with a prompt id, does not skip past the newest to find a match | Newest draft `answered_prompt_id: null`, older draft `answered_prompt_id: 'q1'`; call with `'q1'` | `null` — only the newest is ever a candidate |
| Write page — resumes the draft into the editor | `rememberAuth` with `journal_id`; one draft `body: 'The orchard'`; url `/write` | `entry-body` holds `'The orchard'`; `resume-draft-notice` visible |
| Write page — opens blank when there is no draft | Session seeded, `db.entries` empty; url `/write` | `entry-body` empty; `resume-draft-notice` absent |
| Write page — `?new=1` opens blank even with a draft present | One draft with a body; url `/write?new=1` | `entry-body` empty; no notice |
| Write page — `?prompt=` opens blank when the draft answers nothing | One draft, `answered_prompt_id: null`; url `/write?prompt=q1` | `entry-body` empty; no notice |
| Write page — `?prompt=` resumes the answer already started for that question | One draft `answered_prompt_id: 'q1'`, plus that prompt via `putPrompt`; url `/write?prompt=q1` | `entry-body` holds the draft; notice visible; `prompt-context` shows the question |
| Write page — a resumed answer shows the question that was asked | Draft `answered_prompt_id: 'q1'` + prompt row; url `/write` (no query) | `prompt-context` renders the prompt's `rendered_text` |
| Write page — dismissing hides the banner and leaves the words | Draft present; click `resume-draft-dismiss` | Notice gone; `entry-body` still holds the draft |
| Write page — the tick persists and suppresses the banner next visit | Stub a real Map-backed `localStorage`; tick `resume-draft-never`; unmount and remount | `setItem('evertold.resumeNoticeOff', 'off')` was called; remount shows the draft with **no** notice |
| Write page — a throwing `localStorage` still shows the banner | Stub `getItem` to throw; one draft | Notice visible (fail-safe is to explain) |
| Write page — a mirror read that rejects falls back to a blank page, not an error | Mock `listEntries` to reject; url `/write` | `entry-editor` renders with an empty body; no `write-error` |
| `readResumeNoticeSuppressed` — defaults to false with nothing stored | `localStorage.getItem` → `null` | `false` |
| `suppressResumeNotice` — survives a throwing `setItem` | `setItem` throws | Does not throw |
| e2e — coming back to Write picks up the unfinished story and says so | Step 7's spec | Body restored, banner visible, `?new=1` reaches a blank page |

## Verification

From `C:\Users\localuser\dev\evertold`, using `just` recipes only — `backend/tests/test_ci_workflow.py`
fails the build if a workflow ever calls the underlying commands directly, and `just check` and
CI must not drift:

```
just lint-web
just test-web
just build-web
```

Then the browser-level guards this change can plausibly break — the placement walk, the axe
sweep and the write specs all visit `/write`:

```
just test-e2e
```

`just test-web` runs Vitest once (`npm run test:unit -- --run`); `just lint-web` is
`prettier --check . && eslint .`, which must come back with **0 warnings**. No backend code
changes, so `just lint-api` / `just test-api` are not required for this plan — run
`just check` only if you want the full gate.

Manual smoke (the path Findings #10 was reported from, and the one no unit test reaches):

1. Sign in as a Journaler, tap **Write**, type a sentence, wait for the chip to read
   "Shared ✓".
2. Tap **My Journal**, then **Write** again → the sentence is there, with the amber banner
   above it.
3. Tap **Start a new story instead** → a blank page, no banner, URL is `/write?new=1`.
4. Go back to **Write**, tick **Don't show me this again**, reload → the sentence is still
   resumed, and the banner is gone.
5. Turn the network off (DevTools → Offline), reload `/write` → the sentence still resumes;
   the chip reads "Saved on this device". This is the offline path the whole feature exists for.
6. With a screen reader on, land on `/write` with a draft → the banner is announced politely
   and focus is still on the page, never trapped.

Then hand the change to the **qa-boundary-tester** agent per the user-global workflow before
committing.
