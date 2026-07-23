# Plan: Accounts & claim links — Phase 3: SPA auth shell & claim pages

## Phase Context

Phase 3 of 5. Phases 1–2 built the entire account system over HTTP: bootstrap, login,
sliding sessions, single-use claim links with QR, and the Steward admin API.

This phase adds the first real UI — a typed API client, a boot gate that routes an arriving
browser to the right screen, and three pages: `/setup` (first-run wizard), `/login` (Steward
only), and `/join` (the elder-facing claim landing, covering both roles and the unusable-link
state). The Steward admin *screens* are phases 4–5.

Run this after `accounts-claim-links-phase-02.md` is complete and all its tests pass.
Stack decisions live in `plans/accounts-claim-links/strategy-accounts-claim-links.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

`docs/UX-PRINCIPLES.md` calls the post-claim experience the make-or-break moment: an
80-year-old taps a link in a text message and must land inside their journal with no account
ceremony at all. This phase is that moment, plus the two screens the Steward needs to get in.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Copy (all of it) | `frontend/src/lib/strings.ts` — tests assert against `strings.*`; a hardcoded string is a rule violation |
| Pure-logic vs I/O split to mirror | `frontend/src/lib/health.ts` (`describeHealth` pure, `fetchHealth` with injectable `fetchFn`) |
| Layout + Tailwind entry | `frontend/src/routes/+layout.svelte`, `frontend/src/routes/layout.css` (UX tokens live here as `@theme` vars — **not** `src/app.css`) |
| Touch-target utility already in use | `min-h-touch-lg` (see `frontend/src/routes/+page.svelte`) |
| SPA routing constraints | `frontend/src/routes/+layout.ts` — `ssr = false`, `prerender = false` are load-bearing |
| Runes mode | Forced project-wide in `frontend/vite.config.ts`; use `$state`/`$effect`/`$props`, never stores or `$:` |
| Unit test pattern | `frontend/src/lib/health.test.ts` (Vitest, no DOM) |

## Approach

The client is split the way `health.ts` is: `lib/api/*.ts` does I/O with an injectable
`fetchFn`, and `lib/session.ts` holds the pure routing decision (`decideBootRoute`) so it is
unit-testable with no DOM and no network. `+layout.svelte` calls `/api/auth/status` once at
boot and redirects accordingly — not signed in and not set up → `/setup`; not signed in and
set up → `/login`, unless the current route is `/join`, which is always allowed through.

`/join` reads the token from `location.hash`, immediately `history.replaceState`s it away so
it never survives in browser history, then POSTs it. Everything after that is a greeting: no
form, no button to continue for a Journaler beyond one large "Start writing" primary action
(UX-PRINCIPLES §7, §16). Viewers get one optional, skippable email field.

Rejected: a SvelteKit `load` guard (with `ssr = false` these run client-side anyway and split
the logic across two files) and storing auth state in `localStorage` (the cookie is the state;
a second copy can only go stale).

## Implementation Steps

### Step 1 — `frontend/src/lib/api/client.ts` (new)
**Model:** sonnet — a new file modeled directly on the `fetchHealth` pattern, with a test backstop.

```ts
/** Thrown for any non-2xx response. `detail` is the backend's plain-language copy. */
export class ApiError extends Error {
	constructor(
		readonly status: number,
		readonly detail: string,
		readonly body: unknown = null
	) {
		super(detail);
	}
}

export interface RequestOptions {
	method?: 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE';
	body?: unknown;
	fetchFn?: typeof fetch;
}

