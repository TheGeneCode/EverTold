# Strategy: Backend Hardening & Log-Hygiene Batch

## Overview

Five small hardening items from `docs/ENGINEERING-IMPROVEMENTS.md` §6, split into two
phases. Phase 1 is pure hygiene with no schema impact: demote the two anonymous-visitor
auth logs to `debug`, add `Cache-Control: no-store` to every `/api/*` response, kill the
`sqlite3` datetime-adapter `DeprecationWarning` and pin it as an error so it cannot come
back, and record the deliberate `X-Frame-Options` omission. Phase 2 closes the last gap in
the "tokens are stored hashed" invariant: `person.unsubscribe_token` becomes
`person.unsubscribe_token_hash`, with the raw token HMAC-derived from a data-volume secret
so the same opt-out link keeps working in an email opened weeks later.

The phases are split on the schema boundary, which is also the session boundary: Phase 1 is
five small, independent edits with no migration; Phase 2 is a migration plus a service
rewrite that must be reasoned about as one unit. Phase 1 is shippable on its own — nothing
in Phase 2 depends on it beyond both touching `docs/ops/SECURITY.md`.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Unsubscribe token derivation | `urlsafe_b64(HMAC-SHA256(secret, person.id))` | A hash cannot be reversed, so a hashed *random* token could never be re-emitted in a later email — the exact silent breakage `mail/prefs.py::ensure_unsubscribe_token`'s docstring forbids. A derived token is reproducible forever from a secret the database does not hold, so stability and hashed-at-rest both hold. |
| Where the HMAC secret lives | A 32-byte file on the data volume, minted lazily | Mirrors `instance.py::get_instance_id` exactly: zero configuration for the Steward, nothing to add to `.env`, nothing to forget on a new deploy. A DB-only leak (a Litestream replica, a checkpoint, an export archive) carries no usable credential. Rejected: an env var — it lives in the same compose file on the same NAS, so it buys no isolation and adds a required deploy step that, if forgotten, silently breaks every opt-out link. |
| Secret + instance-id file handling | Extract the read-or-mint logic into one `DataDirFile` helper | `instance.py` already carries the careful bits — the double-checked mint lock, the write-then-replace with a unique tmp name for Windows' non-atomic `replace()`. Duplicating that for a second file would duplicate the subtlety too (CLAUDE.md: zero code duplication). |
| Legacy plaintext tokens | Backfilled as `hash_token(<plaintext>)`, then the column is dropped | Links already sitting in inboxes keep resolving, because lookup hashes the presented token. They stop working once that person's next email carries the derived token — a bounded, one-time break rather than an immediate one for everybody. |
| Regression guard for the datetime warning | `filterwarnings = ["error:The default datetime adapter is deprecated:DeprecationWarning"]` | Message-scoped, so it fails the suite if a raw `sa.text()` INSERT loses its bindparam types again, without turning every unrelated third-party `DeprecationWarning` into a build break. |
| `X-Frame-Options` | Deliberately still absent; documented, not added | `frame-ancestors 'none'` supersedes it in every browser that can run the SvelteKit ES2020 bundle. Adding it would be a second place to keep in sync for zero coverage. |

## Architecture Overview

