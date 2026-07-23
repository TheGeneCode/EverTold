# Plan: Accounts & claim links — Phase 4: Steward admin — people, links, devices

## Phase Context

Phase 4 of 5. Phases 1–2 built the account backend; phase 3 built the API client, the boot
gate, and the `/setup`, `/login`, `/join` screens.

This phase builds the Steward's working area: the people list with create-Journaler and
create-Viewer flows, and a per-person page for issuing/re-issuing links (URL + copy button +
QR) and listing/revoking device sessions. Audiences and the standing default audience are
phase 5, along with the Playwright journeys.

Run this after `accounts-claim-links-phase-03.md` is complete and all its tests pass.
Stack decisions live in `plans/accounts-claim-links/strategy-accounts-claim-links.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, re-run
`/implement-plan` — it resumes from its checkpoint file.

## Context

Everything the family does flows through the Steward: elders never touch account management,
so if the Steward cannot create Grandma and hand her a link in under a minute, the product
does not work. This is the screen that makes the phase-2 admin API usable by a human.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Typed request helper + `ApiError` | `frontend/src/lib/api/client.ts` (phase 3) |
| Copy | `frontend/src/lib/strings.ts` — every new string goes here |
| Boot gate (already routes signed-in Stewards here) | `frontend/src/routes/+layout.svelte` |
| Admin API surface being consumed | `backend/src/evertold/api/admin.py` (phase 2) |
| Touch/type tokens | `frontend/src/routes/layout.css` (`@theme` vars), `min-h-touch-lg` |
| Pure-logic/I-O split | `frontend/src/lib/health.ts`, `frontend/src/lib/session.ts` |
| Existing page shape | `frontend/src/routes/+page.svelte` |

## Approach

`lib/api/admin.ts` mirrors the phase-2 endpoints one-to-one; `lib/admin/people.ts` holds the
pure presentation logic (role labels, link-state copy, last-seen phrasing) so it is
unit-testable without a DOM — the same split that keeps `describeHealth` testable.

The single most important UI rule here: **the raw claim URL exists in exactly one response,
at issue time.** The page must therefore surface it immediately and unmistakably (large,
selectable, one-tap copy, QR below it) and be explicit that re-issuing produces a new link
and kills the old one. A Steward who navigates away without copying must re-issue — the UI
says so plainly rather than pretending the link can be recovered.

UX-PRINCIPLES §22 permits the admin area to be denser than elder screens, but type and
contrast rules still bind: ≥18px body, ≥48px targets, visible focus rings, no gray-on-gray.

Rejected: a client-side QR library (the strategy chose server-side `segno`; an npm QR
dependency would also mean the token is rendered by third-party code) and a modal-based
create flow (modals are hostile to keyboard operability and to the iPhone viewport the e2e
suite already tests).

## Implementation Steps

### Step 1 — `frontend/src/lib/api/admin.ts` (new)
**Model:** sonnet — a whole new file of fully specified wrappers, backed by phase-5 e2e.

Mirror each phase-2 schema with a comment naming its backend counterpart, as `health.ts` does.

```ts
/** Mirrors `AdminPersonOut` in backend/src/evertold/api/schemas.py. */
export interface AdminPerson {
	id: string;
	display_name: string;
	is_steward: boolean;
	email: string | null;
	role: 'steward' | 'journaler' | 'viewer';
	journal_id: string | null;
	device_count: number;
	latest_link_state: 'active' | 'used' | 'expired' | null;
}

/** Mirrors `LinkOut` — deliberately carries NO token and NO url. */
export interface AdminLink {
	id: string;
	purpose: 'claim' | 'invite';
	state: 'active' | 'used' | 'expired';
	created_at: string;
	expires_at: string;
	used_at: string | null;
}

/** Mirrors `IssuedLinkOut`. The only shape that ever carries a live url. */
export interface IssuedLink {
	id: string;
	purpose: 'claim' | 'invite';
	url: string;
	expires_at: string;
}

