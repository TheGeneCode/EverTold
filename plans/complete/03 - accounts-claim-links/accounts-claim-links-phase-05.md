# Plan: Accounts & claim links — Phase 5: Audiences, default audience & e2e

## Phase Context

Phase 5 of 5. Phases 1–2 built the account backend, phase 3 the auth shell and claim pages,
phase 4 the Steward's people/links/devices screens.

This phase closes the feature: the audiences screen (create, rename, membership, and the
journal's standing default audience), the two Playwright journeys the requirements name, an
accessibility pass on the new screens, and the documentation the project rules require —
`README.md`, `.env.example`, `docs/plan-notes.md`, `GLOSSARY.md`, and the `justfile` gate.

Run this after `accounts-claim-links-phase-04.md` is complete and all its tests pass.
Stack decisions live in `plans/accounts-claim-links/strategy-accounts-claim-links.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

Audiences are how a family decides who reads what, and `journal.default_audience_id` is what
makes a standing entry visible to anyone at all — a journal with a null default hides every
standing entry from everyone but the Journaler (`backend/tests/test_visibility.py`). This is
the screen where that gets set. The Playwright journeys then prove the whole claim flow works
in a real browser, which is the only place the `.svelte` components are tested at all.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Audience API | `backend/src/evertold/api/admin.py` (phase 2) — audiences CRUD + default-audience routes |
| Audience-ownership invariant | `backend/src/evertold/journals/visibility.py`; `docs/plan-notes.md` "Audience joins must assert journal ownership" |
| Admin API client | `frontend/src/lib/api/admin.ts` (phase 4) — extend it |
| Admin layout/header | `frontend/src/routes/admin/+layout.svelte` (phase 4) |
| Copy | `frontend/src/lib/strings.ts` |
| E2E harness | `frontend/playwright.config.ts`, `frontend/e2e/health.spec.ts` — uvicorn serving the built SPA, desktop-chromium + mobile-iphone projects |
| Repo command entry point | `justfile` — append-only across phases |

## Approach

The audiences screen is deliberately plain: a list of groups per journal, each with an
inline-editable name and a checkbox list of the people who hold a grant on that journal, plus
one radio group choosing the standing default. Checkboxes and radios are used because they
have native keyboard operability and unambiguous state — no custom toggles, no drag ordering
(UX-PRINCIPLES §5).

Deleting an audience is out of scope, as phase 2 established: `entry_share` rows and
`journal.default_audience_id` point at audiences, and "memories are sacred" rules out a
cascading hard delete. The screen offers rename and membership only.

The Playwright specs are the first real test of the components from phases 3–4. Both journeys
use `browser.newContext()` for the claiming device so it starts with an empty cookie jar —
the same-context shortcut would let the Steward's session mask a broken claim flow.

Rejected: an axe-core dependency for this phase (UX-PRINCIPLES §21 assigns the automated
accessibility pass to phase 13; this phase does the manual keyboard/focus/contrast checks
listed under Verification, and adds the `data-testid` and semantic markup that pass will need).

## Implementation Steps

### Step 1 — Extend `frontend/src/lib/api/admin.ts`
**Model:** sonnet — mechanical wrappers over existing endpoints, e2e-backed.

```ts
/** Mirrors `AudienceOut` in backend/src/evertold/api/schemas.py. */
export interface AdminAudience {
	id: string;
	journal_id: string;
	name: string;
	member_ids: string[];
	is_default: boolean;
}

export function listAudiences(journalId: string, fetchFn?: typeof fetch): Promise<AdminAudience[]>;
export function createAudience(journalId: string, name: string): Promise<AdminAudience>;
export function updateAudience(
	audienceId: string,
	patch: { name?: string; member_ids?: string[] }
): Promise<AdminAudience>;
export function setDefaultAudience(journalId: string, audienceId: string | null): Promise<void>;
```

### Step 2 — `frontend/src/lib/admin/audiences.ts` (new)
**Model:** sonnet — pure logic with a direct Vitest backstop.

```ts
/** People eligible for a journal's audiences: everyone holding a grant on it, minus the
 *  Journaler themselves (they always see their own journal — putting them in a group is
 *  meaningless and confusing). */
export function eligibleMembers(people: AdminPerson[], journalId: string): AdminPerson[];

/** 'Everyone in this group sees new stories' for the default, '' otherwise. */
export function defaultAudienceLabel(audience: AdminAudience): string;

/** Warns when a journal has no standing default: every standing entry is then visible to
 *  nobody but the Journaler. Returns null when a default is set. */
export function missingDefaultWarning(audiences: AdminAudience[]): string | null;

/** 'No one yet' | 'Just Ann' | 'Ann and Bob' | 'Ann, Bob and 2 others' */
export function memberSummary(audience: AdminAudience, people: AdminPerson[]): string;
```

`memberSummary` resolves ids against `people` and silently skips an id with no matching
person — a membership row can outlive a person in principle, and the screen must not crash on
it.

### Step 3 — Copy in `frontend/src/lib/strings.ts`
**Model:** haiku — bulk mechanical additions; a missing key fails `svelte-check`.

Plain language throughout — "group", never "audience" (UX-PRINCIPLES §9; the code keeps the
glossary term, the UI does not):

```ts
	audiences: {
		title: 'Groups',
		intro: 'Groups decide who can read new stories. Everyone in the standing group sees them automatically.',
		journalHeading: (journaler: string) => `${journaler}'s journal`,
		newGroupLabel: 'Name for a new group',
		newGroupCreate: 'Create group',
		renameLabel: 'Group name',
		save: 'Save',
		saving: 'Saving…',
		saved: 'Saved',
		membersHeading: 'Who is in this group',
		noEligible: 'No one can read this journal yet. Add someone who reads first.',
		noMembers: 'No one yet',
		memberJust: (name: string) => `Just ${name}`,
		memberPair: (a: string, b: string) => `${a} and ${b}`,
		memberMany: (a: string, b: string, rest: number) =>
			`${a}, ${b} and ${rest} ${rest === 1 ? 'other' : 'others'}`,
		defaultHeading: 'Who sees new stories by default',
		defaultExplain:
			'When a story is written without choosing anyone, this group can read it.',
		defaultIsSet: 'Everyone in this group sees new stories',
		defaultNone: 'No one yet',
		defaultMissingWarning:
			'No group is set, so new stories stay private until someone is chosen.'
	}
```

### Step 4 — `frontend/src/routes/admin/audiences/+page.svelte` (new)
**Model:** sonnet — a well-specified CRUD screen with named e2e coverage.

Structure, per journal (there is usually one, but the page must handle 0, 1, and several —
every list is forgiving of size, §19):

1. `<h2>{strings.audiences.journalHeading(journalerName)}</h2>`.
2. `missingDefaultWarning(...)` rendered as prominent, non-alarming inline text when non-null.
   It is a warning, not an error: no red-alert styling.
3. Each group: an editable name `<input>` with an explicit `save` button (autosave on blur is
   too easy to trigger accidentally on a touch screen mid-rename), `memberSummary`, and a
   `<fieldset>` of `<label><input type="checkbox">` rows over `eligibleMembers`. Membership
   changes save on toggle — that *is* autosave, and it is safe because it is a single
   reversible tap (§11, §12).
4. A "create group" form: one text input plus one button.
5. A `<fieldset>` of radios choosing the standing default, including a "No one yet" option
   mapping to `setDefaultAudience(journalId, null)`.

Every save renders `strings.audiences.saved` briefly and warmly (§13); a failure renders the
`ApiError` detail inline and leaves the control in its pre-save state so nothing is silently
lost. Give every input a real `<label>` and keep focus rings visible (§20).

`data-testid`s: `audience-group`, `audience-name`, `audience-save`, `audience-member`,
`audience-create-name`, `audience-create-submit`, `audience-default`,
`audience-default-warning`.

### Step 5 — `frontend/e2e/auth.spec.ts` (new) — the full Steward journey
**Model:** opus — the flagship acceptance test; a false pass here hides a broken product.

Runs in both configured projects (`desktop-chromium`, `mobile-iphone`).

```ts
test('a steward can bootstrap, create a journaler, and hand over a working claim link', async ({
	page,
	browser
}) => {
	// 1. Fresh instance lands on setup.
	await page.goto('/');
	await expect(page).toHaveURL(/\/setup$/);

	// 2. Create the Steward.
	await page.getByTestId('setup-name').fill('Sam');
	await page.getByTestId('setup-password').fill('correct-horse-battery');
	await page.getByTestId('setup-submit').click();
	await expect(page).toHaveURL(/\/admin$/);

	// 3. Create Grandma; her link is shown exactly once, right here.
	await page.getByTestId('admin-add-journaler').click();
	await page.getByTestId('admin-journaler-name').fill('Grandma');
	await page.getByTestId('admin-journaler-submit').click();
	const claimUrl = await page.getByTestId('link-url').inputValue();
	expect(claimUrl).toContain('/join#');
	await expect(page.getByTestId('link-qr')).toBeVisible();

	// 4. A FRESH context: empty cookie jar, exactly like Grandma's phone.
	const grandma = await browser.newContext();
	const grandmaPage = await grandma.newPage();
	await grandmaPage.goto(claimUrl);
	await expect(grandmaPage.getByTestId('join-greeting')).toContainText('Grandma');

	// 5. The token is gone from the URL and cannot be replayed from history.
	expect(grandmaPage.url()).not.toContain('#');

	// 6. A second open of the same link is refused, kindly, naming the Steward.
	const stranger = await browser.newContext();
	const strangerPage = await stranger.newPage();
	await strangerPage.goto(claimUrl);
	await expect(strangerPage.getByTestId('join-unusable')).toContainText('Sam');

	await grandma.close();
	await stranger.close();
});
```

Because `playwright.config.ts` sets `fullyParallel: true` and the two projects share one
uvicorn server and one SQLite file, **bootstrap can only succeed once**. Fix this properly
rather than serialising everything: give the e2e webServer a fresh data directory per run
(it already points at `frontend/test-results/e2e-data`) and add
`test.describe.configure({ mode: 'serial' })` to this spec, plus a guard at the top that
skips the bootstrap steps and signs in instead when `/api/auth/status` reports
`setup_complete`. Document the choice in a comment — a future spec author needs to know why.

### Step 6 — `frontend/e2e/revoke.spec.ts` (new) — revoked-device lockout
**Model:** opus — proves the security boundary end to end, in a real browser.

```ts
test('revoking a device locks that device out immediately', async ({ page, browser }) => {
	// Steward signs in (bootstrapping if this is a cold database).
	// Creates "Grandpa", captures his claim URL.
	// Grandpa's fresh context claims the link and confirms he is signed in.
	// Steward reloads /admin/people/{id}; his device row shows "Last used today".
	// Steward clicks device-revoke; the row flips to device-revoked.
	// Grandpa's page reloads -> he is bounced to /login (the boot gate's set-up branch)
	//   and NOT holding a session: getByTestId('login-submit') is visible.
});
```

The final assertion is the point: a revoked cookie must produce the signed-out experience,
not a blank screen or a crash. Assert on `/login` being reached, not on a 401 body — the
Steward-only login page is what a locked-out elder actually sees, and phase 11's email work
will change nothing about that.

### Step 7 — Documentation and the gate
**Model:** haiku — mechanical doc edits across known files.

- **`README.md`** — a new "Accounts" section: first-run setup, how claim links work
  (single-use, 14 days, re-issue kills the old one, links are copied by hand until MVP phase
  11), how to revoke a device, and the explicit note that **a Steward who forgets their
  password has no self-service reset in v1** (recovery is a manual DB step). Also note that
  `EVERTOLD_DEV_SEED` is superseded by real sessions and should stay off.
- **`.env.example`** — confirm every phase-1 key is present, each with its comment on the
  line **above** the key (never inline — dotenv parsers swallow ` # ...` into the value).
- **`GLOSSARY.md`** — add or confirm: claim link, invite link, device session, standing
  default audience, grant payload. Note the UI-vs-code vocabulary split ("group" in the UI,
  `Audience` in code).
- **`docs/plan-notes.md`** — a new "From accounts-claim-links (MVP phase 3)" section
  recording, at minimum: session expiry is computed from `last_seen_at`, not stored;
  `last_seen_at` is touched at most once per `session_touch_interval_minutes` and the phase-2
  test pinning "never written" was deliberately replaced; the claim token travels in a URL
  **fragment** so it cannot reach access logs, and any future link format must preserve that;
  re-issuing invalidates prior unused links for the same person and purpose; a failed claim
  returns one uniform outcome and must never distinguish used from expired from unknown;
  audiences are never deleted because `entry_share` and `journal.default_audience_id` point
  at them; the raw link URL is returned exactly once, at issue time, and no listing endpoint
  may ever include it.
- **`justfile`** — the `check` recipe already ends in `test-e2e`; confirm it still does. Add
  no new recipes unless a command in the README lacks one (the file is append-only across
  phases and is the single entry point for every documented command).

## Tests

Vitest units in `frontend/src/lib/admin/audiences.test.ts`; Playwright specs as above in
`frontend/e2e/`.

| Test name | Setup | Expected result |
|---|---|---|
| `eligibleMembers excludes the journaler themselves` | Journaler + 2 viewers on one journal | The 2 viewers only |
| `eligibleMembers excludes people from another journal` | Viewers split across two journals | Only the ones granted on the queried journal |
| `eligibleMembers returns empty when nobody can read yet` | Journaler alone | `[]`, no throw |
| `missingDefaultWarning fires when no audience is default` | Two audiences, none default | `strings.audiences.defaultMissingWarning` |
| `missingDefaultWarning is silent when a default is set` | One audience with `is_default` | `null` |
| `missingDefaultWarning handles a journal with no audiences` | `[]` | The warning (this is the worst case, not an exempt one) |
| `memberSummary reports an empty group` | `member_ids: []` | `strings.audiences.noMembers` |
| `memberSummary names a single member` | One id | `strings.audiences.memberJust` with the name |
| `memberSummary names exactly two members` | Two ids | `strings.audiences.memberPair` |
| `memberSummary summarises three or more` | Four ids | `memberMany` with `rest === 2` and the plural form |
| `memberSummary uses the singular for exactly one other` | Three ids | `memberMany` with `rest === 1` and "other" |
| `memberSummary skips an id with no matching person` | One valid id, one dangling | Renders the valid name and does not throw |
| `defaultAudienceLabel labels only the default` | Default and non-default | Label for the first, empty string for the second |
| **e2e** `a steward can bootstrap, create a journaler, and hand over a working claim link` | Fresh e2e database, both projects | Setup → admin → link + QR shown → fresh context lands signed in → hash cleared → second open refused, naming the Steward |
| **e2e** `revoking a device locks that device out immediately` | Steward + a claimed Grandpa device | After revoke, Grandpa's reload lands on `/login` with the sign-in form visible |

## Verification

Full gate — this is the phase where everything must pass together:

```
just check
```

which runs `lint-api test-api lint-web test-web test-e2e`. Individually:

```
cd backend  && uv run pytest -x -q
cd backend  && uv run ruff check src tests && uv run ruff format --check src tests
cd frontend && npm run test:unit -- --run
cd frontend && npm run lint && npm run check
cd frontend && npx playwright test        # via `just test-e2e`, which rebuilds the SPA first
```

Never hand-fix Prettier/ESLint formatting — run `just fix-web`.

Delete the stale e2e database before an e2e run that must exercise bootstrap:

```
rm -rf frontend/test-results/e2e-data
```

Manual accessibility pass on the new screens (`/setup`, `/login`, `/join`, `/admin`,
`/admin/people/[id]`, `/admin/audiences`), per UX-PRINCIPLES §20 — phase 13 automates this,
but regressions are far cheaper to fix now:

1. Reach and operate every control with Tab/Shift-Tab/Enter/Space only; focus rings visible
   at every stop.
2. Every input has a real `<label>`; every page has one `<h1>` and a sensible heading order.
3. Zoom the browser to 200% — nothing clips, nothing needs horizontal scrolling.
4. At the iPhone viewport, every tappable clears 48px and every primary action clears 56px
   and is full width.
5. `prefers-reduced-motion: reduce` — no motion remains that conveys meaning.

Finally, run the strategy document's End-to-End Verification checklist
(`plans/accounts-claim-links/strategy-accounts-claim-links.md`) against a fresh database.
