# Plan: Journaler writing experience — Phase 2: Journaler shell + Home

## Phase Context

Phase 2 of 5. Phase 1 added `person.phone`, `GET /auth/help-contact`, and the
`order=written` entry sort.
This phase builds the SPA surfaces an elder never leaves: typed API clients for entries and
journals, the XL-text preference, journaler-aware boot routing, the `(journaler)` shell with
its bottom tab bar / settings sheet / help footer, and the Home screen.
Run this after `journaler-writing-experience-phase-01.md` is complete and all its tests pass.
Strategy index: `plans/journaler-writing-experience/strategy-journaler-writing-experience.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

The SPA currently boots into `/setup`, `/login`, `/join`, or `/admin` — there is nowhere for a
Journaler to land. `decideBootRoute` only distinguishes signed-in from signed-out, and the
`admin/+layout.svelte` header is the only shell that exists. This phase gives the Journaler a
home: three word-labelled bottom tabs, a settings sheet holding the XL-text toggle, and the
help footer that UX-PRINCIPLES §14 makes binding.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| HTTP wrapper + error type | `request<T>`, `ApiError` — `frontend/src/lib/api/client.ts` |
| Auth client + `Person` type | `frontend/src/lib/api/auth.ts` |
| Boot routing (pure) | `decideBootRoute` — `frontend/src/lib/session.ts` |
| Boot routing (navigation) | `frontend/src/routes/+layout.svelte` |
| Nav shell pattern | `frontend/src/routes/admin/+layout.svelte` |
| Copy module | `frontend/src/lib/strings.ts` |
| Type scale + touch tokens | `frontend/src/routes/layout.css` (`min-h-touch`, `min-h-touch-lg`) |
| Backend entry contract | `EntryOut`, `EntryCreate`, `EntryPatch`, `VisibilityUpdate` — `backend/src/evertold/api/schemas.py` |
| Backend journal contract | `JournalOut` — same file |
| Vitest example | `frontend/src/lib/session.test.ts`, `frontend/src/lib/admin/people.test.ts` |

## Approach

Routing stays pure-function-plus-thin-caller, matching the existing `decideBootRoute` split:
a new `decideLandingRoute(person, journals)` decides where a signed-in person belongs
(Steward → `/admin`, someone who writes a journal → `/home`, anyone else → `/` for now), and
`+layout.svelte` performs the navigation. This keeps the whole decision Vitest-testable with
no DOM.

The XL-text preference is a `localStorage`-backed module exposing a plain getter/setter plus
an `applyTextSize(document)` that toggles a single `data-text-size="xl"` attribute on
`<html>`. One attribute driving one CSS rule beats threading a prop through every component,
and it survives a reload without a server round-trip — important because UX-PRINCIPLES §15
forbids session friction on elder devices.

The shell is a route group `(journaler)`, so Home / Write / My Journal share one layout with
no extra URL segment. The tab bar is `position: fixed` at the bottom with word labels beside
icons (§8), and the layout reserves bottom padding so content never hides behind it.

The Home screen renders the prompt *slot* — a bordered region with placeholder copy — so
phase 6 fills a container that already exists rather than restructuring the screen.

## Implementation Steps

### Step 1 — Journaler copy block
**Model:** haiku — pure copy, fully specified, no logic.

Modify `frontend/src/lib/strings.ts`. Add these blocks inside the exported object, after
`join`. Keep the existing `as const`.

```ts
	journaler: {
		tabHome: 'Home',
		tabWrite: 'Write',
		tabJournal: 'My Journal',
		settings: 'Settings',
		close: 'Close',
		// UX-PRINCIPLES §14. Rendered as a tel: link when a number exists.
		needHelpCall: (steward: string) => `Need help? Call ${steward}`,
		needHelpNoPhone: (steward: string) => `Need help? Ask ${steward}.`,
		signOut: 'Sign out'
	},
	home: {
		// Phase 6 replaces this placeholder with the real question. The slot stays.
		questionHeading: "Today's question",
		questionPlaceholder: 'Your questions will start arriving here soon.',
		write: 'Write something',
		greeting: (name: string) => `Hello, ${name}`
	},
	settings: {
		title: 'Settings',
		textSizeHeading: 'Text size',
		textSizeNormal: 'Normal',
		textSizeLarge: 'Larger',
		textSizeExplain: 'Make every word on every screen bigger.',
		trashHeading: 'Trash',
		trashExplain: 'Anything you remove waits here for 30 days. Nothing is ever lost.',
		trashOpen: 'Open the trash'
	},
