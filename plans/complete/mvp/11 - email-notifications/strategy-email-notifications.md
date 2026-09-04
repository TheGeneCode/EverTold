# Strategy: Email & Notifications (MVP Phase 11)

## Overview

Evertold reaches people who do not open the app daily: cadence nudges to Journalers, a weekly
digest and immediate answered-question notices to Viewers, and claim/invite link delivery for
the Steward. **Email is optional per person and per kind** — the app is fully usable with zero
addresses on file, zero SMTP configuration, and every mail carries a login-free unsubscribe.

The work is phased because it lands two migrations, a second long-running APScheduler job, a
new Jinja template surface, new API routers on three prefixes (`/api/me`, `/api/unsubscribe`,
`/api/admin`), and frontend in both the Steward admin and the elder-facing shells. **Each phase
is sized to finish inside a single `/implement-plan` session** (≈ ≤8 steps, ≤400 new production
lines) so a token or time limit loses at most one phase. This mirrors how phases 9 (search, 5
phases) and 10 (export/import, 8 phases) were built — see `plans/complete/09 - search/` and
`plans/complete/10 - export-import/` for the archived shape.

**Model tiering convention for this build.** The implementer is Sonnet, so `sonnet` is the
*default* tier and is not called out as an exception. Steps are tagged:

- `opus` — a known silent-failure invariant lives here: timezone/naive-UTC math, the queue
  claim race, visibility re-resolution at send time, or the unsubscribe token boundary.
- `haiku` — purely mechanical and fully specified: bulk test generation from the Tests table,
  `.env.example` / README / docstring edits, repetitive string-table wiring.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Package name | `evertold.mail`, **not** `evertold.email` | `evertold/email/` would sit one attribute lookup away from the stdlib `email` package that `smtplib` and `EmailMessage` come from. Absolute imports make it *technically* fine and *practically* a trap; `mail` costs nothing. |
| Template engine | `jinja2>=3.1` (new dependency) | Entry titles, prompt text and display names go into HTML mail. Autoescaping is a security boundary, and hand-rolled `html.escape` is exactly the kind of thing that fails silently on one forgotten interpolation. Jinja2 is pure-Python with one transitive dep (MarkupSafe) — it does not violate the "no external cloud dependencies" rule, which is about *services*. |
| Recipient + preference resolution | At **send** time, never at enqueue time | Same rule that holds `notifications/service.py` together: a row records that something happened, it is never itself permission to send. An address cleared, a toggle flipped off, or an entry moved to the trash between enqueue and send must suppress the mail. No `to_email` column exists for this reason. |
| Retry clock | Reuse `email_job.due_at` as the next-attempt time | Backoff is "push `due_at` out"; no second timestamp column, and the worker's "what is due" query is the same one before and after a failure. |
| Digest wall-clock | Instance-wide `EVERTOLD_INSTANCE_TIMEZONE` + `_DIGEST_WEEKDAY` + `_DIGEST_HOUR` | `Person` has no timezone and a Viewer is not tied to one journal, so per-person or per-journal clocks both produce a wrong or doubled answer. One household, one clock. |
| Verified addresses | Not gated in v1 | `person.email_verified_at` stays unwritten. Addresses come from the Steward or from the person themself post-claim, and every mail carries one-click unsubscribe. `docs/ARCHITECTURE.md` already lists verified email as a public-phase upgrade, not v1. |
| Dev mailbox | File sink under `data/dev-mail/` **plus** a `GET /api/dev/mailbox` route mounted only when `EVERTOLD_DEV_MAILBOX_API=1` | Playwright needs to read mail without touching the server's filesystem. Gating a dev-only route behind an env flag is the existing `EVERTOLD_DEV_SEED` precedent. |
| Unsubscribe token | Random 32-byte token, **SHA-256 hashed** into `person.unsubscribe_token_hash`, carried in the URL **fragment** | Same storage and same log-avoidance rule as `auth/links.py`. Unlike a claim link it is long-lived and multi-use — unsubscribing twice must work — so it is a column, not a `LinkToken` row (`redeem_link` burns those). |

## Architecture Overview