/** Calls `/api{path}`. Cookies ride along same-origin, which is the whole auth story. */
export async function request<T>(path: string, options: RequestOptions = {}): Promise<T>;
```

Rules:

- `credentials: 'same-origin'`, `headers: { 'content-type': 'application/json' }` only when a
  body is present.
- Non-2xx: parse the JSON body if possible and throw `ApiError(status, body.detail ?? fallback,
  body)`. The fallback is `strings.errors.generic`. Never surface a raw status code to a user.
- 204: resolve to `undefined as T` without attempting to parse.
- A network-level failure (fetch rejects) becomes `ApiError(0, strings.errors.offline)` so
  callers have exactly one error type to handle — offline is a status, never a dialog
  (UX-PRINCIPLES §13).

### Step 2 — `frontend/src/lib/api/auth.ts` (new)
**Model:** sonnet — thin, fully specified wrappers over Step 1 with a named test.

Mirror the backend schemas exactly, and say so in a comment on each interface, as
`health.ts` does:

```ts
/** Mirrors `AuthStatusOut` in backend/src/evertold/api/schemas.py. */
export interface AuthStatus {
	setup_complete: boolean;
	signed_in: boolean;
}

/** Mirrors `PersonOut`. */
export interface Person {
	id: string;
	display_name: string;
	is_steward: boolean;
	email: string | null;
}

/** Mirrors `ClaimOut`. */
export interface ClaimResult {
	role: 'journaler' | 'viewer';
	person_name: string;
	journal_title: string;
	journaler_name: string | null;
	steward_name: string;
}

export function fetchAuthStatus(fetchFn?: typeof fetch): Promise<AuthStatus>;
export function bootstrap(input: { display_name: string; password: string; email?: string }): Promise<Person>;
export function login(input: { display_name: string; password: string }): Promise<Person>;
export function logout(): Promise<void>;
export function claim(token: string): Promise<ClaimResult>;
export function saveMyEmail(email: string): Promise<Person>;   // PATCH /api/auth/me
```

`saveMyEmail` needs a small addition to `backend/src/evertold/api/auth.py`:
`PATCH /api/auth/me` accepting `{email: str | null}`, `CurrentPersonDep`, returning
`PersonOut`. That is the Viewer's optional email capture; it exists nowhere else.

### Step 3 — `frontend/src/lib/session.ts` (new)
**Model:** sonnet — pure logic, directly unit-tested, no DOM.

```ts
export type BootRoute = { kind: 'stay' } | { kind: 'redirect'; to: '/setup' | '/login' };

/** Where an arriving browser belongs, given the server's auth status and the URL it asked
 *  for. Pure on purpose: `+layout.svelte` does the navigation, this decides it. */
export function decideBootRoute(status: AuthStatus, pathname: string): BootRoute;
```

Rules, in order:

1. `pathname` starts with `/join` → `{ kind: 'stay' }`, always. A claim link must work on a
   fresh instance, on a set-up instance, and for someone already signed in.
2. `status.signed_in` → `stay`.
3. `!status.setup_complete` → redirect `/setup`.
4. otherwise → redirect `/login`, unless `pathname` already is `/login` → `stay`.
5. On `/setup` with `setup_complete === true` and not signed in → redirect `/login`.

### Step 4 — Copy in `frontend/src/lib/strings.ts`
**Model:** haiku — bulk, fully specified, mechanical; a missing key fails `svelte-check`.

Add alongside the existing `health` block. Language is warm and plain, never jargon
(UX-PRINCIPLES §9 — "your family can read this", not "shared with audience"):

```ts
	errors: {
		generic: 'Something went wrong. Please try again in a moment.',
		offline: "We can't reach Evertold right now. Please check your connection.",
		needHelp: (steward: string) => `Need help? Ask ${steward}.`
	},
	setup: {
		title: 'Welcome to Evertold',
		intro: "Let's set up your family's journal. You'll be the helper who looks after it.",
		nameLabel: 'Your name',
		passwordLabel: 'Choose a password',
		passwordHint: 'At least 12 characters. Write it down somewhere safe.',
		emailLabel: 'Your email (optional)',
		submit: 'Create my account',
		working: 'Setting things up…'
	},
	login: {
		title: 'Welcome back',
		nameLabel: 'Your name',
		passwordLabel: 'Your password',
		submit: 'Sign in',
		working: 'Signing in…',
		failed: "That name and password don't match."
	},
	join: {
		working: 'Opening your journal…',
		journalerGreeting: (name: string) => `Hi ${name} — this is your journal now.`,
		journalerBody: 'Everything you write here is yours. We saved you a place to start.',
		journalerAction: 'Start writing',
		viewerGreeting: (journaler: string) => `You're in — you're viewing ${journaler}'s journal.`,
		viewerBody: 'You can read what gets shared with you, and ask questions back.',
		viewerAction: 'Go to the journal',
		emailPrompt: "Want us to let you know when there's something new?",
		emailLabel: 'Your email (optional)',
		emailSave: 'Save my email',
		emailSkip: 'Not right now',
		unusableTitle: 'This link has already been used',
		unusableBody: (steward: string) =>
			`Links work once, and they expire after two weeks. Ask ${steward} to send you a new one — it only takes a moment.`,
		missingToken: 'This link looks incomplete. Ask for a new one.'
	}