```

Also add to the existing `errors` block:

```ts
		loading: 'Loading…',
```

### Step 2 — Typed entry and journal API clients
**Model:** sonnet — a new file modelled directly on the named `admin.ts` pattern, with a test backstop.

Create `frontend/src/lib/api/journals.ts`:

```ts
import { request } from '$lib/api/client';

/** Mirrors `JournalOut` in backend/src/evertold/api/schemas.py. */
export interface Journal {
	id: string;
	journaler_person_id: string;
	title: string;
	default_audience_id: string | null;
	cadence: 'off' | 'daily' | 'every_n_days' | 'weekly';
	cadence_n: number | null;
	timezone: string;
	created_at: string;
}

export function listJournals(fetchFn?: typeof fetch): Promise<Journal[]> {
	return request<Journal[]>('/journals', { fetchFn });
}
```

Create `frontend/src/lib/api/entries.ts`. Mirror `EntryOut` exactly — every field, in the
same order, with `date` and `datetime` typed as ISO `string`:

```ts
import { request } from '$lib/api/client';

export type EntryStatus = 'draft' | 'published';
export type Visibility = 'standing' | 'private' | 'custom';
export type OccurredPrecision = 'exact' | 'year' | 'range' | 'era' | 'unknown';

/** Mirrors `EntryOut` in backend/src/evertold/api/schemas.py. */
export interface Entry {
	id: string;
	journal_id: string;
	title: string | null;
	body: string;
	status: EntryStatus;
	visibility: Visibility;
	occurred_precision: OccurredPrecision;
	occurred_start: string | null;
	occurred_end: string | null;
	era_label: string | null;
	answered_prompt_id: string | null;
	conflict_of_entry_id: string | null;
	created_at: string;
	updated_at: string;
	deleted_at: string | null;
	rev: number;
}

/** Mirrors `EntryCreate`. Every field is optional; the server defaults the rest. */
export interface EntryDraft {
	title?: string | null;
	body?: string;
	visibility?: Visibility;
	occurred_precision?: OccurredPrecision;
	occurred_start?: string | null;
	occurred_end?: string | null;
	era_label?: string | null;
}

/**
 * Mirrors `EntryPatch`. Omitting a key means "leave alone" — the backend uses
 * `exclude_unset`, so never send a key you do not intend to change. `body` and
 * `occurred_precision` reject explicit null server-side.
 */
export type EntryPatchBody = EntryDraft;

export type ListOrder = 'occurred' | 'written';

export function createEntry(journalId: string, draft: EntryDraft): Promise<Entry> {
	return request<Entry>(`/journals/${journalId}/entries`, { method: 'POST', body: draft });
}

export function listEntries(
	journalId: string,
	options: { status?: 'draft' | 'published' | 'trashed'; order?: ListOrder } = {}
): Promise<Entry[]> {
	const params = new URLSearchParams();
	if (options.status) params.set('status', options.status);
	if (options.order) params.set('order', options.order);
	const query = params.toString();
	return request<Entry[]>(`/journals/${journalId}/entries${query ? `?${query}` : ''}`);
}

export function getEntry(entryId: string): Promise<Entry> {
	return request<Entry>(`/entries/${entryId}`);
}