/** Mirrors `DeviceOut`. */
export interface AdminDevice {
	id: string;
	label: string;
	created_at: string;
	last_seen_at: string;
	revoked_at: string | null;
	is_current: boolean;
}

export function listPeople(fetchFn?: typeof fetch): Promise<AdminPerson[]>;
export function createJournaler(input: { display_name: string; email?: string }):
	Promise<{ person: AdminPerson; link: IssuedLink }>;
export function createViewer(input: {
	display_name: string; journal_id: string; audience_ids: string[]; email?: string;
}): Promise<{ person: AdminPerson; link: IssuedLink }>;
export function listLinks(personId: string): Promise<AdminLink[]>;
export function issueLink(personId: string, purpose: 'claim' | 'invite'): Promise<IssuedLink>;
export function listDevices(personId: string): Promise<AdminDevice[]>;
export function revokeDevice(deviceId: string): Promise<void>;
export function qrUrl(url: string): Promise<string>;
```

`qrUrl` POSTs `{url}` to `/api/admin/links/qr`, reads the SVG as text, and returns an
`encodeURIComponent`-based `data:image/svg+xml,...` URI for direct use in `<img src>`. Do not
use `URL.createObjectURL` — the object URL would need manual revocation and leaks on
re-render.

### Step 2 — `frontend/src/lib/admin/people.ts` (new)
**Model:** sonnet — pure functions with a direct Vitest backstop.

```ts
export function roleLabel(person: AdminPerson): string;
/** 'Link active until 3 August' | 'Link already used' | 'Link expired' | 'No link yet' */
export function linkStatusLabel(link: AdminLink | null, now?: Date): string;
/** 'Last used today' | 'Last used yesterday' | 'Last used on 2 August' | 'Never used' */
export function lastSeenLabel(device: AdminDevice, now?: Date): string;
export function deviceStatusLabel(device: AdminDevice): string;
/** Sorts: Journalers first, then Viewers, then the Steward; alphabetical within each. */
export function sortPeople(people: AdminPerson[]): AdminPerson[];
```

All of these take an injectable `now` so tests need no clock mocking. Dates render via
`Intl.DateTimeFormat` with `{ day: 'numeric', month: 'long' }` — no date library.

Every returned string comes from `strings.admin.*`; these functions choose which one, they do
not author copy.

### Step 3 — Copy in `frontend/src/lib/strings.ts`
**Model:** haiku — bulk mechanical additions; a missing key fails `svelte-check`.

```ts
	admin: {
		title: 'Your family',
		addJournaler: 'Add someone who writes',
		addViewer: 'Add someone who reads',
		nameLabel: 'Their name',
		emailLabel: 'Their email (optional)',
		journalLabel: 'Whose journal can they read?',
		audiencesLabel: 'Which group are they in?',
		create: 'Create and make a link',
		creating: 'Creating…',
		roleSteward: 'Helper',
		roleJournaler: 'Writes their journal',
		roleViewer: 'Reads the journal',
		noPeople: 'No one yet. Add the person whose stories you want to keep.',
		linkHeading: 'Their link',
		linkExplain:
			'Send this to them however you normally talk — text, WhatsApp, email — or let them scan the code. It works once.',
		linkOnlyShownNow:
			"Copy it now. For safety we don't keep the link — if you lose it, make a new one.",
		copy: 'Copy link',
		copied: 'Copied',
		issue: 'Make a link',
		reissue: 'Make a new link',
		reissueWarning: 'Making a new link stops the old one from working.',
		linkActive: (date: string) => `Link works until ${date}`,
		linkUsed: 'Link already used',
		linkExpired: 'Link expired',
		linkNone: 'No link yet',
		qrAlt: 'Scan this code to open the journal',
		devicesHeading: 'Their devices',
		noDevices: "They haven't opened their link yet.",
		lastSeenToday: 'Last used today',
		lastSeenYesterday: 'Last used yesterday',
		lastSeenOn: (date: string) => `Last used on ${date}`,
		deviceRevoked: 'Signed out by you',
		revoke: 'Sign this device out',
		revoking: 'Signing out…',
		revokeExplain: 'They will need a new link to get back in.',
		revokeCurrent: "This is the device you're using right now."
	}
