# Strategy: Steward self-service password reset

## Overview

Resolves `docs/FUTURE-IDEAS.md` § "No password recovery for a Steward". Today the only
password check in the app is `POST /api/auth/login`, walked exclusively by a Steward — every
other role arrives on a single-use claim/invite link and never types a password. A Steward who
forgets theirs currently has one recovery path: a family member with `docker exec` access hand-
writes a fresh argon2 hash (`README.md` § Auth). That path stays — it is the documented floor
when email is unset or the SMTP relay is down — but it strands a Steward who cannot reach a
terminal, and while they're stuck the whole family is frozen (only a Steward can mint links, add
people, or reach `/admin`).

This strategy adds email-based self-service recovery, built entirely on infrastructure that
already exists: `auth/links.py`'s hashed, single-use, expiring, revocable `LinkToken`, and the
`mail/` outbox that already delivers claim/invite links. A third `LinkPurpose` value
(`password_reset`) rides the same issue/redeem/deliver pipeline the claim link already uses;
the delivery email reuses the existing `KIND_LINK` template with a third copy branch, rather
than standing up a parallel email kind. End state: a "Forgot password?" link on `/login` leads
to `/forgot-password` (type your name, always get the same non-committal confirmation, and
always see the docker-exec fallback spelled out), which — if that name resolves to a Steward
with an email on file and mail configured — queues a reset link email. Opening it lands on
`/reset-password`, which redeems the token, sets a new password, revokes every other live
session for that Steward (this instance's answer to the doc's "does a reset revoke sessions?"
question — see Stack Decisions), and signs the browser in directly, the same way `/join` does
for a claim link.

Phased by architectural layer: phase 1 is the backend (schema, endpoints, mail, docs); phase 2
is the frontend (two new routes, api client, strings). Phase 2 depends on phase 1's endpoints
existing. Each phase fits one `/implement-plan` session.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| New `LinkPurpose` member vs. a wholly separate token/table | Add `LinkPurpose.password_reset` to the existing enum | `issue_link`/`redeem_link`/`links_for`/`link_state` are already purpose-agnostic; a new table would duplicate single-use/hash/expiry/revoke logic `auth/links.py` already owns end to end. |
| Email delivery: new `KIND_RESET` vs. extend `KIND_LINK` | Extend `KIND_LINK`'s existing claim/invite branch to a third `password_reset` branch (`render.py`, `copy.py`, `link.html.j2`/`link.txt.j2`) | `KIND_LINK` is already payload-driven and purpose-branched; `may_send`'s toggle-free treatment of `"link"` and `mail/context.py::_link_context`'s pass-through need zero changes. A parallel kind would duplicate the queue/context/worker wiring for one more `if`. |
| Does a completed reset revoke the Steward's other live sessions? | **Yes** — loop `people/service.py::list_devices` + `auth/sessions.py::revoke_session`, the same idiom `people/service.py::remove_person` already uses | User decision (2026-09-03): a reset is also the recovery path after a suspected compromise, and leaving old sessions alive defeats that case; the cost to a merely-forgetful Steward is signing back in on their other device(s). |
| What `/forgot-password` reveals when the name has no email on file, or mail isn't configured | Nothing per-submission — the response is identical (`202`, same generic body) whether or not the name matches a Steward, that Steward has an email, or a transport is configured. The docker-exec fallback is shown unconditionally on the same screen, not conditionally revealed. | Keeps the same non-enumeration invariant `login`'s `_BAD_CREDENTIALS` and `claim`'s `LinkUnusableError` already hold (one message for "doesn't exist" and "exists but can't get a link"), while still satisfying the doc's "say so plainly rather than looping a Steward through a link that will never arrive" — satisfied by always showing the fallback, not by branching on the submitted name. |
| Who redeeming a reset link signs in as | Mint a session immediately on success (`_sign_in`, already in `api/auth.py`) and return `PersonOut`, same shape `bootstrap`/`login`/`claim` return | Consistent with `/join`'s claim flow — one fewer step than "reset, then go log in again" — and reuses the exact helper already in the module. |
| Rate limiting | New `password_reset_attempts_per_hour` setting, applied via the existing `RateLimiter`/`client_bucket` to both `/auth/forgot` and `/auth/reset` (two buckets, `"forgot"`/`"reset"` prefixes, same limit value) | Mirrors how `bootstrap` and `login` already share `login_attempts_per_hour` under separate prefixes (`api/auth.py::_enforce_rate_limit`) — sharing one bucket would let one endpoint's abuse exhaust the other's budget. |

## Architecture Overview

