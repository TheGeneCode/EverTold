# Plan: Prove it in a browser, then write it down

## Phase Context

Phase 4 of 4. Phase 1 folded signed-out devices behind a disclosure and made `device_count`
honest. Phase 2 added `device_key_hash` and `revoked_reason`. Phase 3 made a sign-in reuse the
row this browser already owns, proven by the backend suite. This phase proves it through a
real browser, records the second cookie in the architecture docs and the glossary, and closes
`BACKLOG.md` item 8 in the file's established style.

Run after `device-session-per-browser-phase-03.md` is complete and green. See
`plans/device-session-per-browser/strategy-device-session-per-browser.md` for the whole
picture. Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan` —
it resumes from its checkpoint.

## Context

The backend suite proves reuse against `TestClient`, which is a far more forgiving cookie jar
than a browser: it never enforces `Secure`, `SameSite`, `HttpOnly` or path scoping, and it
does not distinguish a cleared session cookie from a cleared jar. The one thing that could
still be wrong after Phase 3 is cookie *transport* — which is exactly what Playwright covers.
Then the docs: `docs/ARCHITECTURE.md` currently describes device sessions as "one row per
device" (`:202-204`), which only became true in Phase 3, and lists the `device_session` columns
at `:61` without the two new ones.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Two-browser-context spec shape | `frontend/e2e/revoke.spec.ts` (whole file, 38 lines) |
| Steward sign-in helper + why the Steward is bootstrapped once, globally | `frontend/e2e/steward.ts:14-38` (`signInAsSteward`, `expectAdminReady`) |
| Unique-name helper for parallel-safe fixtures | `frontend/e2e/steward.ts:60` (`uniqueName`) |
| Steward sign-out control | `frontend/src/routes/admin/+layout.svelte:68-71` (`data-testid="admin-sign-out"`) |
| Device row testids (as Phase 1 left them) | `device-row`, `device-name`, `device-rename-save`, `device-renamed`, `device-previous-disclose`, `device-previous-row` |
| "This is the device you're using right now" copy that marks the current row | `strings.admin.revokeCurrent`, rendered on a live row when `device.is_current` |
| Playwright projects the gate actually runs | `justfile:231` (`test-e2e` → `--project=desktop-chromium --project=mobile-iphone`) |
| Docs to update | `docs/ARCHITECTURE.md:61` (schema listing), `:202-204` (Device sessions bullet), `GLOSSARY.md`, `docs/BACKLOG.md` |
| House style for closing a backlog item | `docs/BACKLOG.md:12-67` — the preamble prose that names each closed item, its mechanism, and the files that closed it |

## Implementation Steps

**Model profile:** 0 opus · 3 sonnet · 0 haiku

### Step 1 — The end-to-end proof

**Model:** sonnet — the assertions are specified; the care needed is in staying parallel-safe, which the plan spells out.

New file: `C:\Users\localuser\dev\evertold\frontend\e2e\device-reuse.spec.ts`.

**The constraint that shapes this spec:** `e2e/global-setup.ts` bootstraps one Steward for the
whole suite, and both Playwright projects run `fullyParallel` against one uvicorn server and
one SQLite file. Other specs are signing that same Steward in from their own contexts
throughout, each adding rows. So this spec must **never** assert an absolute device-row count
for the Steward. It identifies its own browser's row by giving it a unique label, and asserts
about that label alone.

```ts
import { expect, test } from '@playwright/test';
import { signInAsSteward, uniqueName } from './steward';

