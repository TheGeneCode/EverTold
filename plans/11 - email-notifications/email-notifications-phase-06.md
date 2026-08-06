## Notes for future plans (from phase 5)

- **`EmailJob.kind` now includes `"digest"`** alongside `nudge`/`answered`/`link`. This phase's
  dead-letter/queue admin screen will list rows of every kind through `mail/queue.py::recent,
  dead_letters` — if any kind-label mapping is added for display, remember `digest` too.
- **`mail/producers.py` is still the only module that calls `queue.enqueue`** (now also
  `enqueue_digest`, alongside `enqueue_nudge`/`enqueue_answered`/`enqueue_link_delivery`). This
  phase's "send/re-send a link by email" route should add another producer call there, not a
  direct `queue.enqueue`.
- **A digest job's `dedupe_key` is `f"digest:{person_id}:{iso_year}-W{iso_week:02d}"`** (e.g.
  `digest:abc123:2026-W31`) — distinct shape from `nudge:<prompt_id>` /
  `answered:<entry_id>:<person_id>` / `link:<token_id>`, worth knowing if the admin screen ever
  parses or displays `dedupe_key`.

# Plan: Email & Notifications — Phase 6: Steward Admin Surface

## Phase Context

Phase 6 of 7. Everything sends by now, but the Steward has no way to *use* it: they still hand
claim links over by copying a URL, and a dead-lettered nudge is invisible outside the log. This
phase adds the two Steward conveniences the brief names — send/re-send a claim or invite link by
email, and see email failures — as backend routes plus an admin screen and a button on the person
page. It also gives the Steward the one edit an elder never makes themself: putting an address on a
Journaler's record.

Run this after `email-notifications-phase-03.md` (for `may_send`) and
`email-notifications-phase-04.md` (for `enqueue_link_delivery`). Strategy index:
`plans/11 - email-notifications/strategy-email-notifications.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Router-level `get_current_steward` (a new route here cannot forget the check) | `backend/src/evertold/api/admin.py:58` |
| `IssuedLinkOut` / `LinkOut` serialisers + `_issued_link_out` | `backend/src/evertold/api/admin.py:67,82` |
| Link minting (re-issue invalidates prior unused links) | `backend/src/evertold/auth/links.py::issue_link` |
| Link delivery producer | `backend/src/evertold/mail/producers.py::enqueue_link_delivery` (phase 4) |
| Queue introspection + revival | `backend/src/evertold/mail/queue.py::recent, dead_letters, revive` (phase 1) |
| Transport presence check for the "email is not configured" banner | `backend/src/evertold/mail/transport.py::get_transport` |
| Address validation — do not add `email-validator` | `backend/src/evertold/api/schemas.py::normalize_optional_email` |
| Admin nav (word labels, consistent placement) | `frontend/src/routes/admin/+layout.svelte` |
| Person detail page + the live-credential warning at its head | `frontend/src/routes/admin/people/[id]/+page.svelte` |
| Admin API client style + tests | `frontend/src/lib/api/admin.ts`, `admin.test.ts` |
| Admin view-model style + tests | `frontend/src/lib/admin/people.ts`, `people.test.ts` |
| Copy table | `frontend/src/lib/strings.ts` (`admin.*`) |
| Playwright Steward helper | `frontend/e2e/steward.ts` |

## Implementation Steps

### Step 1 — Backend: send a link by email

**Model:** opus — this route mints a live credential and hands it to an address. Sending to the
wrong person, or to a stale address, is the worst failure in this whole phase.

Add to `backend/src/evertold/api/admin.py`:

```python
@router.post("/people/{person_id}/links/send", status_code=status.HTTP_202_ACCEPTED)
def send_link_by_email(
    person_id: str, payload: LinkSendIn, current: StewardDep, db: DbDep
) -> LinkSendOut:
    """Mint a fresh link and queue it to this person's address.

    Always issues a **new** link rather than re-sending an existing one: the raw token exists
    only in `issue_link`'s return value and is never stored, so there is nothing to re-send.
    That is also the safer behaviour — `issue_link` invalidates the person's prior unused links
    of the same purpose, so an address typed wrong yesterday cannot still be holding a live
    link today.

    202, not 201: the mail is queued, not sent. The Steward sees its state on /admin/email.
    """
