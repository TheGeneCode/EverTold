## Notes for future plans (from Phase 1)

- **`reset_password_url` builds `/reset-password#{token}`** — the frontend route in this phase
  must be named exactly `/reset-password` (not `/reset` or `/password-reset`) to match the mail
  template's link. Verified live in `backend/src/evertold/auth/links.py`.
- **`POST /auth/reset` returns `PersonOut` on success, same shape as `claim()`/`login()`** — the
  SPA can reuse whatever post-sign-in redirect logic already exists for those, no new response
  handling needed.
- **Every `/auth/reset` failure is a generic `400` with body `{"detail": "That link can't be
  used."}`** — no structured error code to branch on. If the reset page wants distinct copy for
  "token already used" vs "wrong purpose" vs anything else, that distinction does not exist
  server-side by design (non-enumeration) — don't build UI that assumes it does.
- **`POST /auth/forgot` always returns `202` with an empty body `{}`**, regardless of whether the
  name matched — the frontend must show one static confirmation message unconditionally, never
  branch UI on the response. It also always show the docker-exec fallback text on the same
  screen (per the strategy doc), not conditionally.
- **Rate limiting is separate per route** (`"forgot"`/`"reset"` buckets, `429` on either) — handle
  `429` on both new routes.

# Plan: Steward password reset — Phase 2 (frontend)

## Phase Context

Phase 2 of 2. Phase 1 shipped `POST /api/auth/forgot` and `POST /api/auth/reset`. This phase
builds the two SPA routes that call them and wires a "Forgot password?" entry point into
`/login`. Run after `steward-password-reset-phase-01.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan` — it resumes from its
checkpoint.

See `strategy-steward-password-reset.md` for the design rationale. This file stands alone for
implementation.

## Context

`/login` is the only screen a Steward ever sees a password field on. This phase adds "Forgot
password?" there, leading to `/forgot-password` (type your name, always get the same
non-committal confirmation, and always see the `docker exec` fallback spelled out — Phase 1's
`POST /auth/forgot` never reveals whether the name matched), and `/reset-password` (opened from
the emailed link; redeems the token and signs the Steward in directly, mirroring `/join`'s
claim flow).

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Existing auth API client to extend | `frontend/src/lib/api/auth.ts` |
| Token-in-fragment pattern (`location.hash`, scrub via `history.replaceState` before anything else reads it, then redeem) | `frontend/src/routes/join/+page.svelte` (`$effect` block, lines 16-45) |
| Password input with show/hide toggle | `frontend/src/lib/components/PasswordField.svelte` (`autocomplete="new-password"` is the variant `/setup` already uses) |
| Post-auth sign-in hand-off (`adoptIdentity`, then land on a role-appropriate route) | `frontend/src/routes/login/+page.svelte` (`submit()`, lines 18-61) |
| Central copy module | `frontend/src/lib/strings.ts` |
| Existing endpoint-response shapes this phase's client functions mirror | `ForgotPasswordOut` / `ResetPasswordIn` in `backend/src/evertold/api/schemas/auth.py` (Phase 1) |
| The `request()` helper and `ApiError` | `frontend/src/lib/api/client.ts` (already used by every function in `auth.ts`) |

## Approach

Two new SvelteKit routes, each a single `+page.svelte` with no server file — exactly how
`/login` and `/join` are built (client-only, calling the JSON API via `$lib/api`). Both are
public routes reached with no session, so neither needs `lib/shell/guard.ts` (which only runs
inside the authenticated `admin`/`(journaler)`/`(viewer)` layouts) — `/login` and `/join` already
establish that unauthenticated top-level routes need no guard wiring.

`/forgot-password` is intentionally simple: one name field, one submit, one always-visible
confirmation state that never branches on what the server actually did (Phase 1's non-enumeration
guarantee only holds end-to-end if the UI doesn't add a branch the API doesn't have). The
docker-exec fallback note is static copy on the same screen, not conditional.

`/reset-password` mirrors `/join`'s structure closely: an `$effect` that reads and scrubs
`location.hash` on mount, then calls the API, with a small state machine
(`'working' | 'form' | 'done' | 'missing' | 'unusable'`) — simpler than `/join`'s because there
is no role branching, just "show the password form" → "submit" → "done, redirect." A missing
token and a rejected token both render the same unusable message (Phase 1's `_RESET_UNUSABLE`
covers "used/expired/unknown/wrong-purpose/ineligible" as one case; the frontend adds no
distinctions of its own).

## Implementation Steps

**Model profile:** 0 opus · 5 sonnet · 1 haiku

### Step 1 — API client functions
**Model:** sonnet — mirrors existing functions in the same file exactly

