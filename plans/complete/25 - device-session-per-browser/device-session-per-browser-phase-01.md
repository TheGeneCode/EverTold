# Plan: Layer B — fold signed-out devices away

## Phase Context

Phase 1 of 4. Nothing precedes it. This phase changes only how the device list is
*presented* (plus one honest-count fix on the server) — no schema, no session behaviour, no
new cookie. It is deliberately shippable on its own: even after Phases 2-4 stop new duplicate
rows from being created, every row that already exists stays in the database forever
(`sync_op.device_session_id` is a non-null FK), so this disclosure is the permanent end-state
presentation, not a stopgap.

See `plans/device-session-per-browser/strategy-device-session-per-browser.md` for the whole
picture. Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan` —
it resumes from its checkpoint.

## Context

`docs/BACKLOG.md` item 8: a Steward who signs out and back in accumulates dead device rows
that nothing can remove, and the admin person page renders every one of them at full weight —
own rename box, own status line — so the device the Steward is reading the page on is buried
under copies of itself. This phase separates live devices from signed-out history, and stops
`/admin`'s people list from advertising a device count that includes devices nobody can use.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Device row shape (`revoked_at: string \| null`) | `frontend/src/lib/api/admin.ts:73-81` (`AdminDevice`) |
| Existing device status copy | `frontend/src/lib/admin/people.ts:76-88` (`lastSeenLabel`, `deviceStatusLabel`) |
| Central copy module | `frontend/src/lib/strings.ts:168-183` (the `admin` device block) |
| Plain-`<details>` disclosure precedent on this very page | `frontend/src/routes/admin/people/[id]/+page.svelte:749-799` (the remove-person block, with its "UX-PRINCIPLES §7 forbids modal confirmations" comment) |
| Edit-field reseeding already wired for `deviceNames` | `frontend/src/lib/admin/reseed.ts::reseedRecord`, called at `+page.svelte:111-121` |
| Live-device counting rule + the "must not drift" contract | `backend/src/evertold/people/service.py:719-740` (`has_live_device`) and `:665-668` (`removal_impact`) |
| Component-test harness for this page | `frontend/src/lib/admin/personPage.svelte.test.ts` |
| Pure-helper test file | `frontend/src/lib/admin/people.test.ts` (has a `device(...)` factory, see `describe('deviceStatusLabel')` at :349) |

## Approach

Split the fetched `devices` array into `live` (`revoked_at === null`) and `previous` in a
pure, unit-testable helper next to `deviceStatusLabel`, then render `live` exactly as the
page renders devices today and `previous` inside one collapsed `<details>` carrying no
controls — a signed-out row cannot be renamed or re-revoked, so offering either is noise. The
server keeps returning every row: this is presentation, and the endpoint stays a complete
audit view (a server-side cap was considered and rejected — see the strategy's Stack
Decisions).

Two honesty fixes ride along because they are the same defect wearing different clothes.
`AdminPersonOut.device_count` (`api/admin.py:198`) is `len(list_devices(...))`, which counts
revoked rows, so `/admin` tells the Steward "7 devices" for a person holding one — while
`removal_impact.device_count` counts live rows only and `has_live_device`'s own docstring
promises "the two must not drift". Both get a single shared `live_device_count`. And
`strings.admin.deviceRevoked` reads "Signed out by you", which is false for the ordinary case
this whole feature is about — the person signing themselves out — so it becomes "Signed out".

## Implementation Steps

**Model profile:** 0 opus · 6 sonnet · 0 haiku

### Step 1 — Copy for the two lists

**Model:** sonnet — small, but the wording is user-facing and must match the file's voice.

`C:\Users\localuser\dev\evertold\frontend\src\lib\strings.ts`, inside the `admin` object, in the
device block at lines 168-183.

- Change `deviceRevoked: 'Signed out by you'` to `deviceRevoked: 'Signed out'`. It appears on
  every revoked row, and most revoked rows are the person's own sign-out, not the Steward's
  doing. (`revokeExplain`, `revokeCurrent` and the rest of the block are untouched.)
- Add, immediately after `noDevices`:

```ts
		/** Shown where the device list would be when every row is a signed-out one. */
		noLiveDevices: 'No device signed in right now.',
		/** Summary line of the collapsed history disclosure. Count is always >= 1 when shown. */
		devicesPrevious: (count: number) =>
			count === 1 ? 'Signed out before (1)' : `Signed out before (${count})`,
