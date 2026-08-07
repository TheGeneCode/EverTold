## Notes for future plans (from phase 6)

- **The Steward's own address/toggle write path is `PATCH /api/admin/people/{id}/contact`**
  (`backend/src/evertold/api/admin.py::patch_person_contact`, schema `AdminContactPatch`) —
  set-only via `model_fields_set`, mirroring `PATCH /api/auth/me` and `PATCH /api/me/notifications`
  exactly. This phase's elder-facing settings sheet should keep using the existing self-service
  routes (`saveMyEmail` / `GET,PATCH /api/me/notifications`) — do not add a third write path for
  the same three toggle columns.
- **`frontend/src/lib/admin/people.ts` now exports `daysSince(value, now?)` and `formatDate(value)`**
  as the shared relative-day building blocks (`lastSeenLabel` and `emailHealth.ts::jobStatusLabel`
  both use them). If this phase needs "how long ago" phrasing anywhere elder-facing, reuse these
  rather than a third day-bucketing implementation.
- **`AdminPersonOut`/`AdminPerson` now always carries `nudge`/`digest`/`answered`** alongside
  `email` — any new fixture or mock building a full person object needs all three, not just the
  address field.

# Plan: Email & Notifications — Phase 7: Elder-Facing UI & End-to-End

## Phase Context

Phase 7 of 7. Every email now sends, and the Steward can drive and diagnose it. What is missing is
everything the *recipient* sees: a way to change their mind in settings, a page that honours the
unsubscribe link, and — the one gap that would otherwise make every deep link useless — somewhere
kind to land when a nudge is opened on a device that has no session. This phase closes those and
proves the whole feature with a Playwright run against the dev mailbox.

Run this after `email-notifications-phase-05.md` and `email-notifications-phase-06.md` are complete
and all their tests pass. Strategy index:
`plans/11 - email-notifications/strategy-email-notifications.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Boot gate + the never-redirect list (`/join` is the precedent) | `frontend/src/lib/session.ts::decideBootRoute`, `frontend/src/routes/+layout.svelte` |
| Existing address capture + copy to echo | `frontend/src/routes/join/+page.svelte`, `frontend/src/lib/strings.ts` `join.emailPrompt/emailLabel/emailSave/emailSkip` |
| Self-service address write (already exists — do not add a second) | `frontend/src/lib/api/auth.ts::saveMyEmail` → `PATCH /api/auth/me` |
| Settings sheet (native `<dialog>`, autosave, no Save button) | `frontend/src/lib/components/SettingsSheet.svelte` |
| Journaler shell that already mounts it | `frontend/src/routes/(journaler)/+layout.svelte:222` |
| Viewer shell that does **not** yet | `frontend/src/routes/(viewer)/+layout.svelte` |
| Preferences + unsubscribe endpoints | `GET/PATCH /api/me/notifications`, `POST /api/unsubscribe` (phase 3) |
| Dev mailbox read route for the spec | `GET /api/dev/mailbox` behind `EVERTOLD_DEV_MAILBOX_API=1` (phase 1) |
| Deep-link targets | `/write?prompt=<id>`, `/read/<id>`, `/feed`, `/unsubscribe#<token>` |
| Playwright actors and global setup | `frontend/e2e/steward.ts`, `viewer.ts`, `journaler.ts`, `global-setup.ts` |
| Closest existing specs to model on | `frontend/e2e/viewer-family-loop.spec.ts`, `viewer-landing.spec.ts`, `device-handover.spec.ts` |
| a11y pass that new routes must survive | `frontend/e2e/a11y.spec.ts` |

## Approach

The boot gate is the interesting part. Today `decideBootRoute` sends every signed-out visitor to
`/login` — a Steward password screen. An 84-year-old tapping "Answer this question" in a nudge on a
device whose session was revoked would land on a password prompt, which UX-PRINCIPLES §15 rules out
outright and §14 requires to offer a way out. So signed-out arrivals on elder-facing paths route to
a new `/needs-link` page that explains, warmly, that this device needs a new link and who to ask.
`/login` stays reachable at its own URL for the Steward. `/unsubscribe` joins `/join` on the
never-redirect list, because it must work with no session at all and no app behind it.

Notification settings go into the existing `SettingsSheet` rather than a new route, and the sheet is
mounted in the Viewer shell for the first time — it already carries text size, refresh and sign-out,
all of which a Viewer should have had anyway. Everything autosaves on change (§11): no Save button,
no unsaved-changes modal, and a failure shows a quiet inline line rather than a dialog (§13).