`C:\Users\localuser\dev\evertold\frontend\src\lib\api\auth.ts` — after `saveMyEmail` (line 63),
add:
```typescript
export function forgotPassword(display_name: string): Promise<void> {
	return request<void>('/auth/forgot', { method: 'POST', body: { display_name } });
}

export function resetPassword(input: { token: string; password: string }): Promise<Person> {
	return request<Person>('/auth/reset', { method: 'POST', body: input });
}
```
(`ForgotPasswordOut` has no fields worth a TypeScript interface — `Promise<void>` matches how
`logout()` above already treats a body-less success. `resetPassword` returns `Person`, the same
interface `login()` and `claim()` already return, since `POST /auth/reset` responds with
`PersonOut`.)

### Step 2 — Strings
**Model:** sonnet — copy additions following the existing block shapes in the same file

`C:\Users\localuser\dev\evertold\frontend\src\lib\strings.ts`:

1. In `titles` (after `join: 'Your invitation — Evertold',` around line 13), add:
   ```typescript
   forgotPassword: 'Reset your password — Evertold',
   resetPassword: 'Choose a new password — Evertold',
   ```

2. In the `login` block (lines 72-79), add a link label:
   ```typescript
   login: {
       title: 'Welcome back',
       nameLabel: 'Your name',
       passwordLabel: 'Your password',
       submit: 'Sign in',
       working: 'Signing in…',
       failed: "That name and password don't match.",
       forgotLink: 'Forgot your password?'
   },
   ```

3. After the `login` block, add two new top-level blocks:
   ```typescript
   forgotPassword: {
       title: 'Reset your password',
       intro: "Type the name you sign in with. If it belongs to a helper account with an email on file, we'll send a link to set a new password.",
       nameLabel: 'Your name',
       submit: 'Send reset link',
       working: 'Sending…',
       confirmationTitle: "We've sent it, if we can",
       confirmationBody:
           "If that name belongs to a helper account with an email on file, a reset link is on its way. It works once, so open it on the device you'll use.",
       noEmailTitle: "No email on file, or can't get email right now?",
       noEmailBody:
           "Ask whoever manages this Evertold to run the password reset command from the server — it's in the README under Auth.",
       backToLogin: 'Back to sign in'
   },
   resetPassword: {
       title: 'Choose a new password',
       passwordLabel: 'New password',
       passwordHint: 'At least 12 characters.',
       submit: 'Set my password',
       working: 'Setting your password…',
       missingToken: "This link is missing its key — it won't work pasted in by hand.",
       unusableTitle: "That link can't be used",
       unusableBody:
           "It may have already been used, or it's expired. Ask for a new one from the sign-in page, or — if email isn't reaching you — ask whoever manages this Evertold to run the password reset command from the server.",
       requestNewLink: 'Request a new link'
   },
   ```

Run `cd frontend && npm run test -- strings.copy.test.ts strings.hardcoded.test.ts` after this
step and after Steps 4-5 to confirm no other rule in those two test files is violated (e.g.
duplicate-string or unused-key checks, if either file enforces one — inspect them if a failure
is unclear).

### Step 3 — "Forgot password?" link on `/login`
**Model:** sonnet — one small, well-specified addition to an existing file

`C:\Users\localuser\dev\evertold\frontend\src\routes\login\+page.svelte` — add the import
`import { resolve } from '$app/paths';` is already present (line 3); add a link after the
closing `</form>` (after line 101), before `</main>`:
```svelte
<a
	class="text-center text-neutral-700 underline"
	href={resolve('/forgot-password')}
	data-testid="login-forgot-link"
>
	{strings.login.forgotLink}
</a>
```

### Step 4 — `/forgot-password` route
**Model:** sonnet — new file modeled closely on `/login`'s form-submit shape, with a
deliberately simpler (non-branching) result state

New file `C:\Users\localuser\dev\evertold\frontend\src\routes\forgot-password\+page.svelte`:

```svelte
<script lang="ts">
	import { resolve } from '$app/paths';
	import { forgotPassword } from '$lib/api/auth';
	import { strings } from '$lib/strings';

	let displayName = $state('');
	let working = $state(false);
	let submitted = $state(false);

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		working = true;
		try {
			await forgotPassword(displayName);
		} catch {
			// Same non-enumeration guarantee holds on failure too: a network error and a
			// rejected request both still show the one confirmation screen. There is nothing
			// this form can safely tell the caller apart from "we tried."
		} finally {
			working = false;
			submitted = true;
		}
	}
</script>

<svelte:head><title>{strings.titles.forgotPassword}</title></svelte:head>

<main class="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-6 p-6">
	{#if !submitted}
		<h1 class="text-2xl font-semibold">{strings.forgotPassword.title}</h1>
		<p>{strings.forgotPassword.intro}</p>

		<form class="flex flex-col gap-5" onsubmit={submit}>
			<label class="flex flex-col gap-2">
				<span>{strings.forgotPassword.nameLabel}</span>
				<input
					class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg"
					type="text"
					autocomplete="username"
					bind:value={displayName}
					data-testid="forgot-name"
					required
				/>
			</label>

			<button
				class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
				type="submit"
				disabled={working}
				data-testid="forgot-submit"
			>
				{working ? strings.forgotPassword.working : strings.forgotPassword.submit}
			</button>
		</form>
	{:else}
		<h1 class="text-2xl font-semibold" data-testid="forgot-confirmation">
			{strings.forgotPassword.confirmationTitle}
		</h1>
		<p>{strings.forgotPassword.confirmationBody}</p>
	{/if}

	<section class="text-neutral-700">
		<p>{strings.forgotPassword.noEmailTitle}</p>
		<p>{strings.forgotPassword.noEmailBody}</p>
	</section>

	<a class="text-center underline" href={resolve('/login')} data-testid="forgot-back-to-login">
		{strings.forgotPassword.backToLogin}
	</a>
</main>
```

Note the `noEmailTitle`/`noEmailBody` section renders **unconditionally**, on both the form and
confirmation states — that is what satisfies Phase 1's "say so plainly" requirement without the
frontend adding an enumeration channel the backend deliberately doesn't have.

### Step 5 — `/reset-password` route
**Model:** sonnet — new file modeled directly on `/join`'s token-in-fragment `$effect` pattern
(named analogous file, per the tiering guide's sonnet-default case)

New file `C:\Users\localuser\dev\evertold\frontend\src\routes\reset-password\+page.svelte`:

```svelte
<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { ApiError } from '$lib/api/client';
	import { resetPassword } from '$lib/api/auth';
	import { strings } from '$lib/strings';
	import { db } from '$lib/sync/db';
	import { adoptIdentity } from '$lib/sync/session';
	import PasswordField from '$lib/components/PasswordField.svelte';

	type Phase = 'working' | 'form' | 'done' | 'missing' | 'unusable';

	let phase = $state<Phase>('working');
	let token = $state('');
	let password = $state('');
	let submitting = $state(false);
	let error = $state('');
	let started = false;

	$effect(() => {
		if (started) return;
		started = true;

		const raw = location.hash.startsWith('#') ? location.hash.slice(1) : '';
		// Drop the token from the URL and from history before anything else can read it — the
		// same rule `/join` follows: a shared screenshot or a back-button press must not
		// resurrect a live credential.
		history.replaceState(null, '', location.pathname);

		if (!raw) {
			phase = 'missing';
			return;
		}
		token = raw;
		phase = 'form';
	});

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		submitting = true;
		error = '';
		try {
			const person = await resetPassword({ token, password });
			// Same hand-off `/login` performs: adopt the identity before the sync engine takes
			// its first pull under the new person.
			await adoptIdentity(db, person.id);
			phase = 'done';
			await goto(resolve('/admin'), { replaceState: true });
		} catch (caught) {
			// Unknown, used, expired, wrong-purpose, and no-longer-eligible are one outcome on
			// the backend (`_RESET_UNUSABLE`) — this screen adds no distinctions of its own.
			if (caught instanceof ApiError && caught.status === 400) {
				phase = 'unusable';
			} else {
				error = strings.errors.generic;
			}
		} finally {
			submitting = false;
		}
	}
</script>

<svelte:head><title>{strings.titles.resetPassword}</title></svelte:head>

<main class="mx-auto flex min-h-screen max-w-xl flex-col justify-center gap-6 p-6">
	{#if phase === 'working'}
		<p data-testid="reset-working">{strings.errors.loading}</p>
	{:else if phase === 'form'}
		<h1 class="text-2xl font-semibold">{strings.resetPassword.title}</h1>

		<form class="flex flex-col gap-5" onsubmit={submit}>
			<PasswordField
				label={strings.resetPassword.passwordLabel}
				bind:value={password}
				autocomplete="new-password"
				testid="reset-password"
				hint={strings.resetPassword.passwordHint}
			/>

			{#if error}
				<p data-testid="reset-error">{error}</p>
			{/if}

			<button
				class="min-h-touch-lg w-full rounded-xl bg-neutral-800 text-lg text-white disabled:opacity-60"
				type="submit"
				disabled={submitting}
				data-testid="reset-submit"
			>
				{submitting ? strings.resetPassword.working : strings.resetPassword.submit}
			</button>
		</form>
	{:else if phase === 'missing'}
		<h1 class="text-2xl font-semibold" data-testid="reset-unusable">
			{strings.resetPassword.missingToken}
		</h1>
		<a class="underline" href={resolve('/forgot-password')} data-testid="reset-request-new">
			{strings.resetPassword.requestNewLink}
		</a>
	{:else if phase === 'unusable'}
		<h1 class="text-2xl font-semibold" data-testid="reset-unusable">
			{strings.resetPassword.unusableTitle}
		</h1>
		<p>{strings.resetPassword.unusableBody}</p>
		<a class="underline" href={resolve('/forgot-password')} data-testid="reset-request-new">
			{strings.resetPassword.requestNewLink}
		</a>
	{/if}
</main>
```

`phase = 'done'` is set just before the `goto` so there is no dead branch to render — the
redirect fires in the same tick; this mirrors that `/login` also navigates away immediately on
success with no separate "done" screen.

### Step 6 — Frontend tests
**Model:** haiku — fully specified by the table below, verifier-caught by Vitest, substantial
(2 new route test files plus `auth.test.ts` additions), batches with Step 2's copy-test rerun.

Add to `C:\Users\localuser\dev\evertold\frontend\src\lib\api\auth.test.ts`: unit tests for
`forgotPassword` and `resetPassword` following that file's existing pattern for `login`/`claim`
(mock `request`, assert method/path/body).

New file `C:\Users\localuser\dev\evertold\frontend\src\routes\forgot-password\forgotPasswordPage.svelte.test.ts`
and new file
`C:\Users\localuser\dev\evertold\frontend\src\routes\reset-password\resetPasswordPage.svelte.test.ts`,
both modeled on `frontend\src\routes\join\joinPage.svelte.test.ts`'s structure (render via
`@testing-library/svelte` or this repo's existing helper, mock `$lib/api/auth`'s functions).