```

### Step 5 — Boot gate in `frontend/src/routes/+layout.svelte`
**Model:** opus — a wrong gate here locks the family out of their own instance.

```svelte
<script lang="ts">
	import './layout.css';
	import favicon from '$lib/assets/favicon.svg';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { fetchAuthStatus } from '$lib/api/auth';
	import { decideBootRoute } from '$lib/session';
	import { strings } from '$lib/strings';

	let { children } = $props();
	let ready = $state(false);
	let failed = $state(false);

	$effect(() => {
		fetchAuthStatus()
			.then((status) => {
				const route = decideBootRoute(status, page.url.pathname);
				if (route.kind === 'redirect') return goto(route.to, { replaceState: true });
			})
			.then(() => (ready = true))
			.catch(() => (failed = true));
	});
</script>
```

Render `{@render children()}` only when `ready`; show nothing (or a bare, non-spinning
placeholder — `prefers-reduced-motion` is respected, animations stay decorative) while it
resolves, and `strings.errors.offline` when `failed`. Run the effect **once**: guard on a
`checked` flag so a `goto` that changes `page.url` does not re-enter it.

### Step 6 — `frontend/src/routes/setup/+page.svelte` and `login/+page.svelte` (new)
**Model:** sonnet — two straightforward forms modeled on the existing `+page.svelte`, e2e-covered.

Both: a single `<form>` with `<label>`s bound to inputs (UX-PRINCIPLES §20 — labels on every
input), one full-width primary button ≥56px (`min-h-touch-lg w-full`), base text ≥18px,
inline error text below the form, and a `data-testid` on every element the e2e specs touch
(`setup-name`, `setup-password`, `setup-submit`, `login-name`, `login-password`,
`login-submit`, `auth-error`).

`/setup`: on success `goto('/admin', { replaceState: true })`. Client-side password check for
`length >= 12` before submitting, with `strings.setup.passwordHint` shown as help text at all
times, not only on error.

`/login`: on success `goto('/admin', { replaceState: true })`. On `ApiError` render
`strings.login.failed` for 401 and `error.detail` otherwise. Disable the submit button while
in flight and swap its label to `strings.login.working`.

Neither page may have an unsaved-changes guard of any kind (UX-PRINCIPLES §11).

### Step 7 — `frontend/src/routes/join/+page.svelte` (new)
**Model:** opus — the make-or-break elder screen and the token-handling boundary.

```svelte
<script lang="ts">
	let phase = $state<'working' | 'journaler' | 'viewer' | 'unusable' | 'missing'>('working');
	let result = $state<ClaimResult | null>(null);
	let stewardName = $state('the person who set this up');

	$effect(() => {
		const token = location.hash.startsWith('#') ? location.hash.slice(1) : '';
		// Drop the token from the URL and from history before anything else can read it:
		// a shared screenshot or a back-button press must not resurrect a live credential.
		history.replaceState(null, '', location.pathname);
		if (!token) { phase = 'missing'; return; }
		claim(token)
			.then((r) => { result = r; stewardName = r.steward_name; phase = r.role; })
			.catch((e) => {
				if (e instanceof ApiError && e.status === 400) {
					stewardName = (e.body as { steward_name?: string })?.steward_name ?? stewardName;
					phase = 'unusable';
				} else { phase = 'unusable'; }
			});
	});