The Playwright spec is the phase's proof: a Steward creates Ruth with an address, Mary publishes
something Ruth can read, the digest sweep and email worker run, the spec reads the dev mailbox over
`GET /api/dev/mailbox`, follows the digest's entry link, and reads the story.

## Implementation Steps

### Step 1 — Boot routing for signed-out deep links

**Model:** opus — a routing guard that decides what an elder sees when a link fails. Getting it
wrong either strands them on a password screen or lets an unauthenticated route through.

Modify `frontend/src/lib/session.ts`:

```typescript
export type BootRoute = { kind: 'stay' } | { kind: 'redirect'; to: '/setup' | '/login' | '/needs-link' };

/** Paths that must render for a signed-out visitor, whatever the instance's state. */
const PUBLIC_PATHS = ['/join', '/unsubscribe', '/needs-link', '/login', '/setup'] as const;
```

In `decideBootRoute`, replace the trailing `/login` redirect with:

```typescript
	// Set up but signed out. A Steward belongs on /login; anybody else got here by opening a
	// link in an email on a device whose session is gone, and a password screen is the one
	// thing an elder must never be shown (UX-PRINCIPLES §15). /needs-link explains and names
	// who to ask instead (§14: always a way out).
	if (PUBLIC_PATHS.some((path) => pathname === path || pathname.startsWith(`${path}/`))) {
		return { kind: 'stay' };
	}
	return { kind: 'redirect', to: '/needs-link' };
```

Keep the existing `/join` early return — it is documented as "never redirected away from, whatever
the state" and that is a stronger rule than membership in this list.

Add tests to the existing `frontend/src/lib/session.test.ts` rather than a new file.

### Step 2 — The claim-refresh page

**Model:** sonnet — one small page, and the copy is specified below.

Create `frontend/src/routes/needs-link/+page.svelte`:

- Fetches the help contact the shells already use (`frontend/src/lib/api/*` — reuse whatever
  `(viewer)/+layout.svelte` calls for its `help-footer`; do **not** add a second endpoint) and shows
  "Need help? Call ⟨Steward⟩" as a `tel:` link when a number exists, plain text otherwise.
- Copy, added to `strings.ts` as a new top-level `needsLink` block:
  - title: `"This device needs a new link"`
  - body: `"Links keep you signed in on one device, and this one has run out. It only takes a moment to get another."`
  - action: `(steward: string) => `Ask ${steward} for a new link`` — text, not a button that does
    nothing.
  - A quiet `"Are you the helper? Sign in"` link to `/login` at the bottom, so a Steward who lands
    here is not stuck.
- Single primary message, ≥18px, no imagery (§7, §1, §3).
- `data-testid="needs-link"`.

### Step 3 — The unsubscribe page

**Model:** opus — it acts on load without a session and must not leak who the token belongs to.

Create `frontend/src/lib/api/unsubscribe.ts` with
`applyUnsubscribe(token: string, kind: string): Promise<{ ok: boolean }>` over `request`.

Create `frontend/src/routes/unsubscribe/+page.svelte`:

- Reads the token from `window.location.hash` (stripping the leading `#`) and `kind` from
  `page.url.searchParams`, defaulting to `'all'`. The hash placement is deliberate and matches
  `/join` — restate that in a file-head comment.
- POSTs once on mount, guarded by a `done` flag so an effect re-run cannot double-submit.
- Shows one of three states and nothing else: working, done, or "we could not do that — the link
  may be from an old email; you can also change this in Settings". **The done state must never name
  the person or the address**: an email gets forwarded, and a stranger opening the link must not
  learn whose it was. Put that reasoning in a comment — it is the kind of thing a later "helpful"
  edit undoes.
- An "Actually, keep sending these" link that turns the same kind back on **only when the visitor
  has a session** (it calls `PATCH /api/me/notifications`, which is authenticated). Signed out, show
  instead: "You can turn these back on in Settings any time." There is deliberately no
  unauthenticated re-subscribe path — phase 3's route can only ever turn things off.
- `data-testid`s: `unsubscribe-working`, `unsubscribe-done`, `unsubscribe-failed`.

### Step 4 — Preferences in the settings sheet

**Model:** sonnet — an addition to an existing component with an established autosave pattern.

Create `frontend/src/lib/api/prefs.ts`: `fetchMyPrefs()` / `saveMyPrefs(patch)` over
`GET`/`PATCH /api/me/notifications`, with an exported `NotificationPrefs` interface. Omit unsent
keys from the PATCH body, matching `admin.ts`'s convention.