```

Leave `noDevices: "They haven't opened their link yet."` exactly as it is — it still means
"this person has never had a device at all".

### Step 2 — `partitionDevices`

**Model:** sonnet — a pure helper plus its units, modelled on the file's existing shape.

`C:\Users\localuser\dev\evertold\frontend\src\lib\admin\people.ts` — add directly below
`deviceStatusLabel` (which ends at line 88):

```ts
/** A device list split for display: what the person can use now, and what is history. */
export interface PartitionedDevices {
	live: AdminDevice[];
	previous: AdminDevice[];
}

/**
 * Split the device list into live devices and signed-out history.
 *
 * A revoked row can never come back and cannot be renamed or revoked again, so it belongs
 * behind a disclosure rather than inline — `BACKLOG.md` item 8. The server keeps returning
 * every row (it is the audit view, and `sync_op.device_session_id` means none of them can
 * ever be deleted); this is a presentation split and nothing more.
 *
 * Order is preserved from the server, which sorts newest-created first
 * (`people/service.py::list_devices`), so each list stays newest-first.
 */
export function partitionDevices(devices: readonly AdminDevice[]): PartitionedDevices {
	return {
		live: devices.filter((device) => device.revoked_at === null),
		previous: devices.filter((device) => device.revoked_at !== null)
	};
}
```

`AdminDevice` is already imported at the top of the file for `lastSeenLabel`; do not add a
second import.

Add a `describe('partitionDevices')` block to
`C:\Users\localuser\dev\evertold\frontend\src\lib\admin\people.test.ts` reusing the existing
`device(...)` factory (see the `deviceStatusLabel` block at :349). Cases from the Tests table
below.

### Step 3 — Split the device section

**Model:** sonnet — a contained markup change, but it must not disturb the rename plumbing.

`C:\Users\localuser\dev\evertold\frontend\src\routes\admin\people\[id]\+page.svelte`.

In the `<script>` block, add next to the other `$derived` values (near `const grantable =
$derived(...)`, line ~124):

```ts
	const shownDevices = $derived(partitionDevices(devices));