## Tests

| Test name | Setup | Expected |
|---|---|---|
| `forgotPassword sends display_name to /auth/forgot` | mock `request` | called with `POST /auth/forgot`, body `{ display_name }` |
| `resetPassword sends token and password to /auth/reset` | mock `request` | called with `POST /auth/reset`, body `{ token, password }` |
| forgot-password: submitting shows the confirmation, not the form | render page, fill name, submit, mock `forgotPassword` resolving | confirmation heading (`forgot-confirmation`) visible; form gone |
| forgot-password: a rejected/failed call still shows the confirmation | mock `forgotPassword` rejecting | same confirmation heading renders — no error state, no different copy |
| forgot-password: the no-email fallback note is always present | render page before submit, and again after | `noEmailTitle`/`noEmailBody` text present in both states |
| reset-password: missing hash shows the missing-token state and strips the URL | render at a URL with no `#token` | `reset-unusable` (missing variant) visible; `location.hash` empty |
| reset-password: a present hash is stripped from the URL immediately | render at `/reset-password#abc123` | after mount, `location.hash === ''` and `location.pathname` unchanged |
| reset-password: successful submit adopts identity and navigates to /admin | mock `resetPassword` resolving with a `Person`; spy `adoptIdentity`, `goto` | `adoptIdentity` called with the returned person id; `goto('/admin', ...)` called |
| reset-password: a 400 from the API shows the generic unusable state | mock `resetPassword` rejecting with `ApiError({status: 400})` | `reset-unusable` (unusable variant) visible, `strings.resetPassword.unusableBody` text present |
| reset-password: a non-400 failure (network) shows a generic error, not "unusable" | mock `resetPassword` rejecting with a plain `Error` | form stays visible, `reset-error` shows `strings.errors.generic` |
| login: the "Forgot your password?" link points at /forgot-password | render `/login` | `login-forgot-link`'s resolved `href` targets `/forgot-password` |

## Verification

```sh
cd frontend && npm run test
cd frontend && npm run check
cd frontend && npm run lint
```

Scoped, while iterating on this phase only:
```sh
cd frontend && npx vitest run src/lib/api/auth.test.ts src/routes/forgot-password src/routes/reset-password src/routes/login src/lib/strings.copy.test.ts src/lib/strings.hardcoded.test.ts
```

Manual smoke (requires Phase 1's backend running with `EVERTOLD_DEV_MAILBOX=1`): bootstrap a
Steward → `/login` → click "Forgot your password?" → submit the Steward's name → confirm the
same confirmation screen appears regardless of whether the name was real (try both) → open the
queued `.eml` from `dev_mailbox_dir` → open its link → set a new password → land signed in on
`/admin` → confirm a previously-open `/login` session's cookie now 401s on `/api/auth/me`.