Modify `frontend/src/lib/components/SettingsSheet.svelte`, adding a "Keeping in touch" block below
the text-size block:

- Loads prefs when the dialog opens (alongside the existing `readTextSize()` call), never at module
  load — a signed-out render must not fire an authenticated request.
- An email field seeded from the prefs response's `email`, saved through the **existing**
  `saveMyEmail` on blur/change. Label reuses `strings.join.emailLabel` ("Your email (optional)") so
  the words are identical to the ones they saw when they claimed. An empty field clears the address,
  which is the "actually, don't email me" path `PATCH /api/auth/me` already implements.
- Three checkboxes, ≥48px targets, each autosaving on change. When no address is set they render
  disabled with the line "Add an email above and we'll be able to send these." — teaching rather
  than silently doing nothing.
- Failures set a quiet inline message (`strings.errors.offline` on `ApiError.status === 0`), never a
  dialog (§13).
- `data-testid`s: `settings-email`, `settings-notify-nudge`, `settings-notify-digest`,
  `settings-notify-answered`, `settings-notify-error`.

Modify `frontend/src/routes/(viewer)/+layout.svelte` to mount `SettingsSheet` and add a settings
button to the header, mirroring `(journaler)/+layout.svelte:67` exactly — same label, same
placement, same `data-testid="settings-open"` (§10: same button, same place, every screen).

Hide the nudge checkbox for a person with no journal of their own: a Viewer is never nudged, and a
toggle that does nothing is worse than no toggle. Decide it from the same cached auth the shells
already read (`$lib/sync/session::readAuth` → `journal_id !== null`).