```

### Step 4 — `frontend/src/routes/admin/+page.svelte` (new) — people list
**Model:** sonnet — a list-plus-form screen with named e2e coverage in phase 5.

Layout, top to bottom:

1. `<h1>{strings.admin.title}</h1>`.
2. The people list, rendered from `sortPeople(await listPeople())`. Each row: display name
   (large), `roleLabel`, `linkStatusLabel`, device count, and a link to
   `/admin/people/{id}`. The whole row is one ≥56px tap target — no icon-only buttons
   (UX-PRINCIPLES §8: labels are words).
3. Two create forms, each behind a plain disclosure (`<details>`/`<summary>` with a
   word label — not a hamburger, not a modal): "Add someone who writes" and "Add someone
   who reads".
4. Empty state renders `strings.admin.noPeople` — empty states teach (§18).

Creating a Journaler needs only a name. Creating a Viewer needs a name, a journal
`<select>` (populated from the Journalers in the list), and an audience multi-select —
until phase 5 lands the audiences API in the UI, populate it from
`GET /api/admin/journals/{id}/audiences` and default to the auto-created "Family" audience.

On success, **navigate straight to `/admin/people/{id}` with the freshly issued link passed
in memory** — do not drop the Steward back on the list, because the URL is unrecoverable
after this render. Pass it via a module-level holder in
`frontend/src/lib/admin/issued.svelte.ts` — the **`.svelte.ts` extension is required**, since
runes are only compiled in `.svelte` and `.svelte.ts` files; a plain `.ts` module using
`$state` fails to build:

```ts
/** The most recently issued link, held in memory only between the create screen and the
 *  person screen. Never persisted: the raw token must not reach localStorage or a URL. */
let held = $state<{ personId: string; link: IssuedLink } | null>(null);

