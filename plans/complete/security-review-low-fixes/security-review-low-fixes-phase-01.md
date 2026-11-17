## Phase Context
Phase 1 of 6. No prior phase. This phase closes BACKLOG #33 (`/api/auth/claim` never checks a
link's purpose) and #34 (a password reset leaves the Steward's other links live, and a
Steward's email changes with no re-authentication). Index:
`plans/security-review-low-fixes/strategy-security-review-low-fixes.md`.
Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` —
it resumes from its checkpoint.

# Plan: Links & Steward identity (BACKLOG #33, #34)

## Context
`claim()` redeems any token and mints a session, so a leaked password-reset link becomes a
Steward session and the reset never happens. `reset_password` revokes device sessions but
leaves unused claim/invite links alive, so a link minted by an intruder survives the
recovery path. And `PATCH /api/auth/me` (plus the admin contact patch) lets anyone holding a
Steward session repoint the address `/forgot` mails to. After this phase every link works only
on its own route, a reset burns every link, and a Steward's email changes only with their
password.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Claim route | `backend/src/evertold/api/auth.py::claim` (~line 397) |
| Reset route | `backend/src/evertold/api/auth.py::reset_password` (~line 294) |
| Self-service patch | `backend/src/evertold/api/auth.py::patch_me` (~line 215) |
| Link burning (private today) | `backend/src/evertold/auth/links.py::_invalidate_unused` (~line 178) |
| Its cross-module caller | `backend/src/evertold/people/service.py:21` import, `:478-479` loop in `remove_person` |
| Admin re-issue schema | `backend/src/evertold/api/schemas/admin.py::LinkReissueIn` (~line 165) |
| Admin contact patch | `backend/src/evertold/api/admin/people.py::patch_person_contact` (~line 314) |
| `MePatch` | `backend/src/evertold/api/schemas/auth.py:47` |
| Password check | `from evertold.auth.passwords import verify_password` |
| Rate limit | `api/auth.py::_enforce_rate_limit(request, prefix)` |
| Frontend email save | `frontend/src/lib/api/auth.ts::saveMyEmail`, `frontend/src/lib/components/SettingsSheet.svelte::saveEmail` (`isSteward` already in state) |
| Admin email input | `frontend/src/routes/admin/people/[id]/+page.svelte` ~line 543 (`data-testid="person-email"`), `person.is_steward` on `AdminPerson` (`frontend/src/lib/api/admin.ts:18`) |
| Test helpers | `backend/tests/factories.py::steward_client`, `login_as`, `STEWARD_PASSWORD`; existing suites `backend/tests/test_auth.py`, `backend/tests/test_links.py` |

## Approach
`claim()` gets the purpose check that `/reset` already has, answering with the same
`ClaimUnusableOut` 400 so the response tells a caller nothing. The admin re-issue route can no
longer mint `password_reset` links; only `/forgot` mints those. `_invalidate_unused` becomes the
public `invalidate_unused_links(session, *, person_id, purposes)`. `reset_password` calls it for
every purpose, and `remove_person` stops importing a private name. For email: a Steward's
change through `/me` needs `current_password`, checked under a separate `reauth` rate-limit
bucket, because otherwise a stolen session could brute-force the password through this route.
The admin contact patch refuses to change a **Steward's** email (409, pointing at their own
Settings). That leaves one password UI, not two. A non-Steward has no password, so their path
is unchanged. Rejected: mailing a notice to the old address. It warns, but it does not prevent.

## Implementation Steps
**Model profile:** 1 opus · 5 sonnet · 0 haiku

### Step 1 — Public link-burning helper
**Model:** sonnet — rename plus caller update, covered by existing tests
`c:\Users\localuser\dev\evertold\backend\src\evertold\auth\links.py`:
- Replace `_invalidate_unused(session, *, person_id, purpose)` with
  `def invalidate_unused_links(session: Session, *, person_id: str, purposes: Iterable[LinkPurpose] = tuple(LinkPurpose)) -> int:`.
  Keep the ORM select-and-stamp body, but filter `LinkToken.purpose.in_(list(purposes))`. Return the
  number burned. Keep the docstring's ORM-vs-Core note. Import `Iterable` from `collections.abc`.
- `issue_link` calls `invalidate_unused_links(session, person_id=person.id, purposes=(purpose,))`.
- Does not commit (callers commit), same as today.
`c:\Users\localuser\dev\evertold\backend\src\evertold\people\service.py`: change the import at line
21 to `from evertold.auth.links import invalidate_unused_links`. Replace the
`for purpose in (LinkPurpose.claim, LinkPurpose.invite): _invalidate_unused(...)` loop
(~:478) with `invalidate_unused_links(session, person_id=person_id)`, which burns all purposes,
`password_reset` included. A removed Steward's reset link should die too. Grep the
repo (`backend/src`, `backend/tests`) for `_invalidate_unused` and update any remaining reference.

### Step 2 — Claim checks purpose; admin re-issue cannot mint reset links (#33)
**Model:** sonnet — mirrors the existing `/reset` guard
`c:\Users\localuser\dev\evertold\backend\src\evertold\api\auth.py::claim`: right after the
`removed_at` refusal, add:
```python
if token.purpose not in (LinkPurpose.claim, LinkPurpose.invite):
    # A reset link redeemed here would sign the Steward in without ever changing the
    # password — the reset's revocations would never run (BACKLOG #33). Same kind 400 as
    # any unusable link; the `used_at` stamp rolls back with the request, exactly as in
    # `reset_password`'s wrong-purpose branch.
    logger.warning("Refused a claim redemption of a %s link", token.purpose.value)
    return JSONResponse(
        status_code=400,
        content=ClaimUnusableOut(steward_name=_steward_name(db)).model_dump(),
    )
