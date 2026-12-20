# Plan: Show what blocks submission on the sign-in, setup and reset-password forms

## Phase Context
Phase 5 of 5. Independent of the other phases. This phase adds inline, plain-language field errors
to `/setup`, `/login` and `/reset-password`. Strategy:
`plans/cleanup-and-form-feedback/strategy-cleanup-and-form-feedback.md`. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes from
its checkpoint.

## Context
On today's auth forms, the only sign that something blocks submission is a native `required`
popup. It is small, disappears quickly, and is styled differently on every browser. `/setup` checks
the 12-character minimum but shows the failure as the hint text again, in plain type at the
bottom of the form. `/reset-password` has no length check at all, so a short password reaches the
server, comes back as a FastAPI 422 whose `detail` is a list (`client.ts::detailOf` returns null),
and the screen shows only "Something went wrong". Stewards set up and recover the family's
instance on these forms; an unexplained dead end is exactly where they give up.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Password field to extend | `frontend/src/lib/components/PasswordField.svelte` (props `label`, `value` bindable, `autocomplete`, `testid`, `hint?`) |
| Existing error styling | `frontend/src/lib/components/PhotoAttachment.svelte:82` — `text-red-800` + `role="alert"` |
| Pages | `frontend/src/routes/setup/+page.svelte` (local `MIN_PASSWORD_LENGTH = 12` at :9, check at :20-23), `frontend/src/routes/login/+page.svelte`, `frontend/src/routes/reset-password/+page.svelte` |
| Copy | `frontend/src/lib/strings.ts` — `setup`, `login`, `resetPassword` sections at :65-110 |
| Backend rule to mirror | `backend/src/evertold/auth/passwords.py:15` `MIN_PASSWORD_LENGTH = 12`; `backend/src/evertold/api/schemas/auth.py:21,115` `Field(min_length=MIN_PASSWORD_LENGTH)` (Pydantic counts code points; no `str_strip_whitespace`) |
| Existing page tests | `frontend/src/lib/loginPage.svelte.test.ts`, `frontend/src/routes/login/loginPage.svelte.test.ts`, `frontend/src/routes/reset-password/resetPasswordPage.svelte.test.ts`, `frontend/src/lib/components/PasswordField.svelte.test.ts` |
| E2E that fill these forms (long passwords, unaffected) | `frontend/e2e/steward.ts` (`STEWARD_PASSWORD = 'correct-horse-battery'`), `frontend/e2e/onboarding-drill.spec.ts:74` |

## Approach
The user chose "inline on press": no live counter, and the button stays enabled. Each form gets
`novalidate`, so the browser popup never appears. A `$derived` errors map stays empty until the
first press, then recomputes as the person types, so a fixed field loses its error without another
press. On press with errors, focus moves to the first `[aria-invalid="true"]` field. Messages
render under their field via a shared `FieldError` component (`role="alert"`, `text-red-800`,
semibold), and the invalid input gets a red border. A new `TextField` (modeled on `PasswordField`)
carries the same `error` handling for the three plain text inputs, so the error markup lives in one
place. Server errors (`auth-error`, `reset-error`) reuse `FieldError` for the same look. Login
checks only that both fields are filled, never length: an existing password is whatever it is. The
duplicated hint-as-error on `/setup` goes away.

## Implementation Steps
**Model profile:** 0 opus · 6 sonnet · 0 haiku

### Step 1 — Validation module and copy
**Model:** sonnet — small pure module plus strings.
- `frontend/src/lib/strings.ts`: add a section after `passwordField`:
  ```ts
  // Shown under a sign-in, setup or reset field when it stops the form going through. Steward-facing,
  // like the sections around it.
  formErrors: {
  	setupCodeMissing: "Please type the setup code from the app's log.",
  	nameMissing: 'Please type your name.',
  	passwordMissing: 'Please type your password.',
  	newPasswordMissing: 'Please choose a password.',
  	passwordTooShort: (count: number, min: number) =>
  		`Your password needs at least ${min} characters. It has ${count} so far.`
  },
  ```