</script>
```

Render per phase:

- **`working`** — `strings.join.working`, nothing else. This is sub-second on a LAN.
- **`journaler`** — `<h1>` with `strings.join.journalerGreeting(result.person_name)`, one line
  of body copy, and one full-width primary button → `goto('/')`. Nothing else on the screen:
  one primary action per screen (§7), ≤2 screens before writing (§16).
- **`viewer`** — greeting from `journaler_name`, body copy, the optional email field with
  **two equally prominent** choices (`emailSave` / `emailSkip`), both ≥48px, both leading to
  `goto('/')`. Skipping must be exactly as easy as saving — email is never required.
- **`unusable`** — `strings.join.unusableTitle` + `strings.join.unusableBody(stewardName)`.
  No retry button (there is nothing to retry), no error styling that reads as blame. This is
  the kind explanation page the requirements call for.
- **`missing`** — `strings.join.missingToken`, same warm treatment.

Every phase renders `strings.errors.needHelp(stewardName)` in the footer (§14).

`data-testid`s: `join-working`, `join-greeting`, `join-action`, `join-email`, `join-email-save`,
`join-email-skip`, `join-unusable`.

## Tests

Vitest units in `frontend/src/lib/session.test.ts` and `frontend/src/lib/api/client.test.ts`,
alongside the existing `frontend/src/lib/health.test.ts`. `.svelte` components stay untested
at unit level (no jsdom in this project — `docs/plan-notes.md`); their behaviour is pinned by
the Playwright specs in phase 5.

| Test name | Setup | Expected result |
|---|---|---|
| `decideBootRoute keeps /join on a fresh instance` | `{setup_complete: false, signed_in: false}`, `/join` | `{kind: 'stay'}` |
| `decideBootRoute keeps /join when already signed in` | `{true, true}`, `/join` | `{kind: 'stay'}` |
| `decideBootRoute sends a fresh instance to setup` | `{false, false}`, `/` | redirect `/setup` |
| `decideBootRoute sends a set-up instance to login` | `{true, false}`, `/` | redirect `/login` |
| `decideBootRoute leaves a signed-in person alone` | `{true, true}`, `/admin` | `{kind: 'stay'}` |
| `decideBootRoute does not loop on /login` | `{true, false}`, `/login` | `{kind: 'stay'}` |
| `decideBootRoute redirects away from a stale /setup` | `{true, false}`, `/setup` | redirect `/login` |
| `request throws ApiError carrying the backend detail` | Stub `fetchFn` → 400 `{detail: 'nope'}` | `ApiError` with `status 400`, `detail 'nope'` |
| `request turns a rejected fetch into an offline ApiError` | `fetchFn` rejects | `ApiError` with `status 0` and `strings.errors.offline` |
| `request resolves 204 without parsing` | Stub → 204, no body | Resolves; no JSON parse error |
| `request falls back to generic copy when the body has no detail` | 500, empty body | `detail === strings.errors.generic` |

## Verification

```
just test-web
just lint-web
```

or directly:

```
cd frontend && npm run test:unit -- --run
cd frontend && npm run lint && npm run check
```

Never hand-fix Prettier/ESLint formatting — run `just fix-web`.

Manual smoke against the real backend (this is where the elder experience is actually judged):

```
rm -rf backend/data && just migrate
just serve-prod      # builds the SPA and serves it from FastAPI on :8000
```

1. Open `http://localhost:8000` → lands on `/setup`. Create the Steward.
2. Use the phase-2 curl recipe (or the admin API directly) to create Grandma and get her
   claim URL.
3. Paste that URL into a **private window** → "Hi Grandma — this is your journal now."
4. Check the address bar: the fragment is gone. Press Back: no live token reappears.
5. Reload the claim URL in a second private window → the kind "already used" page naming the
   Steward.
6. Shrink to an iPhone viewport and confirm the primary button is full-width and comfortably
   past 56px tall.