export function patchEntry(entryId: string, patch: EntryPatchBody): Promise<Entry> {
	return request<Entry>(`/entries/${entryId}`, { method: 'PATCH', body: patch });
}

export function publishEntry(entryId: string): Promise<Entry> {
	return request<Entry>(`/entries/${entryId}/publish`, { method: 'POST' });
}

export function setVisibility(
	entryId: string,
	visibility: Visibility,
	targets: { audience_ids?: string[]; person_ids?: string[] } = {}
): Promise<Entry> {
	return request<Entry>(`/entries/${entryId}/visibility`, {
		method: 'PUT',
		body: {
			visibility,
			audience_ids: targets.audience_ids ?? [],
			person_ids: targets.person_ids ?? []
		}
	});
}

export function trashEntry(entryId: string): Promise<Entry> {
	return request<Entry>(`/entries/${entryId}/trash`, { method: 'POST' });
}

export function restoreEntry(entryId: string): Promise<Entry> {
	return request<Entry>(`/entries/${entryId}/restore`, { method: 'POST' });
}
```

### Step 3 — Help contact + `phone` on the auth client
**Model:** haiku — mechanical mirror of a schema added in phase 1.

Modify `frontend/src/lib/api/auth.ts`:

1. Add `phone: string | null;` to the `Person` interface, after `email`.
2. Add:
   ```ts
   /** Mirrors `HelpContactOut` — what the elder-facing help footer renders. */
   export interface HelpContact {
   	steward_name: string;
   	phone: string | null;
   }

   export function fetchMe(fetchFn?: typeof fetch): Promise<Person> {
   	return request<Person>('/auth/me', { fetchFn });
   }

   export function fetchHelpContact(fetchFn?: typeof fetch): Promise<HelpContact> {
   	return request<HelpContact>('/auth/help-contact', { fetchFn });
   }
   ```

### Step 4 — XL-text preference
**Model:** opus — touches `localStorage` and the document, both of which fail silently when wrong.

Create `frontend/src/lib/journaler/prefs.ts`:

```ts
/**
 * The XL text toggle (UX-PRINCIPLES §1). Persisted locally, never server-side: it is a
 * property of the device someone reads on, and an elder must never wait on a network round
 * trip to make words bigger.
 */
export type TextSize = 'normal' | 'xl';

const STORAGE_KEY = 'evertold.textSize';

/**
 * Storage can throw outright — Safari private mode, and any browser with site data blocked.
 * A thrown preference must never take the app down, so every access is guarded and the
 * failure degrades to the default.
 */
function safeStorage(): Storage | null {
	try {
		return typeof localStorage === 'undefined' ? null : localStorage;
	} catch {
		return null;
	}
}

export function readTextSize(): TextSize {
	try {
		return safeStorage()?.getItem(STORAGE_KEY) === 'xl' ? 'xl' : 'normal';
	} catch {
		return 'normal';
	}
}

export function writeTextSize(size: TextSize): void {
	try {
		safeStorage()?.setItem(STORAGE_KEY, size);
	} catch {
		// A preference that cannot be remembered is still worth applying for this session.
	}
}

/**
 * Drive the whole scale from one attribute on <html>, so no component needs to know the
 * preference exists. `normal` removes the attribute rather than setting a value — that keeps
 * the default path free of any override.
 */
export function applyTextSize(size: TextSize, root: HTMLElement): void {
	if (size === 'xl') root.setAttribute('data-text-size', 'xl');
	else root.removeAttribute('data-text-size');
}
```

Create `frontend/src/lib/journaler/prefs.test.ts` covering the cases in the Tests table.

### Step 5 — XL text CSS
**Model:** haiku — a fully specified CSS block.

Modify `frontend/src/routes/layout.css`. Append inside `@layer base`:

```css
	/* XL text toggle (UX-PRINCIPLES §1): one attribute rescales everything, because the
	   type scale is defined in rem and the root font size is what moves. Percentages, not
	   pixels, so OS-level font scaling still compounds on top — never lock font size. */
	html[data-text-size='xl'] {
		font-size: 125%;
	}