```
backend/src/evertold/
  datadir_file.py                  NEW  read-or-mint helper for data-volume files
  instance.py                      MOD  delegates to DataDirFile (behaviour unchanged)
  http_paths.py                    NEW  is_api_path(), shared by main.py + middleware
  main.py                          MOD  imports is_api_path instead of _is_api_path
  auth/deps.py                     MOD  two info logs -> debug
  middleware/security_headers.py   MOD  Cache-Control: no-store on /api/*; XFO note
  mail/secret.py                   NEW  get_unsubscribe_secret() -> bytes
  mail/prefs.py                    MOD  derive/hash the unsubscribe token
  models/people.py                 MOD  unsubscribe_token -> unsubscribe_token_hash
backend/alembic/versions/
  9c1e5b7a3d20_hash_person_unsubscribe_token.py   NEW  add+backfill+drop, reversible
backend/tests/
  test_security_headers.py         MOD  no-store cases
  test_ops_manifest.py             MOD  typed bindparams on the raw INSERT
  test_unsubscribe_secret.py       NEW  secret mint + stability
  test_mail_prefs.py               MOD  derived-token mint/lookup
  test_mail_context.py             MOD  assert against the derived token
  test_mail_asked.py               MOD  assert against the derived token
  test_migrations.py               MOD  backfill + round-trip
backend/pyproject.toml             MOD  filterwarnings
docs/ops/SECURITY.md               MOD  header table, XFO note, unsubscribe token
docs/ops/BACKUPS.md                MOD  the secret file must be in the restic set
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/auth/tokens.py::hash_token` | The one hashing function for every stored token. Phase 2 uses it verbatim — no second hashing path. |
| `backend/src/evertold/instance.py` | The read-or-mint + atomic-write pattern, generalised in Phase 2 Step 1 rather than copied. Its 14 tests in `tests/test_instance_id.py` are the regression backstop for that extraction. |
| `backend/src/evertold/main.py::_is_api_path` | Already implements the `//api/x` / `/API/x` normalisation the middleware needs. Moved, not reimplemented. |
| `backend/src/evertold/middleware/security_headers.py` | Already a raw-ASGI `http.response.start` header injector using `headers.setdefault`. `Cache-Control` slots straight in. |
| `backend/src/evertold/models/base.py::UTCDateTime` | The type to pin the raw-SQL bindparams to in Phase 1 Step 3. |
| `backend/tests/conftest.py` | `client`, `spa_client`, `db_session`, `app_db`, `instance` fixtures — no new fixtures are needed in either phase. |
| `backend/tests/test_security_headers.py::_make_request` | The bare-`Starlette` harness pattern for middleware unit tests that must not go through the real router. |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `backend-hardening-log-hygiene-batch-phase-01.md` | Log hygiene, no-store, warning pin | Anonymous auth rejections log at `debug`; every `/api/*` response carries `Cache-Control: no-store`; the datetime `DeprecationWarning` is gone and pinned as an error; `SECURITY.md` records the `X-Frame-Options` decision | — |
| 2 | `backend-hardening-log-hygiene-batch-phase-02.md` | Hashed unsubscribe token | `person.unsubscribe_token_hash` replaces the plaintext column; tokens are HMAC-derived from a lazily minted data-volume secret; existing links survive the migration | Phase 1 |

Each phase is sized to finish in one `/implement-plan` session (Phase 1: 5 steps, ~120 new
lines; Phase 2: 7 steps, ~330 new lines including tests).

## Deferred / Out of Scope

- **Adding `Cross-Origin-Opener-Policy` / `Cross-Origin-Resource-Policy`.** Considered in
  the sweep and declined for this batch: CORP on every response also blocks third-party
  hot-linking of the SPA's own assets, which is a behaviour change beyond the stated scope.
  Worth its own small pass if a future item wants cross-origin isolation.
- **Adding `X-Frame-Options: DENY`.** Redundant with `frame-ancestors 'none'`; the decision
  is recorded in `docs/ops/SECURITY.md` instead so the next reviewer does not re-open it.
- **Rotating the unsubscribe secret.** There is no rotation command; the design self-heals
  (a changed or lost secret re-derives and rewrites each person's stored hash on their next
  email), which is enough for v1. A deliberate "invalidate every opt-out link" operation is
  not a thing any family needs.
- **Hashing `dev_session_token`.** It is a dev-only convenience credential whose value is
  public knowledge by design (`.env.example`), not a stored credential.
- **Demoting the other `resolve_current_person` logs.** "Rejected a session for removed
  person" and "Rejected an expired session" stay at `info`: they are rare and each one is a
  real event an operator would want to see.

## End-to-End Verification

After both phases:

```
cd backend
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest tests -q -n auto
```

The suite must report **zero warnings** — the `filterwarnings` entry added in Phase 1 turns
a reappearance of the datetime adapter warning into a failure.

Manual smoke (Phase 2's stability invariant, which no single unit test covers end to end):

1. `EVERTOLD_DEV_MAILBOX=true EVERTOLD_MAIL_ENABLED=true uv run uvicorn evertold.main:create_app --factory`
2. Trigger two emails to the same person (e.g. run the cadence tick twice via
   `POST /api/dev/run-jobs`), then read both messages out of the dev mailbox directory.
3. Assert the `#`-fragment token in both messages is **identical**, and that
   `SELECT unsubscribe_token_hash FROM person` never contains either raw value.
4. `POST /api/unsubscribe` with the token from the *first* message and confirm it still
   flips the toggle — that is the "a link in last month's email still works" invariant.
