# Plan: Button feedback and busy states, phase 1: global feedback rules

## Phase Context

Phase 1 of 3. Nothing comes before it. This phase adds the global hover, press and spinner rules, the
shared busy strings, and proves them on the login page and the boot screen. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` and it resumes from its
checkpoint. Decisions and rejected options: `plans/button-feedback-busy-states/strategy-button-feedback-busy-states.md`.

## Context

No control in the app reacts to a mouse or a press, so on a PC it is not clear what is a button. Buttons
even keep the arrow cursor. A slow start shows a blank page. After this phase every control reacts to
hover and press, and the CSS for "working" exists for phases 2 and 3 to use.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Global base rules, reduced-motion block, print block | `frontend/src/routes/layout.css` |
| Copy module | `frontend/src/lib/strings.ts` |
| Boot gate (`ready`, `failed`) | `frontend/src/routes/+layout.svelte` |
| Attribute pattern `data-x={flag ? '' : undefined}` | `frontend/src/lib/components/PromptComposer.svelte` |
| Reduced-motion guard that must stay green | `frontend/e2e/a11y.spec.ts`, "the app has no motion to reduce" |
| Background-image guard that must stay green | `frontend/e2e/ux-rules.spec.ts`, `assertTypeHygiene` |
| e2e test object | `frontend/e2e/fixtures.ts` (`expect`, `test`) |

## Approach

Hover and press are one tint, painted as a huge inset `box-shadow` in the control's own text colour, so
the same rule darkens white buttons and lightens black ones. The rules live in `@layer base`, where no
utility class competes with them. `[data-busy]` draws a spinner with `::before` and only when motion is
allowed. A `background-image` tint, a touch listener for iOS, and `aria-busy` were rejected (see the
strategy's Stack Decisions).

## Implementation Steps

**Model profile:** 0 opus · 5 sonnet · 0 haiku

### Step 1 — Hover, press and busy rules
**Model:** sonnet — CSS given in full below

File: `frontend/src/routes/layout.css`.

a) Inside the existing `@layer base { … }`, after the `:focus-visible` rule, add:

```css
	/* Pointer and touch feedback. Global for the same reason as the focus ring above: a cue every
	   control has to opt into is a cue the next control forgets. Hover only decorates; nothing may
	   be revealed by it (UX-PRINCIPLES §5). */
	button,
	summary,
	select,
	a[href],
	label:has(input:is([type='checkbox'], [type='radio'])) {
		cursor: pointer;
		/* Tailwind's reset makes this transparent, which leaves a phone with no sign of a tap. It is
		   also the press cue on iOS, where `:active` needs a touch listener that §6's guard bans. */
		-webkit-tap-highlight-color: rgb(115 115 115 / 0.35);
	}

	button:disabled,
	select:disabled,
	label:has(input:disabled) {
		cursor: default;
	}

	summary,
	label:has(input:is([type='checkbox'], [type='radio'])) {
		border-radius: 0.5rem;
	}

	/* The tint is the control's own text colour, so one rule darkens white buttons and lightens
	   black ones. An inset shadow and not a background-image: e2e/ux-rules.spec.ts reads any
	   background-image behind text as "text over an image" (§3). 14% is the ceiling: past it, the
	   red "remove" buttons drop below AA contrast. No transition, so there is no motion to reduce. */
	@media (hover: hover) {
		:is(
				button:not(:disabled),
				a[href],
				summary,
				label:has(input:is([type='checkbox'], [type='radio']):not(:disabled))
			):not(.underline):hover {
			box-shadow: inset 0 0 0 100vmax color-mix(in srgb, currentColor 8%, transparent);
		}

		:is(button:not(:disabled), a[href]).underline:hover {
			text-decoration-thickness: 3px;
		}
	}

	:is(
			button:not(:disabled),
			a[href],
			summary,
			label:has(input:is([type='checkbox'], [type='radio']):not(:disabled))
		):not(.underline):active {
		box-shadow: inset 0 0 0 100vmax color-mix(in srgb, currentColor 14%, transparent);
	}

	:is(button:not(:disabled), a[href]):active {
		translate: 0 1px;
	}
```

The `:active` rule must come after the `@media (hover: hover)` block: equal specificity, so order decides.

b) Outside any layer, directly **before** the comment above `@media (prefers-reduced-motion: reduce)`, add:

```css
/* `data-busy` marks the thing that is working: a button (`data-busy={saving ? '' : undefined}`) or a
   "Loading…" line. The words must change too, because under reduced motion there is no spinner at
   all. A data attribute and not `aria-busy`: assistive tech may hold back the content of a busy
   element, which would hide the very words that explain the wait. */

/* Outside every layer so it beats `disabled:opacity-*`: working must not look like unavailable. */
button[data-busy]:disabled {
	opacity: 1;
	cursor: progress;
}

@media (prefers-reduced-motion: no-preference) {
	[data-busy]::before {
		content: '';
		display: inline-block;
		flex: none;
		width: 1em;
		height: 1em;
		margin-inline-end: 0.5em;
		vertical-align: -0.125em;
		border: 3px solid currentColor;
		border-right-color: transparent;
		border-radius: 50%;
		/* The second animation keeps the ring hidden for 200ms, so quick local work never flashes it. */
		animation:
			busy-spin 0.9s linear infinite,
			busy-appear 1ms linear 200ms backwards;
	}
}

@keyframes busy-spin {
	to {
		rotate: 1turn;
	}
}