```

- 409 with plain-language copy when `person.email` is falsy: "We don't have an email address for
  ⟨name⟩ yet." A Steward has to add one first (Step 3), and a silent no-op would look like success.
- 503 when `get_transport()` is `None`: "Email isn't set up on this server yet." Do not enqueue —
  phase 1's `enqueue` already no-ops, but a 202 there would be a lie.
- `journaler_display_name` for the mail's copy: for `purpose="claim"` it is the person themself; for
  `purpose="invite"` it is the journaler of the journal in the person's first `Grant`. Fall back to
  the person's own name when there is no grant, and comment why — an invite with no grant yet is a
  legitimate mid-setup state, not an error worth blocking on.
- Schemas in `backend/src/evertold/api/schemas.py`:

```python
class LinkSendIn(BaseModel):
    purpose: Literal["claim", "invite"]


class LinkSendOut(BaseModel):
    # Deliberately does NOT echo the URL. The person page already has a route that returns a
    # raw link for the copy/QR flow; this one exists so the Steward never has to handle it,
    # and returning it anyway would put a live credential in a response nobody asked to see.
    queued: bool
    to: str
    link_state: str
```

### Step 2 — Backend: email health

**Model:** sonnet — read-only routes over `mail/queue.py` functions that already exist, with tests.

Add to `backend/src/evertold/api/admin.py`:

```python
@router.get("/email/jobs")
def list_email_jobs(db: DbDep, status_filter: str | None = None, limit: int = 100) -> list[EmailJobOut]:
    """Recent outbound mail, newest first. `status_filter=dead` is the dead-letter view."""


@router.post("/email/jobs/{job_id}/retry")
def retry_email_job(job_id: str, current: StewardDep, db: DbDep) -> EmailJobOut:
    """Put a dead letter back in the queue with a clean slate. 404 if it is not dead —
    reviving a pending job would only reset its backoff."""


@router.get("/email/status")
def email_status(db: DbDep) -> EmailStatusOut:
    """Is email configured at all, and how is the queue doing?"""
```

Schemas:

```python
class EmailJobOut(BaseModel):
    id: str
    person_id: str
    person_display_name: str
    # The address is shown so a Steward can spot a typo, which is the single most common
    # cause of a dead letter. This screen is Steward-only by router-level dependency.
    to: str | None
    kind: str
    status: str
    attempts: int
    due_at: datetime
    sent_at: datetime | None
    error: str | None


class EmailStatusOut(BaseModel):
    # False when neither SMTP nor the dev mailbox is configured. The screen leads with this:
    # "Email isn't set up on this server" explains an empty list far better than an empty list.
    configured: bool
    dev_mailbox: bool
    pending: int
    dead: int
    sent_last_7_days: int
```

`EmailJobOut` never carries `payload` — a `link` job's payload holds a live claim URL, and the whole
point of Step 1 is that the Steward does not handle it.

### Step 3 — Backend: Steward-managed addresses and toggles

**Model:** sonnet — a small extension to an existing serialiser and an existing PATCH shape.

The brief's "Journaler email managed by the Steward if used at all" needs a write path; `PATCH
/api/auth/me` is self-service only and a Journaler will never open it.

- Extend `AdminPersonOut` in `backend/src/evertold/api/schemas.py` with `nudge: bool`,
  `digest: bool`, `answered: bool` (it already carries `email`), populated in
  `admin.py::_admin_person_out` from `mail.prefs.all_preferences`.
- Add:

```python
@router.patch("/people/{person_id}/contact")
def patch_person_contact(
    person_id: str, payload: AdminContactPatch, current: StewardDep, db: DbDep
) -> AdminPersonOut:
    """The Steward's version of `PATCH /api/auth/me` — set-only, same semantics.

    An elder never opens a settings screen to type their own address (UX-PRINCIPLES §15 and
    the whole claim-link design), so this is the only path by which a Journaler gets one.
    """