Add the `strings.settings.*` block: `notifyHeading` ("Keeping in touch"), `notifyNudges` ("Tell me
when there's a new question"), `notifyDigest` ("Send me a weekly note about new stories"),
`notifyAnswers` ("Tell me when someone answers my question"), `notifyNeedsEmail`, `notifySaved`.

### Step 5 — Playwright: the digest loop

**Model:** opus — a multi-actor e2e whose flakiness would be blamed on the feature; the mailbox
poll and the worker triggers have to be deterministic.

Create `frontend/e2e/email-digest.spec.ts`, modelled on `viewer-family-loop.spec.ts`:

1. Steward creates Mary (Journaler) and Ruth (Viewer, with an address), puts Ruth in Mary's default
   audience, and emails Ruth her invite link from `/admin/people/<id>` (`link-send-email`).
2. Read `GET /api/dev/mailbox` until the link mail appears; extract the `/join#<token>` URL from its
   `text` part; Ruth's browser context opens it and lands in the feed.
3. Mary claims her own link and publishes an entry with a distinctive title.
4. Trigger the sweeps. **Do not `waitForTimeout` on the schedulers** — the e2e server runs with
   `EVERTOLD_MAIL_ENABLED=1`, `EVERTOLD_DEV_MAILBOX=1`, `EVERTOLD_DEV_MAILBOX_API=1`,
   `EVERTOLD_CADENCE_ENABLED=0`, `EVERTOLD_DIGEST_ENABLED=0` and a digest hour already past, and the
   spec drives the ticks explicitly. Add a dev-only trigger to `backend/src/evertold/api/dev.py`
   (same `EVERTOLD_DEV_MAILBOX_API` gate, same warning docstring):

   ```python
   @router.post("/run-jobs")
   def run_jobs(db: DbDep) -> dict[str, int]:
       """Run the digest sweep and the email worker once, synchronously.

       Exists so the e2e suite is driven by assertions rather than by sleeps. Behind the same
       flag as the mailbox route, and equally unfit for production.
       """
   ```

5. Poll the mailbox for the `digest` message (`expect.poll` with a bounded timeout, never a bare
   sleep), assert its subject is the one-story wording, extract the `/read/<id>` link.
6. Ruth's context navigates to that URL and sees Mary's title on the reading view.
7. Assert the **never-empty rule** in the same spec: run the jobs again with no new entries and
   assert the mailbox message count is unchanged (both the ISO-week dedupe and the empty rule hold).
8. Assert unsubscribe end to end: extract the digest's unsubscribe URL, open it in a **fresh context
   with no cookies**, expect `unsubscribe-done`, then sign back in as Ruth and expect
   `settings-notify-digest` unchecked.

Update `frontend/playwright.config.ts` (or `frontend/e2e/global-setup.ts`, wherever the backend's
env is set) with the five env vars above. Add `/needs-link` and `/unsubscribe` to the route list in
`frontend/e2e/a11y.spec.ts`.

### Step 6 — Docs

**Model:** haiku — documentation only, no logic.

- `README.md`: an "Email" section — optional per person and per instance, what each `SMTP_*` key
  does, how to run with the dev mailbox, and where dead letters surface.
- `docs/ARCHITECTURE.md`: mark phase 11 delivered in the roadmap section (~line 405); add
  `/needs-link` and `/unsubscribe` to the routes list; note the boot-gate change (signed-out
  non-Steward arrivals no longer reach `/login`).
- `docs/UX-PRINCIPLES.md`: no change — this phase conforms to it rather than extending it. State
  that explicitly in the commit body so a reviewer does not go looking.
- `GLOSSARY.md`: add **Nudge**, **Digest** and **Answered notice** with one-line definitions, and
  note that elder-facing copy says "question", never "prompt", in email exactly as on screen.

## Tests

Frontend units (Vitest), beside the modules they test:

| Test file | Test | Expected |
|---|---|---|
| `frontend/src/lib/session.test.ts` | `signed-out deep link routes to /needs-link` | `/write?prompt=x` → redirect `/needs-link` |
| | `signed-out /login still stays` | `stay` |
| | `signed-out /unsubscribe stays` | `stay` |
| | `/join still stays before setup` | `stay` (existing behaviour unbroken) |
| | `unfinished setup still wins over /needs-link` | `/setup` |
| `frontend/src/lib/api/prefs.test.ts` | `saveMyPrefs omits keys the caller did not supply` | Body is exactly `{"digest":false}` |
| `frontend/src/lib/api/unsubscribe.test.ts` | `applyUnsubscribe posts token and kind` | `POST /api/unsubscribe` with both |
| `frontend/src/lib/components/settingsSheet.svelte.test.ts` | `loads prefs when opened, not on mount` | No fetch while `open` is false |
| | `saves a toggle on change with no Save button` | One PATCH; no button labelled Save in the DOM |
| | `disables the toggles when there is no address` | All three `disabled`; the teaching line is present |
| | `hides the nudge toggle for a Viewer` | `settings-notify-nudge` absent when `journal_id` is null |
| | `shows a quiet inline error, never a dialog` | `settings-notify-error` present; no `role="alertdialog"` |
| `frontend/src/routes/unsubscribe/+page.svelte` via `unsubscribePage.svelte.test.ts` | `posts once on mount` | Exactly one call even after a re-render |
| | `reads the token from the hash, not the query` | Token from `#tok`; query `kind` used for the kind |
| | `never names the person` | Done state contains no email address and no display name |
| | `shows the failed state for a rejected token` | `unsubscribe-failed` |
| `frontend/src/routes/needs-link/+page.svelte` via `needsLinkPage.svelte.test.ts` | `renders a tel: link when a phone exists` | `href^="tel:"` |
| | `renders plain text with no phone` | No `tel:`; still names the Steward |

Playwright (`frontend/e2e/email-digest.spec.ts`):

| Test | Setup | Expected |
|---|---|---|
| `steward emails an invite and Ruth claims it` | Dev mailbox on | Mailbox has a `link` message; Ruth reaches `/feed` |
| `Ruth gets a digest link and lands on the entry` | Mary publishes; jobs run | Digest mail exists; following its entry link shows Mary's title |
| `no second digest is sent the same week` | Jobs run again, nothing new | Mailbox count unchanged |
| `an empty week sends nothing` | Fresh Viewer with a grant and no entries | No digest addressed to them |
| `unsubscribe works with no session` | Fresh context, digest's unsubscribe URL | `unsubscribe-done`; Ruth's `settings-notify-digest` is unchecked afterwards |
| `a nudge deep link on a signed-out device explains itself` | New context, open `/write?prompt=x` | `needs-link` visible; **no** password field on the page |
| `a11y` (in `a11y.spec.ts`) | `/needs-link`, `/unsubscribe` | axe-core pass with no violations |

## Verification

```powershell
cd frontend; npm run test:unit
cd frontend; npm run lint; npm run check
cd frontend; npx playwright test e2e/email-digest.spec.ts e2e/a11y.spec.ts
cd frontend; npx playwright test
uv run --directory backend pytest -q -n auto
uv run --directory backend ruff check src tests
```

Full-feature manual pass — run the strategy index's **End-to-End Verification** list in
`plans/11 - email-notifications/strategy-email-notifications.md`, including its final item: turn
email off entirely and confirm every screen and every flow still works with zero addresses on file.