```
backend/src/evertold/mail/
  __init__.py            re-exports enqueue / run_email_tick
  transport.py           Transport protocol; SmtpTransport, FileMailboxTransport, get_transport()
  queue.py               enqueue(), claim_due(), mark_sent(), mark_failed(), dead_letters(), retry()
  worker.py              run_email_tick(session, now=None) — the effect side, like jobs/cadence.py
  copy.py                every user-facing string in an email (backend counterpart to strings.ts)
  links.py               deep-link builders: nudge_url, entry_url, feed_url, unsubscribe_url
  prefs.py               toggle read/write, unsubscribe token mint + resolve, may_send()
  render.py              render(kind, context) -> RenderedEmail(subject, html, text)
  digest.py              weekly digest assembly (visibility-honouring, never-empty)
  producers.py           enqueue_nudge / enqueue_answered / enqueue_link_delivery
  templates/
    base.html.j2         one shared shell: large type, inline CSS, no remote images
    nudge.html.j2   nudge.txt.j2
    digest.html.j2  digest.txt.j2
    answered.html.j2 answered.txt.j2
    link.html.j2    link.txt.j2

backend/src/evertold/api/
  me.py                  GET/PATCH /api/me/notifications          (phase 3)
  unsubscribe.py         POST /api/unsubscribe                    (phase 3, unauthenticated)
  dev.py                 GET /api/dev/mailbox                     (phase 1, flag-gated)
  admin.py               + link-by-email + email-health routes    (phase 6)

backend/alembic/versions/
  <rev1>_add_email_queue_state.py     email_job: status, attempts, dedupe_key, updated_at
  <rev2>_add_person_notify_prefs.py   person: notify_*, unsubscribe_token_hash

frontend/src/
  lib/api/notifications.ts       + fetchMyPrefs / saveMyPrefs        (phase 7)
  lib/api/unsubscribe.ts         applyUnsubscribe(token, kind)        (phase 7)
  lib/api/adminEmail.ts          sendLinkByEmail, listEmailHealth, retryEmailJob (phase 6)
  lib/admin/emailHealth.ts       dead-letter list view model          (phase 6)
  routes/unsubscribe/+page.svelte                                     (phase 7)
  routes/needs-link/+page.svelte                                      (phase 7)
  routes/(viewer)/settings/+page.svelte                               (phase 7)
  routes/admin/email/+page.svelte                                     (phase 6)
  lib/session.ts                 decideBootRoute -> '/needs-link'     (phase 7)

frontend/e2e/
  email-digest.spec.ts           dev mailbox -> digest link -> entry  (phase 7)
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/models/misc.py` | `EmailJob` already exists (`id, person_id, kind, payload, due_at, sent_at, error`). Phase 1 extends it; it is not created from scratch. |
| `backend/src/evertold/jobs/cadence.py` + `main.py::_cadence_job` | The exact pattern for a scheduler job: pure decision module + effect module taking `Session` and an injected `now`; module-level job function that opens its own `session_scope()` and swallows every exception so the thread survives. |
| `backend/src/evertold/notifications/service.py` | `record_answer` is the hook point for the answered notice, `KIND_ANSWERED` the kind constant, and its docstring states the re-resolve-on-read rule this phase must copy for send time. |
| `backend/src/evertold/journals/visibility.py::visible_entry_filter` | The one no-leak predicate. Digest assembly and the answered notice compose it; nothing re-implements it. |
| `backend/src/evertold/auth/tokens.py::hash_token` | SHA-256 token storage for the unsubscribe token. |
| `backend/src/evertold/auth/links.py::claim_url, issue_link, links_for` | Link minting and the `{base}/join#{token}` fragment-URL convention that link-delivery mail reuses verbatim. |
| `backend/src/evertold/api/admin.py` | Router-level `get_current_steward` dependency, `DbDep`/`StewardDep` aliases, and the `_link_out` / `_admin_person_out` serialiser style. |
| `backend/src/evertold/api/schemas.py::normalize_optional_email` | Address normalisation and validation already exists — do not add `email-validator`. |
| `backend/tests/conftest.py` | `db_session`, `client`, `app_db`, `spa_client` fixtures; `_disable_cadence_scheduler` autouse is the precedent for keeping the new email scheduler off in tests. |
| `backend/tests/factories.py` | `make_person`, `make_journal`, `make_audience`, `make_grant`, `make_entry`, `make_prompt`, `share_entry`, `steward_client`, `login_as`. |
| `backend/tests/test_cadence_tick.py` | The injected-`now` clock-fixture style the nudge-timing tests reuse. |
| `frontend/src/lib/api/client.ts::request` | The single fetch wrapper; every new API module goes through it. |
| `frontend/src/lib/strings.ts` | All user-facing frontend copy. Backend email copy gets its own `mail/copy.py` mirror. |
| `frontend/e2e/steward.ts`, `viewer.ts`, `journaler.ts` | Playwright actor helpers the digest spec builds on. |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `email-notifications-phase-01.md` | Transport & queue | `SMTP_*` settings, migration for `email_job` state, `mail/transport.py` + `mail/queue.py` + `mail/worker.py`, scheduler wiring, dev mailbox + flag-gated read route | — |
| 2 | `email-notifications-phase-02.md` | Templates & rendering | `jinja2` dep, `mail/copy.py`, `mail/links.py`, `mail/render.py`, four template pairs, snapshot tests | 1 |
| 3 | `email-notifications-phase-03.md` | Preferences & unsubscribe | migration for `person.notify_*` + `unsubscribe_token_hash`, `mail/prefs.py`, `GET/PATCH /api/me/notifications`, `POST /api/unsubscribe` | 1 |
| 4 | `email-notifications-phase-04.md` | Nudges & answered notices | `mail/producers.py`, cadence-tick hook, `record_answer` hook, send-time visibility re-check | 2, 3 |
| 5 | `email-notifications-phase-05.md` | Weekly digest | `mail/digest.py` assembly + never-empty rule, digest scheduler job, instance-timezone weekly clock | 2, 3, 4 |
| 6 | `email-notifications-phase-06.md` | Steward admin surface | send/re-send claim & invite links by email, email-health + dead-letter API, `/admin/email` page, per-person send button | 2, 3 |
| 7 | `email-notifications-phase-07.md` | Elder-facing UI & e2e | notification-toggle settings for Viewers and Journalers, `/unsubscribe` page, `/needs-link` claim-refresh page + boot-route guard, Playwright dev-mailbox spec | 5, 6 |