```
backend/src/evertold/
  models/people.py            # LinkPurpose gains `password_reset`
  auth/links.py                # + reset_password_url()
  auth/sessions.py             # unchanged — revoke_session reused as-is
  config.py                    # + password_reset_attempts_per_hour
  api/schemas/auth.py           # + ForgotPasswordIn/Out, ResetPasswordIn
  api/auth.py                  # + POST /auth/forgot, POST /auth/reset
  mail/copy.py                  # + RESET_SUBJECT / RESET_BODY / RESET_ACTION
  mail/render.py                # _link_subject / _link_action_text: 3-way branch
  mail/templates/link.html.j2   # 3-way purpose branch
  mail/templates/link.txt.j2    # 3-way purpose branch
alembic/versions/
  <new>_widen_linkpurpose_password_reset.py   # widen the `linkpurpose` CHECK constraint
README.md                      # § Auth: document the new flow, keep docker-exec fallback
.env.example                   # + EVERTOLD_PASSWORD_RESET_ATTEMPTS_PER_HOUR
docs/FUTURE-IDEAS.md            # remove the now-shipped "No password recovery" section

frontend/src/
  lib/api/auth.ts               # + forgotPassword(), resetPassword()
  lib/strings.ts                # + forgotPassword, resetPassword string blocks; login.forgotLink
  routes/login/+page.svelte     # + "Forgot password?" link
  routes/forgot-password/+page.svelte   # new
  routes/reset-password/+page.svelte    # new
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `auth/links.py::issue_link` / `redeem_link` / `_invalidate_unused` | Already purpose-agnostic; no changes needed beyond the new enum member. |
| `mail/producers.py::enqueue_link_delivery` | Already takes any `IssuedLink` + `journaler_display_name`; called directly from the new `/auth/forgot` handler exactly as `api/admin.py::send_link_by_email` already calls it. |
| `api/auth.py::_sign_in`, `_enforce_rate_limit` (as a pattern) | `_sign_in` reused verbatim for the post-reset mint. `_enforce_rate_limit`'s shape (separate bucket per prefix, one settings field) is mirrored, not imported, since it's hard-coded to `login_attempts_per_hour`. |
| `people/service.py::list_devices`, `auth/sessions.py::revoke_session` | The exact revoke-every-live-session loop `people/service.py::remove_person` (lines ~472-475) already uses. |
| `alembic/versions/f3a9c1d84b27_add_prompt_fanout_provenance.py` | The widen-an-existing-CHECK pattern (`batch_alter_table` + `drop_constraint`/`create_check_constraint` by the `enum_type()`-generated name) — this migration only widens, no new column, so it's the `f3a9c1d84b27` shape, not `c9a2f61d8e34`'s add-column shape. |
| `frontend/src/routes/join/+page.svelte` | The token-in-fragment pattern for `/reset-password`: read `location.hash`, `history.replaceState` it away *before* anything else can read it, then redeem. |
| `frontend/src/lib/components/PasswordField.svelte` | Reused as-is on `/reset-password` (`autocomplete="new-password"`, same as `/setup`). |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `steward-password-reset-phase-01.md` | Backend: schema, endpoints, mail, docs | `POST /api/auth/forgot` and `POST /api/auth/reset` fully working and tested, reachable with `curl` | — |
| 2 | `steward-password-reset-phase-02.md` | Frontend: forgot/reset pages | `/forgot-password` and `/reset-password` routes, wired from `/login`, tested with Vitest | Phase 1 |

## Deferred / Out of Scope for v1

- **Changing your password while signed in** (a Steward "account settings" flow). Out of scope —
  this strategy only covers the *locked-out* recovery path the FUTURE-IDEAS item describes.
- **A resend/reissue affordance on `/forgot-password` itself.** Re-submitting the form already
  re-issues (via `issue_link`'s existing invalidate-prior-unused behavior), so there is nothing
  extra to build; no "resend" button is added.
- **Notifying a Steward by email that their password changed.** Not requested by the source doc;
  would be a second email kind for a v2 pass if the family alpha asks for it.

## End-to-End Verification

After both phases:

1. Backend: `cd backend && uv run pytest -q` and `cd backend && uv run ruff check .`
2. Frontend: `cd frontend && npm run test` and `cd frontend && npm run check` and
   `cd frontend && npm run lint`
3. Manual smoke (`EVERTOLD_DEV_MAILBOX=1`, writes to `dev_mailbox_dir` via
   `mail/transport.py::FileMailboxTransport`): bootstrap a Steward → `/login` → "Forgot
   password?" → submit the Steward's name → open the queued `.eml` in the mailbox dir → open
   the link → set a new password → land signed in on `/admin` → confirm the old session
   cookie 401s.
