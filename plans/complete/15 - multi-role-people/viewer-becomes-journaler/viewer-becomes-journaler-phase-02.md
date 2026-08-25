# Plan: A Viewer Promoted to Journaler — Phase 2: Claiming with a session already in hand

## Phase Context

Phase 2 of 3. `api/auth.py::claim` was written for a stranger holding a link on a device that
has never been signed in — the ordinary elder's first screen. A Viewer promoted to Journaler is
the first person who reaches it as somebody the app already knows: they have a device, a live
session, and a year of reading behind them.

This phase makes the claim honest about that. Redeeming a link on a device already signed in as
that person leaves **one** live device session, not two, and the join page greets them as
somebody coming back rather than somebody arriving.

Independent of `viewer-becomes-journaler-phase-01.md` — they share no file, so either order
works. Strategy index: `plans/viewer-becomes-journaler/strategy-viewer-becomes-journaler.md`.
Sized for one `/implement-plan` session; if a limit interrupts the run, just re-run
`/implement-plan` — it resumes from its checkpoint file.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| The route to change | `backend/src/evertold/api/auth.py::claim` (currently line 252) |
| Optional-session lookup with no 401 | `backend/src/evertold/auth/deps.py::resolve_current_person` — **already imported** by `api/auth.py` (line 27) |
| Idempotent revocation | `backend/src/evertold/auth/sessions.py::revoke_session` — **already imported** by `api/auth.py` (line 34) |
| `CurrentPerson` shape (`.person`, `.session`) | `backend/src/evertold/auth/deps.py:33` |
| Response schema | `backend/src/evertold/api/schemas.py::ClaimOut` (line 133) |
| Frontend claim types | `frontend/src/lib/api/auth.ts` — `ClaimResult` (line 21), `claim()` (line 54) |
| The claim page | `frontend/src/routes/join/+page.svelte` — role phases at lines 62–116 |
| Copy | `frontend/src/lib/strings.ts` — `join:` block, lines 335–352 |
| Copy conformance rules new `join.*` copy must pass | `frontend/src/lib/strings.copy.test.ts` — `BANNED_TERMS` (line 65) applies to `join.*`; it is **not** in `STEWARD_BRANCHES` |
| Existing coverage | `backend/tests/test_claim_api.py`, `backend/tests/test_auth_sessions.py`, `frontend/e2e/auth.spec.ts` |

## Approach

`claim` mints a `DeviceSession` unconditionally and overwrites the session cookie. When the
browser making the request was already signed in **as the same person**, the row it was using is
now unreachable — the cookie that named it is gone — but still `revoked_at IS NULL`, so it
lingers in the Steward's device list forever: elder sessions do not expire, and phase 1's
`has_live_device` reads the same flag. So `claim` resolves the incoming cookie first and revokes
that one row before minting the replacement.

Same person only. A *different* person's session on the same browser is deliberately left alone:
that is the shared-family-tablet case, the SPA already handles it through
`sync/session.ts::adoptIdentity` wiping the mirror on a person change, and revoking a row on
somebody else's behalf inside a claim is a bigger decision than this phase is making.

The same lookup answers the copy question, so `ClaimOut` gains a derived `returning: bool` —
never stored, because it is a fact about this request and would be stale the moment it was
written. The join page uses it to pick a "welcome back" greeting for the journaler and viewer
phases; the steward phase's existing greeting ("You're signed in, {name} — here's the family.")
already reads as a return and is left alone.

Considered and rejected: reusing the existing session and minting nothing (it consumes a
single-use token for no session, breaking "a link works once and signs this device in"); and
leaving the duplicate rows (honest about two claims, but it accumulates forever on exactly the
devices whose sessions never expire).

## Implementation Steps

### Step 1 — `ClaimOut.returning`

**Model:** haiku — one field with its comment, on a schema whose shape is fully specified here;
`npm run check` and the step 4 tests are the verifier.

`backend/src/evertold/api/schemas.py`, in `ClaimOut` (line 133), after `steward_name`:

```python
    # Whether the browser redeeming this link was *already* signed in as this person. Derived
    # per-request from the session cookie, never stored: it describes this redemption, not the
    # person. The claim page uses it to say "welcome back" instead of greeting somebody who has
    # been here for a year as though they had just arrived.
    returning: bool = False
```

### Step 2 — Revoke the caller's own session, and report it