```
Check: when the route returns a `JSONResponse` instead of raising, the `get_session` teardown
must still roll back. Read `backend/src/evertold/db.py::get_session`. If it commits on success,
call `db.rollback()` before returning, so the reset link stays usable on `/reset` for its real
owner. Apply the same check to the existing removed-person branch and note what you find in a
comment.
`c:\Users\localuser\dev\evertold\backend\src\evertold\api\schemas\admin.py::LinkReissueIn`: change
to `purpose: Literal["claim", "invite"] = "claim"`. `Literal` is already imported for
`LinkSendIn`. In `api/admin/links.py::reissue_link`, convert with
`LinkPurpose(payload.purpose)` wherever the enum is compared or passed (the `is LinkPurpose.invite`
test and the `issue_link(purpose=...)` argument). Grep `frontend/src` for `password_reset` and
confirm no admin screen sends it.

### Step 3 — Reset burns every outstanding link (#34a)
**Model:** sonnet — one call inserted
`c:\Users\localuser\dev\evertold\backend\src\evertold\api\auth.py::reset_password`: immediately
after `person.password_hash = hash_password(payload.password)`, add
`burned = invalidate_unused_links(db, person_id=person.id)` and include `burned` in the existing
`logger.info("Password reset for Steward %s; ...")` line. The current token is already
`used_at`-stamped, so it is not selected. Import from `evertold.auth.links`. Extend the docstring:
a reset is the recovery path after a suspected compromise, so every claim/invite/reset link for
this person dies with it.

### Step 4 — Re-authenticate a Steward's email change (#34b)
**Model:** opus — auth boundary with a rate-limit and timing invariant
Files and exact changes:
1. `c:\Users\localuser\dev\evertold\backend\src\evertold\api\schemas\auth.py::MePatch`: add
   `current_password: str | None = Field(default=None, max_length=1024)`. Docstring: required
   only when a Steward changes `email`. Never stored.
2. `c:\Users\localuser\dev\evertold\backend\src\evertold\api\auth.py::patch_me`: add a
   `request: Request` parameter. Before applying `email`, when
   `"email" in payload.model_fields_set and current.person.is_steward and payload.email != current.person.email`:
   - `_enforce_rate_limit(request, "reauth")`. Its own bucket prefix, the login budget
     (`login_attempts_per_hour`). Do not share the `login` bucket: a Steward fumbling Settings
     must not lock themselves out of login.
   - `if not verify_password(current.person.password_hash, payload.current_password or ""):`
     log `"Refused an email change for Steward %s: password check failed"` and
     `raise HTTPException(status_code=403, detail=_REAUTH_FAILED)`, where
     `_REAUTH_FAILED = "That password isn't right, so your email wasn't changed."` is a module constant.
   - An unchanged email (same value re-sent) needs no password: the autosave re-sends on blur.
   - Phone changes never need a password.
   - Non-Stewards: unchanged behaviour, and `current_password` is ignored.
3. `c:\Users\localuser\dev\evertold\backend\src\evertold\api\admin\people.py::patch_person_contact`:
   when `"email" in payload.model_fields_set and person.is_steward and payload.email != person.email`, raise
   `ConflictStateError("A Steward changes their own email, from their Settings, with their password.")`.
   Find the import path with `grep -rn "class ConflictStateError" backend/src`, and use the same
   error type other admin routes raise for a 409. This applies to the caller's own row too.
   Toggles keep working for a Steward target.
4. `docs/ops/SECURITY.md`: under `## Rate limits` add the `reauth` bucket. Add a short subsection
   `## A Steward's email` that states the rule and why (the reset path mails that address).
Invariant to preserve: `verify_password(None, ...)` already runs the dummy hash, so a Steward
whose `password_hash` is None (should not exist) fails closed in constant time.

### Step 5 — Frontend: Steward email form and read-only admin field
**Model:** sonnet — UI wiring on existing components
- `c:\Users\localuser\dev\evertold\frontend\src\lib\api\auth.ts`: change to
  `saveMyEmail(email: string | null, currentPassword?: string)`, sending
  `{ email, ...(currentPassword ? { current_password: currentPassword } : {}) }`. Update the doc comment
  ("also the Steward's own address, which needs their password"). Update
  `frontend/src/lib/api/auth.test.ts` if it pins the body.