```

and add `partitionDevices` to the existing named import from `$lib/admin/people` (lines
121-126, alongside `deviceStatusLabel`).

**Do not touch `refresh()`.** `reseedRecord` at lines 111-121 keeps being fed the full
`personDevices` array; feeding it only the live subset would drop a rename key the moment an
unrelated refresh happened. `deviceNames` holding entries for rows that are no longer
rendered is harmless.

Replace the device `<section>` body (lines 672-727, from `<h2 …>{strings.admin.devicesHeading}</h2>`
through the closing `</section>`) with:

- The same `<h2>`.
- `{#if devices.length === 0}` → the existing `<p data-testid="device-empty">{strings.admin.noDevices}</p>`.
- `{:else}` →
  - `{#if shownDevices.live.length === 0}` → `<p data-testid="device-none-live">{strings.admin.noLiveDevices}</p>`
  - `{:else}` → the existing `<ul>` / `<li data-testid="device-row">` markup **verbatim**,
    iterating `shownDevices.live` instead of `devices`. Every control inside it is kept:
    the rename input (`data-testid="device-name"`), the rename button
    (`data-testid="device-rename-save"`), the `device-renamed` confirmation, the
    `deviceStatusLabel(device)` line, the `device.is_current` note, and the revoke button
    (`data-testid="device-revoke"`) with `revokeExplain`. Because the list is now live-only,
    the `{#if device.revoked_at}` / `{:else}` branch around the revoke button collapses to
    just the revoke branch — delete the `device-revoked` span from this list.
  - Then, `{#if shownDevices.previous.length > 0}`, a disclosure modelled on the
    remove-person `<details>` further down the same file (lines 749-799):

```svelte
			<details class="rounded-xl border border-neutral-300 p-4">
				<summary
					class="flex min-h-touch items-center text-lg font-semibold"
					data-testid="device-previous-disclose"
				>
					{strings.admin.devicesPrevious(shownDevices.previous.length)}
				</summary>
				<ul class="mt-4 flex flex-col gap-3">
					{#each shownDevices.previous as device (device.id)}
						<li
							class="flex flex-col gap-1 rounded-xl border border-neutral-300 p-4"
							data-testid="device-previous-row"
						>
							<span class="text-lg">{device.label}</span>
							<span class="text-neutral-700" data-testid="device-revoked">
								{strings.admin.deviceRevoked}
							</span>
						</li>
					{/each}
				</ul>
			</details>
```

A signed-out row carries no controls on purpose: it cannot be renamed (the label is frozen
history) and it cannot be revoked again. `min-h-touch` on the summary keeps the only tappable
thing here at the ≥48px target UX-PRINCIPLES requires; the rows themselves are text.

`frontend/e2e/revoke.spec.ts` asserts `device-revoked` becomes visible right after a revoke;
with the disclosure shut it no longer is. Step 6 updates that spec — this phase must leave
e2e green, since it ships on its own.

### Step 4 — Count only devices that can be used

**Model:** sonnet — three call sites plus a shared helper, no judgment calls left open.

`C:\Users\localuser\dev\evertold\backend\src\evertold\people\service.py`:

Replace `has_live_device` (lines 719-752, ending just before `def list_devices`) with a
counting primitive plus a thin predicate, keeping the existing docstring's reasoning on the
primitive:

```python
def live_device_count(session: Session, person_id: str) -> int:
    """How many devices this person can open Evertold on right now.

    "Live" is `revoked_at IS NULL` and nothing else — deliberately **not** also
    `sessions.py::is_expired`. An elder's session window is long and `last_seen_at` moves on
    every request, so a session that has merely gone quiet is still the phone in their hand;
    counting it as gone would hand the Steward a one-time link nobody needs.

    The single source for every "how many devices" answer: `has_live_device`,
    `removal_impact`'s `device_count`, and `api/admin.py::_admin_person_out`'s. They used to
    be three expressions and the third counted revoked rows too, which is `BACKLOG.md` item 8
    on the people list — a Steward with one phone reading "7 devices".
    """
    return session.execute(
        sa.select(sa.func.count(DeviceSession.id)).where(
            DeviceSession.person_id == person_id,
            DeviceSession.revoked_at.is_(None),
        )
    ).scalar_one()


def has_live_device(session: Session, person_id: str) -> bool:
    """Whether this person can already open Evertold on a device of their own.

    See `live_device_count` for what "live" means and why.
    """
    return live_device_count(session, person_id) > 0
```

In `removal_impact` (lines 665-668), replace the generator expression with
`device_count=live_device_count(session, person_id),`.

`C:\Users\localuser\dev\evertold\backend\src\evertold\api\admin.py` line 198, inside
`_admin_person_out`: replace `device_count=len(service.list_devices(db, person.id)),` with
`device_count=service.live_device_count(db, person.id),`.

`list_devices` itself is unchanged — it stays the complete, revoked-inclusive audit read.

### Step 5 — Tests for both halves

**Model:** sonnet — component tests against an existing mocked harness.

`C:\Users\localuser\dev\evertold\frontend\src\lib\admin\personPage.svelte.test.ts`: add a
`describe('device list')` block. `listDevices` is already in the `vi.mock('$lib/api/admin')`
factory at the top of the file, so resolve it with the fixtures the Tests table names and
assert on the testids from Step 3.

`C:\Users\localuser\dev\evertold\backend\tests\test_admin_api.py`: add the two `device_count`
cases from the Tests table to the `# --- devices ---` region (line 244). `_second_device(app_db,
person_id=..., revoked=True)` at line 34 already builds a revoked row without disturbing the
client's own session cookie — use it. Then run the whole backend suite: any existing
assertion that expected `device_count` to include revoked rows was asserting the bug, and
should be corrected to the live count with a one-line comment saying so.

### Step 6 — Keep the revoke e2e spec green

**Model:** sonnet — small, but getting the assertion order wrong makes the spec flaky.

`C:\Users\localuser\dev\evertold\frontend\e2e\revoke.spec.ts`, the block at lines 21-26. After
`page.getByTestId('device-revoke').first().click()`, the revoked row moves out of the inline
list and into the shut disclosure, so `device-revoked` is no longer visible. Replace the
single assertion with:

```ts
	await page.getByTestId('device-revoke').first().click();

	// The revoked row leaves the live list and lands in the signed-out disclosure
	// (BACKLOG item 8): the Steward's list shows devices they can act on, history is folded.
	await expect(page.getByTestId('device-row')).toHaveCount(0);
	await page.getByTestId('device-previous-disclose').click();
	await expect(page.getByTestId('device-revoked').first()).toBeVisible();
```

Everything after it — the elder's browser landing on `/needs-link` — is the point of the spec
and stays exactly as it is.

## Tests

| Test name | Setup | Expected |
|---|---|---|
| `partitionDevices` splits live from revoked | Three devices: revoked, live, revoked | `live` has 1 entry, `previous` has 2 |
| `partitionDevices` preserves server order | Four devices in a known newest-first order, alternating revoked | Each list is in the same relative order it arrived in |
| `partitionDevices` handles an all-live list | Two live devices | `live.length === 2`, `previous` is `[]` |
| `partitionDevices` handles an empty list | `[]` | Both lists `[]` (no crash, no undefined) |
| person page renders a live device inline and a revoked one behind the disclosure | `listDevices` resolves one live + one revoked device | Exactly one `device-row`; `device-previous-disclose` shows "Signed out before (1)"; exactly one `device-previous-row` |
| person page hides the disclosure when nothing is revoked | `listDevices` resolves two live devices | Two `device-row`s, `device-previous-disclose` absent |
| person page shows `noLiveDevices` when every row is revoked | `listDevices` resolves one revoked device | No `device-row`; `device-none-live` visible with `strings.admin.noLiveDevices`; `device-previous-disclose` visible |
| person page still shows the never-had-a-device empty state | `listDevices` resolves `[]` | `device-empty` visible with `strings.admin.noDevices`; no disclosure |
| a revoked device row offers no rename control | `listDevices` resolves one revoked device | No `device-name` input and no `device-rename-save` button anywhere on screen |
| `device_count` ignores a revoked device | Steward + a journaler with one live and one revoked device (`_second_device(..., revoked=True)`) | `GET /api/admin/people` reports `device_count == 1` for that person |
| `device_count` matches `removal_impact` | Same fixture | The person's `device_count` from the people list equals `GET /api/admin/people/{id}/removal-impact`'s `device_count` |

Shared fixtures: `frontend/src/lib/admin/people.test.ts`'s local `device(...)` factory;
`frontend/src/lib/admin/personPage.svelte.test.ts`'s `vi.mock('$lib/api/admin')` block;
`backend/tests/test_admin_api.py::_second_device` and the shared `client` / `app_db` fixtures
from `backend/tests/conftest.py`.

## Verification

```
just lint-web
just test-web
just lint-api
just test-api
just test-e2e
```

`just test-api` runs `cd backend && uv run pytest -x -q -n auto`; `just test-web` runs
`cd frontend && npm run test:unit -- --run`; `just lint-web` runs `npm run lint && npm run
check` (Prettier + ESLint + `svelte-check`). Do not hand-fix formatting — `just fix-web` and
`just fix-api` own that.

Manual smoke: `just dev-api` and `just dev-web`, sign in as the Steward, open
`/admin/people/<their id>`, sign out and back in once so a revoked row exists, and confirm the
page shows one live row with its rename box plus a shut "Signed out before (1)" disclosure —
and that `/admin`'s people list says "1 device", not "2 devices".

`just test-e2e` runs `npx playwright test --project=desktop-chromium --project=mobile-iphone`
after `build-web`; it is in the gate for this phase because `revoke.spec.ts` is the one spec
Step 3 can break, and this phase ships alone.

Then hand the change to the **qa-boundary-tester** agent per `CLAUDE.md` §Workflow — the
boundaries here are the four states of the device list (none, all live, all revoked, mixed)
and a `device_count` of exactly zero versus exactly one.