**Model:** opus — the auth path. A misplaced revoke signs somebody out of a device they are
holding, and a misplaced *ordering* (revoking after the mint, or resolving after the cookie is
overwritten) silently does the wrong thing with no failing test to notice. The escalated agent
starts cold; everything it needs is below.

File: `backend/src/evertold/api/auth.py`. Function: `claim`, currently starting at line 252,
decorated `@router.post("/claim", response_model=ClaimOut, responses={400: {"model": ClaimUnusableOut}})`
with signature `(payload: ClaimIn, request: Request, response: Response, db: Annotated[Session, Depends(get_session)]) -> ClaimOut | JSONResponse`.

Both helpers are already imported at the top of this module — do **not** add imports:
`resolve_current_person` from `evertold.auth.deps` (line 27) and `revoke_session` from
`evertold.auth.sessions` (line 34).

`resolve_current_person(request: Request, db: Session) -> CurrentPerson | None` reads the
session cookie and returns `None` for absent / unknown / revoked / expired / removed-person —
every failure mode is already one `None`, so no extra guarding is needed.
`CurrentPerson` is a frozen dataclass with `.person: Person` and `.session: DeviceSession`.
`revoke_session(session: Session, device_session: DeviceSession) -> None` is idempotent and
commits.

**Insert this block immediately before the existing `create_device_session(...)` call** (the
line reading `_, raw_token = create_device_session(`), which currently sits just after the
`token.purpose is LinkPurpose.invite` top-up block:

```python
    # The browser redeeming this link may already be signed in — a Viewer given a journal of
    # their own is the case this exists for (`FUTURE-IDEAS.md` item 1). Its cookie is about to
    # be overwritten either way, so that row becomes unreachable; without this it also stays
    # *live*, and elder sessions never expire, so the Steward's device list grows a phantom
    # device per re-claim and phase 1's `has_live_device` keeps counting it.
    #
    # Resolved before `create_device_session` and before `set_session_cookie`: after either,
    # the cookie no longer names the row being replaced.
    #
    # Same person only. A different person's session on this browser is the shared-tablet case:
    # the SPA already handles the handover by wiping the mirror (`sync/session.ts::adoptIdentity`),
    # and signing somebody else out from inside a claim is not this route's decision to make.
    existing = resolve_current_person(request, db)
    returning = existing is not None and existing.person.id == person.id
    if returning and existing is not None:
        logger.info(
            "Claim replaced device session %s for person %s", existing.session.id, person.id
        )
        revoke_session(db, existing.session)

    _, raw_token = create_device_session(
        db, person, label=device_label(request.headers.get("user-agent"))
    )
```

Then add `returning=returning,` to the `ClaimOut(...)` construction at the end of the function,
alongside `steward_name=_steward_name(db)`.

Two invariants to preserve, both easy to break here:

* `redeem_link(db, payload.token)` has already stamped `used_at` by this point. Nothing added
  above may raise, or a person's only link is burned for nothing. `resolve_current_person` and
  `revoke_session` are both total — no lookups that can 404, no exceptions to map.
* `if returning and existing is not None` is written that way for the type checker, not as
  belt-and-braces logic. Do not collapse it to `if returning:` — `mypy`/`pyright` cannot narrow
  `existing` through the separate boolean.

### Step 3 — The claim page reads as a return

**Model:** sonnet — one field on a type, four strings, and two conditional expressions on an
existing page.

**(a)** `frontend/src/lib/api/auth.ts`, in `ClaimResult` (line 21), after `steward_name`:

```ts
	/** Whether this browser was already signed in as this person before the link was redeemed. */
	returning: boolean;
```

**(b)** `frontend/src/lib/strings.ts`, inside `join:`, after `journalerAction` (line 342) and
after `viewerAction` (line 345) respectively:

```ts
		journalerReturningGreeting: (name: string) => `Welcome back, ${name} — your journal is ready.`,
		journalerReturningBody:
			"Everything you write here is yours. Everything you were already reading is still here too.",
```

```ts
		viewerReturningGreeting: (journaler: string) =>
			`You're back in — you're reading ${journaler}'s journal again.`,
		viewerReturningBody: 'This device is signed in again, and nothing you had is gone.',