```

  `AdminContactPatch`: `email: str | None = None` (reusing `normalize_optional_email`),
  `nudge/digest/answered: bool | None = None`; only keys in `model_fields_set` are applied,
  mirroring `api/auth.py::patch_me`.

### Step 4 — Frontend API client

**Model:** haiku — four thin `request()` wrappers plus their types, modelled directly on
`frontend/src/lib/api/admin.ts`.

Create `frontend/src/lib/api/adminEmail.ts` with exported interfaces `EmailJob`, `EmailStatus` and
functions `sendLinkByEmail(personId, purpose)`, `listEmailJobs(statusFilter?)`,
`retryEmailJob(jobId)`, `fetchEmailStatus()`, `patchPersonContact(personId, patch)`. Every call goes
through `request` from `$lib/api/client`. Follow `admin.ts`'s convention of omitting optional keys
from the body entirely rather than sending `null` (there is an existing test asserting exactly
this — `admin.test.ts:69`).

### Step 5 — Frontend view model

**Model:** sonnet — pure functions with a dedicated unit test file, no DOM.

Create `frontend/src/lib/admin/emailHealth.ts`:

- `export function jobStatusLabel(job: EmailJob): string` — warm plain language, never a raw enum:
  "Sent 2 days ago", "Waiting to send", "Trying again shortly (attempt 3)", "Couldn't send — see
  below". Reuse the relative-date helper `frontend/src/lib/admin/people.ts` already uses for device
  rows if one exists; otherwise add one there and use it from both, rather than writing a second.
- `export function summaryLine(status: EmailStatus): string` — the banner text, including the
  not-configured and dev-mailbox cases.
- `export function isRetryable(job: EmailJob): boolean` — `job.status === 'dead'`.

### Step 6 — Frontend: the email screen

**Model:** sonnet — one Svelte page following the existing admin page structure.

Create `frontend/src/routes/admin/email/+page.svelte`:

- Loads `fetchEmailStatus()` and `listEmailJobs()` on mount, mirroring the person page's
  `loaded` guard + `refresh()` shape.
- Leads with the status banner (`summaryLine`). When `configured` is false, that banner is the whole
  screen apart from a line naming `EVERTOLD_SMTP_HOST` — an empty table under a working-looking
  page is the confusing outcome.
- Dead letters first, in their own section with a "Try again" button per row (≥48px,
  `data-testid="email-retry"`), then recent mail. Each row shows recipient name, address, kind,
  `jobStatusLabel`, and `error` when present.
- Empty states teach (UX-PRINCIPLES §18): "Nothing has failed. Anything that can't be delivered
  will show up here."
- `data-testid`s: `email-status`, `email-dead-row`, `email-recent-row`, `email-retry`,
  `email-empty`.

Add a nav link to `frontend/src/routes/admin/+layout.svelte` beside the Install link, using
`strings.admin.navEmail` and `data-testid="nav-email"`.

### Step 7 — Frontend: person page

**Model:** sonnet — an addition to an existing page whose head carries a live-credential warning
that must keep holding.

Modify `frontend/src/routes/admin/people/[id]/+page.svelte`:

- An "Email them the link" button beside the existing issue/re-issue button
  (`data-testid="link-send-email"`), disabled with an explanatory line when `person.email` is null.
  On success show `strings.admin.linkEmailed(person.email)` — **do not** display or store the URL;
  extend the file-head comment to say the send-by-email path deliberately never receives one.
- A contact block: an email field and three toggle checkboxes bound to
  `patchPersonContact`, autosaving on change (UX-PRINCIPLES §11 — no Save button, no unsaved-changes
  modal). `data-testid`s: `person-email`, `person-notify-nudge`, `person-notify-digest`,
  `person-notify-answered`.

Add to `frontend/src/lib/strings.ts` under `admin`: `navEmail`, `emailHeading`,
`emailNotConfigured`, `emailDevMailbox`, `emailNoFailures`, `emailRetry`, `linkSendEmail`,
`linkEmailed(address)`, `linkNoAddress(name)`, `contactHeading`, `contactEmailLabel`,
`notifyNudges`, `notifyDigest`, `notifyAnswers`, and a one-line explanation under the toggles:
"We only ever email what's ticked here, and only if there's an address." Match the existing warm,
jargon-free tone (`docs/UX-PRINCIPLES.md` §9); the admin area may be denser but inherits the
language rules (§22).

## Tests

Backend: extend `backend/tests/test_admin_api.py` and add
`backend/tests/test_admin_email_api.py`. Fixtures `client` + `app_db` from
`backend/tests/conftest.py`; `steward_client`, `make_person`, `make_journal`, `make_grant`,
`make_link` from `backend/tests/factories.py`.

| Test | Setup | Expected |
|---|---|---|
| `test_send_link_queues_a_job` | Dev mailbox on; Viewer with an address | 202; one `email_job` `kind="link"`; response `to` is the address |
| `test_send_link_mints_a_fresh_link_each_time` | Send twice | Two different `LinkToken` rows; the first is now `used`/invalidated |
| `test_send_link_never_returns_the_url` | Any send | Response JSON contains no `/join#` substring anywhere |
| `test_send_link_refuses_without_an_address` | `email=None` | 409 with plain-language detail |
| `test_send_link_refuses_without_a_transport` | Mail disabled | 503; zero jobs |
| `test_send_link_requires_a_steward` | Signed-in Viewer | 403 |
| `test_send_link_uses_the_journaler_name_for_an_invite` | Viewer with a grant on Mary's journal | Job payload `journaler == "Mary"` |
| `test_send_link_falls_back_when_there_is_no_grant` | Viewer with no grants, `purpose="invite"` | 202; payload names the person themself |
| `test_email_jobs_lists_newest_first` | Three jobs | Descending; each carries `person_display_name` |
| `test_email_jobs_filters_dead` | One dead, one pending | `status_filter=dead` returns 1 |
| `test_email_jobs_never_expose_the_payload` | A `link` job | Response has no `payload` key and no `/join#` substring |
| `test_retry_revives_a_dead_job` | Dead job | 200; `status == pending`, `attempts == 0`, `error is None` |
| `test_retry_rejects_a_pending_job` | Pending job | 404; row unchanged |
| `test_email_status_reports_not_configured` | Mail disabled | `configured` false; counts all 0 |
| `test_email_status_counts_by_state` | 2 pending, 1 dead, 1 sent | Matching counts |
| `test_patch_contact_sets_an_address` | Journaler with no address | 200; `email` set; toggles untouched |
| `test_patch_contact_is_set_only` | PATCH `{"nudge": false}` | `nudge` false; `email` unchanged |
| `test_patch_contact_clears_an_address` | PATCH `{"email": null}` | `email` is null |
| `test_patch_contact_rejects_a_bad_address` | `"not an address"` | 422 |
| `test_patch_contact_requires_a_steward` | Signed-in Journaler | 403 |
| `test_admin_person_out_carries_the_toggles` | `GET /api/admin/people` | Each row has `nudge`/`digest`/`answered` |