@keyframes busy-appear {
	from {
		visibility: hidden;
	}
	to {
		visibility: visible;
	}
}
```

c) In the comment above `@media (prefers-reduced-motion: reduce)`, replace the sentence beginning
"Nothing in the app animates today" (through "without them having to remember to.") with: "The one
animation in the app, the `[data-busy]` spinner above, is declared only for `no-preference`, so under
`reduce` nothing animates (e2e/a11y.spec.ts's "the app has no motion to reduce" asserts it). This makes
the next animation somebody adds respect the preference without them having to remember to."

d) In `frontend/e2e/a11y.spec.ts`, in the doc comment above `MOTIONLESS_SECONDS`, replace the sentence
"Today the app has no transitions and no animations at all, so the rule passes by construction — which is
exactly the state that quietly stops being true the first time someone adds a fade." with: "The app's
only animation is the `[data-busy]` spinner, which `layout.css` declares for `no-preference` alone. The
next animation somebody adds may not be so careful." Change no assertion.

### Step 2 — Shared busy strings
**Model:** sonnet — small and exact

File: `frontend/src/lib/strings.ts`. After the `errors` group, add:

```ts
	// What a control says while its own work is in flight, where no screen-specific wording exists.
	// Under reduced motion there is no spinner (layout.css `[data-busy]`), so these words are the
	// only sign that a tap was heard.
	busy: {
		working: 'One moment…',
		saving: 'Saving…',
		removing: 'Removing…',
		creating: 'Creating…',
		signingOut: 'Signing out…',
		findingQuestion: 'Finding a question…',
		gettingReady: 'Getting ready…'
	},
```

Keep existing screen-specific strings (`publish.saving`, `login.working`, …); do not migrate them.

### Step 3 — Login page as first adopter
**Model:** sonnet — one attribute

File: `frontend/src/routes/login/+page.svelte`. On the `data-testid="login-submit"` button add
`data-busy={working ? '' : undefined}`. The label already switches to `strings.login.working`.

### Step 4 — Slow boot shows a line, not a blank page
**Model:** sonnet — small state addition in a file with ordering rules

File: `frontend/src/routes/+layout.svelte`. The template renders nothing until `ready` or `failed`. Add:

```ts
	/** Boot is taking long enough to need explaining. A quick start never shows the line. */
	let slow = $state(false);
	const SLOW_BOOT_MS = 400;

	$effect(() => {
		if (ready || failed) return;
		const timer = setTimeout(() => (slow = true), SLOW_BOOT_MS);
		return () => clearTimeout(timer);
	});
```

and a final branch after `{:else if ready}{@render children()}`:

```svelte
{:else if slow}
	<main class="mx-auto flex min-h-screen max-w-xl flex-col items-center justify-center gap-6 p-6">
		<p role="status" data-testid="boot-loading" data-busy>{strings.errors.loading}</p>
	</main>
{/if}
```

Do not touch the boot effect, `checked` or `landing`.

### Step 5 — e2e spec
**Model:** sonnet — cases listed under Tests

New file `frontend/e2e/button-feedback.spec.ts`. Import `expect, test` from `./fixtures` and `strings`
from `../src/lib/strings`. Set `test.use({ serviceWorkers: 'block' })` so `page.route` sees every
request. All tests use the signed-out `/login` page, so no family needs building. Read styles with:

```ts
const styleOf = (page: Page, testId: string, pseudo?: string) =>
	page.getByTestId(testId).evaluate((el, p) => {
		const s = getComputedStyle(el, p);
		return {
			shadow: s.boxShadow,
			cursor: s.cursor,
			opacity: s.opacity,
			animation: s.animationName,
			content: s.content
		};
	}, pseudo);
```

Hold a request open with a promise the test resolves, never with a fixed sleep:

```ts
let release!: () => void;
const held = new Promise<void>((resolve) => (release = resolve));
await page.route('**/api/auth/login', async (route) => {
	await held;
	await route.fulfill({ status: 401, contentType: 'application/json', body: '{"detail":"no"}' });
});
```

Playwright runs this spec on `desktop-chromium` and `mobile-iphone`. Skip the hover test on the phone
with `test.skip(isMobile, 'a phone has no hover')`, taking `isMobile` from the test's fixtures.

## Tests

File: `frontend/e2e/button-feedback.spec.ts` (fixtures: `frontend/e2e/fixtures.ts`).

| Test name | Setup | Expected |
|---|---|---|
| a button shows a pointer and a tint under the mouse | desktop only; `/login`; read `login-submit`, `.hover()`, read again | cursor `pointer`; shadow `none` before, not `none` after |
| pressing a button looks different from hovering it | desktop only; hover, `mouse.down()`, read, move the mouse off, `mouse.up()` | pressed shadow differs from hover shadow; no login request was sent |
| a working button says so and spins | fill `login-name` and `login-password`, hold `/api/auth/login`, click submit | text `strings.login.working`; `data-busy` present; opacity `1`; `::before` animation contains `busy-spin`. After release: `auth-error` visible, `data-busy` gone |
| with reduced motion a working button changes its words only | `page.emulateMedia({ reducedMotion: 'reduce' })`, then as above | text changes; `::before` content is `none` |
| a slow start says it is loading | hold `**/api/auth/status`, then `route.continue()` on release; `goto('/login')` | `boot-loading` visible while held; after release `login-submit` visible and `boot-loading` gone |

No unit test covers hover: jsdom does not apply this stylesheet.

## Verification

- `just check-fast`
- `just check-e2e-smoke e2e/button-feedback.spec.ts`
- `just test-matrix-fast` (this phase changes `layout.css`, which every screen shares)
- Smoke: run `just dev-api` and `just dev-web`, open `/login` on a PC. Moving onto "Sign in" shows a
  pointer and a lighter black. Holding the mouse down lightens it more. The "forgot password" link gets
  a thicker underline. A disabled button does not react.