export function holdIssued(personId: string, link: IssuedLink): void;
/** Reads and clears. Returns null unless the held link belongs to `personId`. */
export function takeIssued(personId: string): IssuedLink | null;
```

The unit test for `takeIssued` imports from `$lib/admin/issued.svelte` — Vitest resolves it
through the SvelteKit plugin, which is already configured.

`data-testid`s: `admin-people`, `admin-person-row`, `admin-add-journaler`,
`admin-journaler-name`, `admin-journaler-submit`, `admin-add-viewer`, `admin-viewer-name`,
`admin-viewer-journal`, `admin-viewer-submit`.

### Step 5 — `frontend/src/routes/admin/people/[id]/+page.svelte` (new)
**Model:** opus — this screen is where a live credential is displayed and destroyed.

Sections:

**Header** — the person's name and `roleLabel`.

**Link section** —
- If `takeIssued(id)` returned a link, render it prominently: the URL in a large,
  `readonly`, full-width `<input>` (selectable and copyable on iOS, which a `<code>` block is
  not), a ≥56px `strings.admin.copy` button using `navigator.clipboard.writeText` with a
  fallback to `input.select(); document.execCommand('copy')` for older WebKit, and the
  `strings.admin.linkOnlyShownNow` caution directly beneath it.
- Below it, the QR from `qrUrl(link.url)` in an `<img>` at least 200×200 CSS px with
  `alt={strings.admin.qrAlt}`.
- If no fresh link is in hand, render the history from `listLinks(id)` with
  `linkStatusLabel`, plus an `issue`/`reissue` button. Re-issue shows
  `strings.admin.reissueWarning` **before** the tap, as inline text, not a confirm dialog
  (§12: undo over confirm; here the warning is simply always visible).
- After a re-issue, the new URL renders in the prominent form above.

**Devices section** — `listDevices(id)` rendered newest first. Each: `label`,
`lastSeenLabel`, and either `strings.admin.deviceRevoked` or a `revoke` button with
`strings.admin.revokeExplain` beneath. A device with `is_current` also shows
`strings.admin.revokeCurrent`. After a successful revoke, refresh the list in place — no
navigation, no dialog. `noDevices` covers the empty case.

The raw URL must never be written to `localStorage`, `sessionStorage`, the address bar, or a
`console.log`. Add a comment saying so at the top of the component so a later refactor does
not casually add persistence.

`data-testid`s: `person-name`, `link-url`, `link-copy`, `link-qr`, `link-issue`,
`link-reissue`, `link-history-row`, `device-row`, `device-revoke`, `device-revoked`.

### Step 6 — Navigation between admin screens
**Model:** haiku — small, mechanical, fully specified.

Add `frontend/src/routes/admin/+layout.svelte` with a persistent header carrying the app name
and word-labelled links to "Your family" (`/admin`) and "Groups" (`/admin/audiences`,
which phase 5 creates — the link may 404 into SvelteKit's own 404 until then, which is the
documented behaviour for undefined routes). Include a "Sign out" action calling
`logout()` then `goto('/login')`.

Consistent placement is a rule (§10): this header renders identically on every admin screen.

## Tests

Vitest units in `frontend/src/lib/admin/people.test.ts`, alongside the existing
`frontend/src/lib/health.test.ts`. Component behaviour is pinned by the Playwright specs in
phase 5 (no jsdom in this project — `docs/plan-notes.md`).

| Test name | Setup | Expected result |
|---|---|---|
| `roleLabel names a journaler in plain words` | `role: 'journaler'` | `strings.admin.roleJournaler` — no glossary jargon in the output |
| `roleLabel names the steward as the helper` | `is_steward: true` | `strings.admin.roleSteward` |
| `linkStatusLabel reports an active link with its date` | `state: 'active'`, `expires_at` 10 days out | Contains the formatted day and month |
| `linkStatusLabel reports a used link` | `state: 'used'` | `strings.admin.linkUsed` |
| `linkStatusLabel reports an expired link` | `state: 'expired'` | `strings.admin.linkExpired` |
| `linkStatusLabel handles no link at all` | `null` | `strings.admin.linkNone` |
| `linkStatusLabel treats an expiry exactly at now as expired` | `expires_at === now` | `strings.admin.linkExpired` — matches the backend's exclusive boundary |
| `lastSeenLabel says today for a same-day timestamp` | `last_seen_at` 2 hours ago | `strings.admin.lastSeenToday` |
| `lastSeenLabel says yesterday across a midnight boundary` | `last_seen_at` 23:30 yesterday, `now` 00:30 | `strings.admin.lastSeenYesterday` — a calendar-day comparison, not a 24-hour one |
| `lastSeenLabel formats an older date` | 5 days ago | `strings.admin.lastSeenOn` with the formatted date |
| `deviceStatusLabel reports a revoked device` | `revoked_at` set | `strings.admin.deviceRevoked` |
| `sortPeople puts journalers first and the steward last` | Mixed list | Journalers, then viewers, then the steward |
| `sortPeople is alphabetical within a role` | Three journalers out of order | Alphabetical by `display_name` |
| `sortPeople handles an empty list` | `[]` | `[]`, no throw |
| `takeIssued returns the link once and then null` | Set an issued link, read twice | First read returns it, second returns `null` |
| `takeIssued ignores a link issued for another person` | Issued for `p1`, read for `p2` | `null`, and `p1`'s link is still available |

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

Manual smoke (the admin flow end to end, real backend):

```
rm -rf backend/data && just migrate && just serve-prod
```

1. `/setup` → create the Steward → land on `/admin`.
2. "Add someone who writes" → "Grandma" → land on her page with the URL and QR visible.
3. Copy the URL; scan the QR with a phone camera and confirm it resolves to the same URL.
4. Open the URL in a private window → signed in as Grandma.
5. Back in admin, reload her page → her device appears with a label and "Last used today".
6. Revoke it → reload the private window → locked out with the kind copy.
7. "Make a new link" → confirm the warning text is visible *before* the tap, the old URL now
   fails to claim, and the new one works.
8. Repeat step 2 at an iPhone viewport; confirm nothing needs horizontal scrolling and every
   button clears 48px.