Frontend units (Vitest), alongside the modules they test:

| Test file | Test | Expected |
|---|---|---|
| `frontend/src/lib/api/adminEmail.test.ts` | `sendLinkByEmail posts the purpose` | `POST /api/admin/people/p1/links/send` with `{"purpose":"claim"}` |
| | `patchPersonContact omits keys the caller did not supply` | Body is exactly `{"nudge":false}` |
| `frontend/src/lib/admin/emailHealth.test.ts` | `jobStatusLabel names a dead job in plain language` | No raw `"dead"` in the output |
| | `jobStatusLabel counts attempts on a retrying job` | Mentions attempt 3 |
| | `summaryLine leads with not-configured` | Mentions email is not set up |
| | `summaryLine names the dev mailbox` | Distinguishable from the real-SMTP line |
| | `isRetryable is true only for dead` | pending/sent both false |
| `frontend/src/routes/admin/email/+page.svelte` via `emailPage.svelte.test.ts` | `renders the not-configured banner and no table` | Banner present, `email-dead-row` absent |
| | `renders a retry button per dead letter` | Two rows → two `email-retry` buttons |
| | `teaches on empty` | `email-empty` present |

Follow the existing component-test convention (`frontend/src/lib/admin/factsPage.svelte.test.ts`,
`importPage.svelte.test.ts`) for how a route component is mounted and its API module mocked.

## Verification

```powershell
uv run --directory backend pytest tests/test_admin_email_api.py tests/test_admin_api.py -x -q
uv run --directory backend pytest -q -n auto
uv run --directory backend ruff check src tests
cd frontend; npm run test:unit
cd frontend; npm run lint; npm run check
```

Manual smoke with the dev mailbox on: create a Journaler with no address → the "Email them the
link" button is disabled and says why; add an address in the contact block (no Save button — it
autosaves) → the button enables; press it → `/admin/email` shows one queued job, and after a worker
tick a file appears in `data/dev-mail/`. Point `EVERTOLD_SMTP_HOST` at an unreachable host, force
`EVERTOLD_EMAIL_MAX_ATTEMPTS=1`, and confirm the job appears under dead letters with a "Try again"
button that works.