Each phase is sized to finish in one `/implement-plan` session (≈ ≤8 steps, ≤400 new lines).

## Deferred / Out of Scope for v1

- **Web push** and **SMS** — `docs/FUTURE-IDEAS.md`; explicitly excluded by the phase brief.
- **Email verification / double opt-in** — `email_verified_at` stays unwritten; a public-phase
  concern per `docs/ARCHITECTURE.md` §Auth flows.
- **RFC 8058 `List-Unsubscribe-Post` one-click POST** — a `List-Unsubscribe` header carrying the
  URL is emitted, but the no-JS POST endpoint bulk providers require is not. Self-hosted single-
  family instances do not go through a bulk provider.
- **Inbound mail / reply-to-answer** — outbound only.
- **Per-person timezones** — instance-wide clock; revisit if a family reports a bad digest hour.
- **HTML e-mail beyond a single-column layout** — no images, no web fonts, no dark-mode media
  queries. Elder legibility, not design.

## End-to-End Verification

After all seven phases:

```powershell
uv run --directory backend pytest -q -n auto
uv run --directory backend ruff check src tests
cd frontend; npm run lint; npm run check; npm run test:unit
cd frontend; npx playwright test e2e/email-digest.spec.ts
```

Manual smoke, with `EVERTOLD_DEV_MAILBOX=1` and `EVERTOLD_DEV_MAILBOX_API=1`:

1. Steward creates a Journaler with an address and a Viewer with an address; sends both claim
   links by email from `/admin/people/<id>`. Two files appear under `data/dev-mail/`.
2. Set the journal cadence to daily, run the cadence tick, run the email tick — a nudge lands
   whose link is `/write?prompt=<id>` and opens the answer editor on a claimed device.
3. Journaler publishes an entry answering the Viewer's follow-up question. Email tick → an
   answered notice linking `/read/<entry_id>`.
4. Make the entry private, then run the tick again on a fresh identical job: nothing sends.
5. Click the digest's unsubscribe link while signed out → `/unsubscribe` says it is done, and
   `GET /api/me/notifications` (after signing in) shows `digest: false`.
6. Stop SMTP entirely (`EVERTOLD_DEV_MAILBOX=0`, no `EVERTOLD_SMTP_HOST`): every screen and
   every flow above still works, and nothing is enqueued.