- New `frontend/src/lib/forms/validation.ts`:
  ```ts
  import { tick } from 'svelte';
  import { strings } from '#lib/strings.ts';

  /**
   * Mirrors `backend/src/evertold/auth/passwords.py::MIN_PASSWORD_LENGTH`. Counted in code points
   * (`[...value].length`), as Pydantic's `min_length` counts them, so a password this accepts is
   * never refused by the server for length.
   */
  export const MIN_PASSWORD_LENGTH = 12;

  /** One message per field name; a missing key means the field is fine. */
  export type FieldErrors<K extends string> = Partial<Record<K, string>>;

  /** `message` when `value` is empty or only whitespace. For names and codes, not passwords. */
  export function blankError(value: string, message: string): string | undefined {
  	return value.trim() === '' ? message : undefined;
  }

  /** For a password being typed to sign in: only "is anything there". Spaces count. */
  export function currentPasswordError(value: string): string | undefined {
  	return value === '' ? strings.formErrors.passwordMissing : undefined;
  }

  /** For a password being chosen: present, and at least `MIN_PASSWORD_LENGTH` code points. */
  export function newPasswordError(value: string): string | undefined {
  	const length = [...value].length;
  	if (length === 0) return strings.formErrors.newPasswordMissing;
  	if (length < MIN_PASSWORD_LENGTH)
  		return strings.formErrors.passwordTooShort(length, MIN_PASSWORD_LENGTH);
  	return undefined;
  }

  export function hasErrors(errors: FieldErrors<string>): boolean {
  	return Object.values(errors).some((message) => message !== undefined);
  }

  /** After the errors render, put the cursor in the first field that needs attention. */
  export async function focusFirstInvalid(form: HTMLFormElement): Promise<void> {
  	await tick();
  	form.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus();
  }
  ```

### Step 2 — `FieldError`, `TextField`, and `PasswordField.error`
**Model:** sonnet — small components modeled on `PasswordField`.
- New `frontend/src/lib/components/FieldError.svelte`: props `{ id?: string; testid: string; message: string }`;
  renders `<p {id} class="font-semibold text-red-800" role="alert" data-testid={testid}>{message}</p>`.