- `c:\Users\localuser\dev\evertold\frontend\src\lib\components\SettingsSheet.svelte`: track
  `savedEmail` (set from `prefs.email` in `loadPrefs`). When `isSteward`:
  - The email input no longer autosaves `onchange`.
  - When `email.trim() !== savedEmail`, show `PasswordField` (`$lib/components/PasswordField.svelte`,
    same props as `routes/login/+page.svelte` uses), with label
    `strings.settings.emailPasswordLabel` and testid `settings-email-password`, plus a button
    `strings.settings.emailSave` (testid `settings-email-save`). The button calls
    `saveMyEmail(value, password)`. On success: set `savedEmail` and clear the password. On a 403:
    show `caught.detail` in `notifyError`.
  - Non-Stewards keep today's autosave exactly.
  The Steward is the tech-comfortable role, so an explicit save here does not break the
  elder-facing autosave rule (UX-PRINCIPLES §5). Say so in a comment.
- `c:\Users\localuser\dev\evertold\frontend\src\routes\admin\people\[id]\+page.svelte`: when
  `person.is_steward`, render the email as text (`person.email ?? strings.admin.noEmail`. If that key
  does not exist, add `contactStewardEmailNone: 'No email yet'`) followed by
  `<p>{strings.admin.contactStewardEmailHint}</p>`, in place of the input. Keep
  `data-testid="person-email"` on the text element.
- `c:\Users\localuser\dev\evertold\frontend\src\lib\strings.ts`: add `settings.emailPasswordLabel:
  'Your password (needed to change your email)'`, `settings.emailSave: 'Save my email'`,
  `admin.contactStewardEmailHint: 'A Steward changes their own email from Settings, with their password.'`.

### Step 6 — Tests, then docs
**Model:** sonnet — tests from the table below, plus backlog bookkeeping
Add the backend tests from the Tests table. `test_auth.py` gets the claim, reset and patch-me cases,
`test_links.py` the helper case, and the admin case goes in the existing admin-people test file
(`grep -ln "people/.*/contact" backend/tests`). Add the frontend unit case to
`frontend/src/lib/api/auth.test.ts`. Then in `c:\Users\localuser\dev\evertold\docs\BACKLOG.md`: remove
items 33 and 34 from `## Open`, change the intro's "Low items 33-43 remain" to "Low items 35-43
remain", and append a closing paragraph per item to `## Closed` in the existing style (mechanism,
files, "fixed 2026-11-…").

## Tests
| Test | Setup | Expected |
|---|---|---|
| `test_claim_refuses_password_reset_link` | Steward via `steward_client`; `issue_link(purpose=password_reset)`; POST `/api/auth/claim` with raw token on a fresh client | 400 `ClaimUnusableOut`; no session cookie set; same raw token then POSTed to `/api/auth/reset` succeeds (token was not burned) |
| `test_claim_still_accepts_steward_device_claim_link` | Steward; `issue_link(purpose=claim)` for the Steward | 200, `role == "steward"` |
| `test_reset_burns_outstanding_claim_and_invite_links` | Steward; claim link + reset link issued; reset via `/reset` | claim link then 400 on `/claim` |
| `test_invalidate_unused_links_defaults_to_every_purpose` | person with one claim, one invite, one reset link | returns 3; all `used_at` set |
| `test_reissue_link_rejects_password_reset_purpose` | Steward client POST `/api/admin/people/{id}/links` `{"purpose":"password_reset"}` | 422 |
| `test_patch_me_steward_email_requires_password` | Steward client PATCH `/api/auth/me` `{"email":"new@example.com"}` | 403; email unchanged |
| `test_patch_me_steward_email_with_password` | same + `current_password=STEWARD_PASSWORD` | 200; email changed |
| `test_patch_me_steward_same_email_needs_no_password` | Steward with email set; PATCH same email, no password | 200 |
| `test_patch_me_reauth_is_rate_limited` | `EVERTOLD_LOGIN_ATTEMPTS_PER_HOUR=2` via monkeypatch + `get_settings.cache_clear()`; 3 wrong-password PATCHes | third is 429; then a login with the right password still succeeds (separate bucket) |
| `test_patch_me_viewer_email_unchanged_behaviour` | Viewer via `login_as`; PATCH email, no password | 200 |
| `test_admin_contact_refuses_steward_email_change` | Steward client PATCH `/api/admin/people/{steward_id}/contact` `{"email":"x@example.com"}` | 409; email unchanged; `{"nudge": true}` alone → 200 |
| `saveMyEmail sends current_password only when given` (Vitest, `auth.test.ts`) | mocked fetch | body has/omits `current_password` |

## Verification
- `just check-fast`
- `just check-e2e-smoke e2e/auth.spec.ts e2e/admin-guard.spec.ts`
- Smoke (intent): run `just dev-api` and `just dev-web`, sign in as the Steward, open Settings, and change the
  email. The password box appears. A wrong password shows the kind 403 copy and the email stays
  unchanged. The right password saves. On `/admin/people/<steward id>` the email shows as text
  with the hint, not as an input.