```

### Step 6 — Journaler landing route
**Model:** opus — routing decision that gates who sees which app; a wrong branch strands a user.

Modify `frontend/src/lib/session.ts`:

```ts
import type { AuthStatus, Person } from '$lib/api/auth';
import type { Journal } from '$lib/api/journals';

export type LandingRoute = '/admin' | '/home' | '/';

/**
 * Where a signed-in person belongs. Pure, like `decideBootRoute` — `+layout.svelte` does the
 * navigating.
 *
 * A Steward goes to admin even if they also write a journal: administering is why they
 * signed in, and they reach their own journal from there. Someone who writes a journal gets
 * the Journaler shell. Everyone else — a Viewer, whose screens land in phase 8 — stays on
 * the root page rather than being bounced somewhere that does not exist yet.
 */
export function decideLandingRoute(person: Person, journals: Journal[]): LandingRoute {
	if (person.is_steward) return '/admin';
	if (journals.some((journal) => journal.journaler_person_id === person.id)) return '/home';
	return '/';
}
```

Keep `decideBootRoute` exactly as it is; add the new export beside it. Extend
`frontend/src/lib/session.test.ts` with the landing cases from the Tests table.

Then modify `frontend/src/routes/+layout.svelte`: after the existing redirect resolves and
when `status.signed_in` is true and the current pathname is `/`, fetch `fetchMe()` and
`listJournals()` in parallel and `goto(resolve(decideLandingRoute(person, journals)))` unless
that route is already `/`. Guard it with the existing `checked` flag so it still runs once per
load. A failure here must set `failed = true` exactly like the existing catch — never leave
the user on a blank screen.

### Step 7 — The `(journaler)` shell
**Model:** opus — the layout every elder-facing screen inherits; §4/§8/§14 compliance lives here.

Create `frontend/src/routes/(journaler)/+layout.svelte`.

Requirements, each traceable to `docs/UX-PRINCIPLES.md`:

- `<svelte:head>` sets `<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">` only if not already in `src/app.html` — check first.
- Applies the stored text size on mount: `applyTextSize(readTextSize(), document.documentElement)`.
- `<main>` wraps `{@render children()}` with `class="mx-auto w-full max-w-2xl px-4 pb-40"` —
  the bottom padding clears the fixed tab bar plus the footer.
- The help footer, above the tab bar, fetching `fetchHelpContact()` once on mount:
  - with a phone: `<a href={`tel:${phone}`} class="min-h-touch ...">{strings.journaler.needHelpCall(steward_name)}</a>`
  - without: plain text `strings.journaler.needHelpNoPhone(steward_name)`
  - on fetch failure: render nothing rather than an error — a missing footer must never block writing.
  - `data-testid="help-footer"`.
- A fixed bottom `<nav aria-label={strings.journaler.tabHome ? 'Main' : 'Main'}>` — use a
  literal `aria-label="Main"` — containing three `<a>` tabs to `/home`, `/write`, `/journal`.
  Each tab: `min-h-touch-lg`, `flex-1`, an icon plus a **word label** (§8 forbids icons
  alone), `aria-current="page"` when `page.url.pathname` matches, and
  `data-testid="tab-home" | "tab-write" | "tab-journal"`.
  Use inline SVG icons with `aria-hidden="true"` — no CDN or icon-font assets (self-hosted only).
- A settings button in a small top bar (`data-testid="settings-open"`, `min-h-touch`) that
  opens `SettingsSheet`.

Create `frontend/src/lib/components/SettingsSheet.svelte`:
- Props: `open: boolean`, `onclose: () => void`.
- Rendered as a `<dialog>` or a `role="dialog" aria-modal="true" aria-labelledby` panel with a
  visible heading (`strings.settings.title`) and a `min-h-touch` close button.