- `PasswordField.svelte`: add prop `error?: string`. On the `<input>`:
  `aria-invalid={error ? 'true' : undefined}`,
  `aria-describedby={error ? `${testid}-error` : undefined}`, and append
  `aria-[invalid=true]:border-2 aria-[invalid=true]:border-red-800` to its class (Tailwind 4
  arbitrary aria variant; `aria-invalid` is not a built-in variant). Keep `required` (screen
  readers announce it; the form's `novalidate` stops the popup). After the hint, add
  `{#if error}<FieldError id={`${testid}-error`} testid={`${testid}-error`} message={error} />{/if}`.
- New `frontend/src/lib/components/TextField.svelte`: same shape as `PasswordField` without the
  reveal toggle. Props: `label: string`, `value = $bindable('')`, `type?: 'text' | 'email'`
  (default `'text'`), `autocomplete: string`, `autocapitalize?: 'characters' | 'off'`,
  `testid: string`, `hint?: string`, `required?: boolean` (default `true`), `error?: string`.
  Markup: `<label class="flex flex-col gap-2"><span>{label}</span><input class="min-h-touch rounded-xl border border-neutral-400 px-4 text-lg aria-[invalid=true]:border-2 aria-[invalid=true]:border-red-800" …/>`,
  then the hint as `<span class="text-base">{hint}</span>`, then the same `FieldError` block. Same
  `aria-invalid`/`aria-describedby` wiring as PasswordField.

### Step 3 — `/setup`
**Model:** sonnet — page wiring with one known pitfall (named below).
`frontend/src/routes/setup/+page.svelte`:
- Delete the local `MIN_PASSWORD_LENGTH` and the `if (password.length < …)` block.
- Import `TextField`, and `blankError, newPasswordError, hasErrors, focusFirstInvalid, type FieldErrors`
  from `#lib/forms/validation.ts`.
- State: `let attempted = $state(false);` and
  ```ts
  const errors = $derived<FieldErrors<'code' | 'name' | 'password'>>(
  	attempted
  		? {
  				code: blankError(setupCode, strings.formErrors.setupCodeMissing),
  				name: blankError(displayName, strings.formErrors.nameMissing),
  				password: newPasswordError(password)
  			}
  		: {}
  );
  ```
- `submit`: **capture `const form = event.currentTarget as HTMLFormElement;` before any `await`**
  (`currentTarget` is null after one). Then `event.preventDefault(); attempted = true;
  if (hasErrors(errors)) { await focusFirstInvalid(form); return; }` and continue as today. A
  Svelte 5 `$derived` recomputes when read, so `errors` is current right after `attempted = true`.
- `<form … novalidate>`. Replace the code and name `<label>` blocks with `TextField`
  (`testid="setup-code"`, `autocomplete="one-time-code"`, `autocapitalize="characters"`,
  `hint={strings.setup.codeHint}`, `error={errors.code}`; `testid="setup-name"`,
  `autocomplete="name"`, `error={errors.name}`). Pass `error={errors.password}` to the
  PasswordField. Email becomes `TextField` with `type="email"`, `required={false}`, no error.
- Server error: replace `<p data-testid="auth-error">{error}</p>` with
  `<FieldError testid="auth-error" message={error} />` (keep the `{#if error}`).

### Step 4 — `/login`
**Model:** sonnet — same pattern, two fields.
`frontend/src/routes/login/+page.svelte`: same imports (`blankError`, `currentPasswordError`,
`hasErrors`, `focusFirstInvalid`, `FieldErrors`, `TextField`, `FieldError`). Add
`errors: FieldErrors<'name' | 'password'>` = `{ name: blankError(displayName, strings.formErrors.nameMissing), password: currentPasswordError(password) }`
when `attempted`. Same `form` capture, `attempted`, early-return-with-focus at the top of `submit`
(before `working = true`). `novalidate` on the form; the name input becomes `TextField`
(`testid="login-name"`, `autocomplete="username"`, `error={errors.name}`); PasswordField gets
`error={errors.password}`; `auth-error` uses `FieldError`. Do not add a length check here.

### Step 5 — `/reset-password`
**Model:** sonnet — same pattern, one field, plus the 422 fallback.
`frontend/src/routes/reset-password/+page.svelte`: `errors: FieldErrors<'password'>` =
`{ password: newPasswordError(password) }` when `attempted`. Same `form` capture and early return
before `submitting = true`. `novalidate` on the form; PasswordField gets `error={errors.password}`;
`reset-error` uses `FieldError`. In the catch, add a branch before the generic one:
`caught instanceof ApiError && caught.status === 422` → `phase = 'form'; error = strings.formErrors.passwordTooShort([...password].length, MIN_PASSWORD_LENGTH);`
(defence in depth if the rules ever drift; the 400 → `unusable` branch stays first and unchanged).

### Step 6 — Tests
**Model:** sonnet — tests from the table below, in the named files.
Write the cells in the Tests table. Existing tests that type a password shorter than 12 into
`/reset-password` or `/setup` and expect a server call must use a ≥12-character value
(`'correct-horse-battery'`, already the convention).

## Tests
| Test | File / setup | Expected |
|---|---|---|
| `newPasswordError`: empty, 11, 12 code points | `frontend/src/lib/forms/validation.test.ts` (new, node project) | `newPasswordMissing`; `passwordTooShort(11, 12)`; `undefined` |
| `newPasswordError` counts code points | value = 11 × `'😀'` (22 UTF-16 units) | too short, count `11` |
| `blankError` whitespace-only | `'   '` | message returned |
| `currentPasswordError` accepts spaces | `' '` | `undefined` |
| `hasErrors` | `{}`, `{ a: undefined }`, `{ a: 'x' }` | false, false, true |
| PasswordField shows error and wires aria | `PasswordField.svelte.test.ts`, mount with `error: 'Too short'`, `testid: 'pw'` | `getByTestId('pw-error')` has text and `role="alert"`; input has `aria-invalid="true"` and `aria-describedby="pw-error"`; without `error` neither attribute is present |
| setup: empty press shows three errors, focuses code, no API call | new `frontend/src/routes/setup/setupPage.svelte.test.ts` (mock `#lib/api/auth.ts` `bootstrap` and `$app/navigation` as `resetPasswordPage.svelte.test.ts` does) | `setup-code-error`, `setup-name-error`, `setup-password-error` present; `document.activeElement` is `setup-code`; `bootstrap` not called |
| setup: short password names its length; fixing it clears live | fill code+name, password `'short'`, press; then change to `'correct-horse-battery'` without pressing | first: `setup-password-error` = `passwordTooShort(5, 12)`; then it disappears; `bootstrap` not called until next press |
| setup: valid press submits | all fields valid | `bootstrap` called once with trimmed code |
| login: empty password blocked, no length rule | `frontend/src/routes/login/loginPage.svelte.test.ts`: name `'Sam'`, password `''` → press; then password `'abc'` → press | first: `login-password-error`, `login` not called; second: `login` called (no length error) |
| reset: short password never reaches the server | `resetPasswordPage.svelte.test.ts`: hash token, password `'short'`, press | `reset-password-error` shown; `resetPassword` not called; focus on `reset-password` |
| reset: a 422 shows the length message, not generic | `resetPassword` rejects `new ApiError(422, 'x', {})` with a 12+ char password | `reset-error` text = `passwordTooShort(...)`; phase stays `form` |

QA mode: wiring.

## Verification
- `just check-fast`
- `just check-e2e-smoke e2e/auth.spec.ts e2e/onboarding-drill.spec.ts`
- Manual (human, after the run): at a 390px viewport, open `/setup`, `/login` and
  `/reset-password#anything`. Press the button with every field empty: red messages appear under
  each field and the cursor lands in the first. On `/setup`, type an 11-character password and
  press: "needs at least 12 characters. It has 11 so far". Add one character and the message clears
  without pressing.