```

`join.*` is elder-facing copy: `strings.copy.test.ts` applies `BANNED_TERMS` to it (`journaler`,
`viewer`, `entry`, `entries`, `sync`, `device session`, …). The four strings above avoid all of
them — keep it that way if the wording is adjusted.

**(c)** `frontend/src/routes/join/+page.svelte` — in the `phase === 'journaler'` branch (line
73), replace the heading and body expressions:

```svelte
		<h1 class="text-2xl font-semibold" data-testid="join-greeting">
			{result.returning
				? strings.join.journalerReturningGreeting(result.person_name)
				: strings.join.journalerGreeting(result.person_name)}
		</h1>
		<p>{result.returning ? strings.join.journalerReturningBody : strings.join.journalerBody}</p>
```

and the same shape in the `phase === 'viewer'` branch (line 84), keying off
`result.journaler_name ?? result.journal_title` exactly as the existing line does:

```svelte
		<h1 class="text-2xl font-semibold" data-testid="join-greeting">
			{result.returning
				? strings.join.viewerReturningGreeting(result.journaler_name ?? result.journal_title)
				: strings.join.viewerGreeting(result.journaler_name ?? result.journal_title)}
		</h1>
		<p>{result.returning ? strings.join.viewerReturningBody : strings.join.viewerBody}</p>
```

Leave the email-capture block and both buttons unchanged: a returning Viewer being offered the
optional email again is a small redundancy, and hiding it would mean a person who skipped it
years ago never gets asked twice.

### Step 4 — Tests

**Model:** haiku — every case, its setup and its expectation are in the table below, and
`test_claim_api.py` already has the helpers for minting links and asserting `ClaimOut`.

Extend `backend/tests/test_claim_api.py`. Fixtures: `backend/tests/conftest.py`; factories
`make_person`, `make_journal`, `make_link`, `login_as` from `backend/tests/factories.py`.

To give a `TestClient` a live session as a given person, redeem a claim link for them first (the
pattern `test_claim_api.py` already uses) — the cookie jar persists across requests on one
`TestClient`, which is what makes the second claim a *re-claim*.

## Tests

| Test name | Setup | Expected result |
|---|---|---|
| `test_reclaim_on_the_same_device_leaves_one_live_session` | Person P claims link A on `client`, then claims link B on the same `client` | Exactly one `DeviceSession` for P with `revoked_at is None`; the older row's `revoked_at` is set |
| `test_reclaim_reports_returning` | As above | Second response's `returning` is `True` |
| `test_first_claim_is_not_returning` | Fresh `client`, one claim | `returning` is `False` |
| `test_claim_does_not_revoke_a_different_persons_session` | Grandpa claims on `client`; Grandma then claims her own link on the same `client` | Grandpa's session still has `revoked_at is None`; `returning` is `False`; Grandma has exactly one live session |
| `test_claim_with_a_revoked_cookie_is_not_returning` | Person claims, their session is revoked directly, then they claim again with the stale cookie still set | `returning` is `False`, a new live session exists, nothing raises |
| `test_reclaim_still_signs_the_device_in` | Re-claim as above, then `GET /api/auth/status` on the same `client` | `signed_in` is `True` — the replacement cookie works |
| `test_reclaim_does_not_burn_the_link_on_the_revoke_path` | Re-claim | Response is 200 and the second `LinkToken.used_at` is stamped exactly once |
| `test_a_promoted_reader_reclaims_and_is_greeted_as_a_journaler` | Viewer with a grant and a live session, given a journal via `people_service.give_journal`, issued a claim link, redeems it on the same `client` | `role == "journaler"`, `returning is True`, `journal_title` is their own journal's title |

Also add to `frontend/src/lib/strings.copy.test.ts`'s run (no new test needed — it walks the
whole tree automatically) and confirm the four new `join.*` strings pass.

## Verification

```powershell
cd backend; uv run pytest tests/test_claim_api.py tests/test_auth_sessions.py -x -q
cd backend; uv run pytest tests/test_auth.py tests/test_links.py tests/test_admin_api.py -q
cd backend; uv run ruff check src tests
cd frontend; npm run lint; npm run check
cd frontend; npm run test:unit -- src/lib/strings.copy.test.ts
cd frontend; npx playwright test e2e/auth.spec.ts e2e/multi-role.spec.ts e2e/edge-states.spec.ts
```

`edge-states.spec.ts` is in the list because it exercises a revoked device and the
`/needs-link` fallback — the one existing spec that could notice a wrong revocation.