- Text-size section: two radio inputs (Normal / Larger) with real `<label>`s — radios, not a
  switch, because the current state must be readable at a glance. On change, call
  `writeTextSize` and `applyTextSize` immediately (autosave everywhere — no Save button).
- Trash section: heading, explanation, and a link to `/journal?view=trash`. Phase 4 builds
  that view; this phase renders the link. `data-testid="settings-trash-link"`.
- Sign out button calling `logout()` then `goto(resolve('/login'))`.
- Focus moves into the dialog on open and returns to the trigger on close; `Escape` closes it.
- `data-testid="settings-sheet"`.

### Step 8 — Home screen
**Model:** sonnet — a well-specified single screen with no branching logic.

Create `frontend/src/routes/(journaler)/home/+page.svelte`:

- Loads the signed-in person via `fetchMe()` for the greeting; while loading, show
  `strings.errors.loading` — never a blank screen.
- `<h1>` = `strings.home.greeting(person.display_name)`.
- The **prompt slot**: a `<section data-testid="question-slot">` with an `<h2>` of
  `strings.home.questionHeading` and, for now, a paragraph of
  `strings.home.questionPlaceholder`. Phase 6 replaces the paragraph's contents; the section,
  its heading, and its testid stay.
- **One primary action** (§7): a single full-width link to `/write` styled as the primary
  button — `min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white` matching the
  existing button in `src/routes/+page.svelte` — reading `strings.home.write`, with
  `data-testid="home-write"`. Nothing else on the screen competes with it.

## Tests

Vitest units. Fixture style follows `frontend/src/lib/session.test.ts`.

| Test name | Setup | Expected result |
|---|---|---|
| `readTextSize defaults to normal` | Empty `localStorage` | `'normal'` |
| `readTextSize returns xl when stored` | `localStorage` holds `evertold.textSize = 'xl'` | `'xl'` |
| `readTextSize survives a throwing storage` | `localStorage.getItem` stubbed to throw | `'normal'`, no exception |
| `writeTextSize survives a throwing storage` | `setItem` stubbed to throw | No exception thrown |
| `applyTextSize sets the attribute for xl` | Fresh element, `applyTextSize('xl', el)` | `el.getAttribute('data-text-size') === 'xl'` |
| `applyTextSize removes the attribute for normal` | Element already `data-text-size="xl"` | Attribute absent, not `"normal"` |
| `decideLandingRoute sends a Steward to admin` | `is_steward: true`, no journals | `'/admin'` |
| `decideLandingRoute sends a Steward to admin even when they write` | `is_steward: true` + a journal they own | `'/admin'` |
| `decideLandingRoute sends a Journaler home` | `is_steward: false`, one journal with matching `journaler_person_id` | `'/home'` |
| `decideLandingRoute leaves a Viewer at root` | `is_steward: false`, a journal owned by someone else | `'/'` |
| `decideLandingRoute leaves a person with no journals at root` | `is_steward: false`, `[]` | `'/'` |
| `listEntries builds the written-order query` | `listEntries('j1', { order: 'written' })` with a stubbed `request` | Path is `/journals/j1/entries?order=written` |
| `listEntries omits the query when no options` | `listEntries('j1')` | Path is `/journals/j1/entries` with no `?` |
| `setVisibility always sends both target arrays` | `setVisibility('e1', 'private')` | Body is `{visibility:'private', audience_ids:[], person_ids:[]}` |

## Verification

```bash
cd frontend
npm run test
npm run check
npm run lint
npm run build
```

Manual smoke (`npm run dev`, phone viewport): sign in as the Steward, create a Journaler, open
the claim link in a private window. You should land on `/home` with three word-labelled bottom
tabs, one big "Write something" action, and the help footer. Open Settings, switch to Larger,
reload — the larger text persists and every tab target stays ≥48px.