test('signing out and back in reuses the same device row', async ({ page }) => {
	await signInAsSteward(page);

	// The Steward's own person page is where their device list lives. Reached through the
	// people list rather than a constructed URL, since the id is not known up front.
	await page.getByTestId('admin-people').getByText('Sam', { exact: false }).first().click();

	// This browser's row, named so this spec can find it again among the rows every other
	// parallel spec is adding to the same shared Steward.
	const label = uniqueName('Reuse');
	const currentRow = page
		.getByTestId('device-row')
		.filter({ hasText: "This is the device you're using right now." });
	await expect(currentRow).toHaveCount(1);
	await currentRow.getByTestId('device-name').fill(label);
	await currentRow.getByTestId('device-rename-save').click();
	await expect(page.getByTestId('device-renamed')).toBeVisible();
	const personUrl = page.url();

	// Sign out and straight back in, on the same browser context — the exact motion from
	// BACKLOG item 8.
	await page.getByTestId('admin-sign-out').click();
	await expect(page).toHaveURL(/\/login$/);
	await signInAsSteward(page);
	await page.goto(personUrl);

	// The point of the test. One row carries this label, it is live, it is still flagged as
	// the device being read on, and no copy of it is sitting in the signed-out history.
	const reused = page.getByTestId('device-row').filter({ hasText: label });
	await expect(reused).toHaveCount(1);
	await expect(reused).toContainText("This is the device you're using right now.");
	await expect(reused).toContainText('Last used today');
	await expect(page.getByTestId('device-previous-row').filter({ hasText: label })).toHaveCount(0);
});
```

Details to get right:

- The rename survives the sign-out only because `adopt_or_create_session` deliberately does not
  touch `label`; if this assertion fails, that is the bug, not the spec.
- Reach the Steward's person page the way the app does. If clicking through the people list by
  name proves brittle, read the href off the people-list row instead — do **not** hardcode a
  person id.
- If `admin-sign-out` does not land on `/login`, check `routes/admin/+layout.svelte:23`'s
  `signOut` rather than loosening the assertion.
- Do not add a Steward-revoke case here. Revoking your own current session from the admin list
  signs the spec out mid-flight, and the "a Steward revoke is never resurrected" rule is
  already pinned by the backend test Phase 3 added. Say so in a comment so the gap reads as
  deliberate.
- The spec needs no `test.describe.configure({ mode: 'serial' })` — it is a single test.

### Step 2 — Architecture and glossary

**Model:** sonnet — prose that has to be accurate about a security boundary.

`C:\Users\localuser\dev\evertold\docs\ARCHITECTURE.md`:

- Line 61, the `device_session` line in the schema listing, becomes:

```
device_session    id, person_id, token_hash, device_key_hash?, label ("Mary's iPad"), created_at, last_seen_at, revoked_at?, revoked_reason?
```

- Lines 202-204, the **Device sessions** bullet, becomes (keeping the surrounding bullets
  untouched):

```
- **Device sessions:** long-lived sliding cookie (~13 months, renewed on use), one row per
  device, labeled, listed and revocable by the Steward. Logout exists but is buried (elder
  devices shouldn't find it accidentally).
- **One row per browser, not per sign-in:** a second cookie carries a random *device key*,
  stored only as `hash_token(...)` in `device_session.device_key_hash` and never cleared by
  logout. On a successful sign-in `auth/sessions.py::adopt_or_create_session` rotates the row
  that key already names — new token, revocation cleared, label kept — instead of minting a
  fresh one, which is what stops the Steward's device list growing by one per sign-in
  (`BACKLOG.md` item 8). Reuse is scoped to the same person (the shared-tablet rule) and to
  rows the *person* revoked; a Steward's deliberate "Sign this device out"
  (`revoked_reason = steward`) is never resurrected. The device key is **not** a credential:
  `auth/deps.py::resolve_current_person` never reads it, and it only names which row a login
  that has already proved a password should reuse.
```

`C:\Users\localuser\dev\evertold\GLOSSARY.md`: add a **Device key** entry in the file's existing
entry format and alphabetical position — "The random value in a browser's persistent
`evertold_device` cookie, stored server-side only as a hash. It identifies a *browser*, so one
browser keeps one device session row across sign-outs. Not a credential: it proves nothing on
its own." Cross-reference the existing device-session term if the file has one.

Read the surrounding entries first and match their voice; do not invent a heading level or a
table column the file does not already use.

### Step 3 — Close the item

**Model:** sonnet — the file has a strong, specific house style that must be matched, not approximated.

`C:\Users\localuser\dev\evertold\docs\BACKLOG.md`.

Closed items in this file do **not** stay as sections — they are deleted and summarised in the
preamble prose (lines 12-67), which names the item, what actually closed it, and the files a
reader should look at. Items keep their numbers, so nothing gets renumbered.

- Delete the whole `### 8. Signing out and back in creates a "old device" that can't be removed`
  section (currently lines 90-98), leaving item 7 and item 9 exactly where they are.
- Append a paragraph to the preamble's closed-items prose, matching the surrounding voice
  (past tense, "has since landed and closed too — ", concrete mechanism, exact file paths,
  the date). It must carry:
  - the mechanism: a `device_session` row recorded one sign-in, not one device;
  - the fix: a persistent hashed device-key cookie plus
    `backend/src/evertold/auth/sessions.py::adopt_or_create_session`, which rotates the row a
    returning browser already owns and keeps its `label`, so a Steward's rename (item 11)
    survives a sign-out;
  - the rule and whose decision it was: rows revoked by the person themself are reused, a
    Steward's deliberate revoke (`RevokeReason.steward`) never is — user decision, 2026-09-04;
  - the constraint that shaped it: rows can never be hard-deleted, because
    `sync_op.device_session_id` is a non-null FK, so the list cleanup in
    `frontend/src/lib/admin/people.ts::partitionDevices` and the person page's "Signed out
    before" disclosure is presentational;
  - the sibling defect the fix surfaced and closed with it: `AdminPersonOut.device_count`
    counted revoked rows, so `/admin` advertised devices nobody could use — now
    `people/service.py::live_device_count`, shared with `has_live_device` and
    `removal_impact`;
  - the two things deliberately not done: no "sign out and forget this device" affordance, and
    no server-side cap on the devices endpoint.
- If the file's "Human notes" section or the `FUTURE-IDEAS.md` cross-references mention any of
  this, leave them alone — nothing here moves an item between files.

## Tests

| Test name | Setup | Expected |
|---|---|---|
| `signing out and back in reuses the same device row` (Playwright, Step 1) | Steward signs in, renames this browser's current device row to a unique label, signs out via `admin-sign-out`, signs back in, returns to the person page | Exactly one live `device-row` carries that label, flagged as the current device, reading "Last used today"; zero `device-previous-row`s carry it |
| `revoking a device locks that device out immediately` (existing, `frontend/e2e/revoke.spec.ts`) | Unchanged from Phase 1 | Still green — the elder's browser still lands on `/needs-link`, and the revoked row is still found behind `device-previous-disclose` |

No new unit tests in this phase; the behaviour is fully covered by Phase 3's backend matrix
and Phase 1's component tests. This phase's job is transport and documentation.

## Verification

```
just lint-web
just test-web
just lint-api
just test-api
just test-e2e
```

`just test-e2e` runs `build-web` then
`npx playwright test --project=desktop-chromium --project=mobile-iphone`. Run it twice: the
new spec shares one Steward with every other spec in a `fullyParallel` run, and a
count-sensitive assertion that slipped in will fail intermittently rather than immediately. If
it flakes, the fix is a tighter filter on the unique label — never a retry, and never an
absolute row count.

Then hand the whole four-phase change to the **qa-boundary-tester** agent per `CLAUDE.md`
§Workflow, pointing it in particular at `auth/sessions.py::adopt_or_create_session` and the
`claim` route: the boundaries worth hammering are a browser with no device cookie, a forged or
truncated one, two people on one cookie, a Steward-revoked row racing a fresh login, and a
claim redeemed on a browser whose row was just adopted.

Final manual pass, in a real browser, before calling the item closed — the full sequence from
the strategy's End-to-End Verification, ending with the Steward's device list holding exactly
one row for the browser they are reading it on.
