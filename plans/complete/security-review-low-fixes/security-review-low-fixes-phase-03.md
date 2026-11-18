## Notes for future plans
- Any route that can hand a `Prompt` to a non-Journaler must serialise with `PromptOut.for_reader(p, sees_facts=p.journal_id in journals_written_by(...))`, never `model_validate` (BACKLOG #35).
- `Prompt` now has two FKs to `person`; `Prompt.author` pins `foreign_keys=[author_person_id]`. Any new `Prompt`→`Person` relationship must pin its own `foreign_keys`, or the mapper fails with `AmbiguousForeignKeysError`.
- Code that soft-deletes a prompt must also set `deleted_by_person_id`, and clear it on restore. A NULL stamp blocks the asker from restoring it (BACKLOG #36).
- Migration head is now `4e1e82354994`.

## Phase Context
Phase 3 of 6. Phases 1–2 closed BACKLOG #33–#36 and added
`journals/visibility.py::journals_written_by(session, person_id) -> frozenset[str]`, which this
phase reuses. This phase closes #37 (sync pull tombstones reveal a Viewer's hidden entries)
and #39 (login throttling per-address only; limiter prune uses the caller's window). Index:
`plans/security-review-low-fixes/strategy-security-review-low-fixes.md`.
Run after `security-review-low-fixes-phase-02.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes
from its checkpoint.

# Plan: Sync tombstones & login throttling (BACKLOG #37, #39)

## Context
`/api/sync/pull` emits a `Tombstone(id, rev)` for every entry in a reachable journal that fails
`visible_entry_filter`. That includes the Journaler's private drafts and conflict copies, so a Viewer
learns how many hidden entries exist and sees a fresh tombstone on every autosave. Login is
throttled per source address only, so an IPv6 /64 gives one attacker effectively unlimited
buckets against the single public Steward name. And `RateLimiter._prune` sweeps with whichever
window the current caller uses, so a burst of 1-minute sync buckets can wipe the 1-hour login
buckets. After this phase drafts leave no trace in a non-Journaler's pull, the login
account has its own failure ceiling, IPv6 buckets by /64, and each bucket expires on its own
window.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Pull partition | `backend/src/evertold/sync/service.py::pull`: `live_entries` / `entry_tombstones` (~lines 264-268) |
| Entry status enum | `from evertold.models import EntryStatus` (`draft`, `published`); the only status writes are creation (`journals/service.py:264,580`, both `draft`) and publish (`:334`) |
| Journaler's journals | `from evertold.journals.visibility import journals_written_by` (added in phase 2) |
| Limiter | `backend/src/evertold/auth/ratelimit.py` (`RateLimiter.check`, `_prune`, `client_bucket`, `session_bucket`, `client_ip`) |
| Login route | `backend/src/evertold/api/auth.py::login` (~line 164), `_enforce_rate_limit`, `_TOO_MANY_ATTEMPTS` |
| Settings | `backend/src/evertold/config.py` (`login_attempts_per_hour` at line 61 — copy its `Field(default=..., ge=1, le=1000)` shape) |
| Env template | `.env.example` (rate-limit block near line 60-71) |
| e2e backend env | `frontend/e2e/instances.ts::backendEnv` (lines ~92-113, `EVERTOLD_LOGIN_ATTEMPTS_PER_HOUR: '500'`) |
| Existing suites | `backend/tests/test_sync_api.py`, `backend/tests/test_ratelimit_sync_search.py`, `backend/tests/test_auth.py`; `limiter.reset()` autouse in `backend/tests/conftest.py:31` |

## Approach
**#37.** Tombstone a not-visible entry only when the caller writes that journal, or when the entry is
`published`. No other entry can be in a non-Journaler's mirror: drafts (conflict copies
included) never pass `visible_entry_filter` for anyone but their writer, and publishing cannot
be undone. So the failure mode can only be an extra tombstone, never a stale entry left in a
mirror. This needs no schema change. The remaining gap is a published entry that was private from
the start, which still tombstones. It is documented and accepted.
**#39.** Each `_Bucket` remembers its window and `_prune` uses it. A `blocked()`/`record()` pair
counts failures only. Login gets a second bucket keyed on the submitted name that counts wrong
passwords only, so the real Steward's correct password never adds to it. If an attacker uses up
that budget, `/forgot` → `/reset` signs the Steward in through separate buckets. `client_bucket`
and `session_bucket` collapse IPv6 addresses to their /64. Rejected: a global all-accounts
counter. There is one password-bearing role, so per-account covers it.

## Implementation Steps
**Model profile:** 1 opus · 4 sonnet · 0 haiku

### Step 1 — Tombstone only what could have been seen (#37)
**Model:** opus — silent-failure invariant: under-tombstoning would leave content in a mirror
`c:\Users\localuser\dev\evertold\backend\src\evertold\sync\service.py::pull`:
- After `page_entries` is built, compute `own = journals_written_by(session, person_id)`, imported
  from `evertold.journals.visibility`. Call it once per pull.
- Replace the `entry_tombstones` comprehension with
  ```python
  # A row this caller could never have mirrored gets no tombstone (BACKLOG #37): its id,
  # count and edit timing are themselves information. Only two kinds can ever have been
  # visible to someone: anything in a journal they write, and a published entry (drafts —
  # conflict copies included — never pass `visible_entry_filter` for anyone but their
  # writer, and publishing is one-way: `journals/service.py::publish_entry` is the only
  # status write after creation). Erring wide is safe; erring narrow would strand a
  # withdrawn entry in a mirror. Residual, accepted: a published entry private from the
  # start still tombstones.
  entry_tombstones = [
      Tombstone(row.id, row.rev)
      for row in page_entries
      if row.id not in visible_ids
      and (row.journal_id in own or row.status is EntryStatus.published)
  ]
  ```
  Check the actual name of the publish function at `journals/service.py:334` and use it in the comment.
- Confirm by reading that `new_cursor` is still computed from `page` (all fetched rows). It is today,
  at `new_cursor = page[-1][1].rev`. A suppressed tombstone must still advance the cursor, or the client
  would re-fetch the same rows forever.
- Update `pull`'s docstring paragraph about entries to state the rule.
- Reactions: leave them unchanged. A reaction can only exist on an entry someone could read. Say so in
  one comment line by the reaction partition.

### Step 2 — Limiter: per-bucket window, failure counting, IPv6 /64 (#39a)
**Model:** sonnet — contained module with direct unit tests
`c:\Users\localuser\dev\evertold\backend\src\evertold\auth\ratelimit.py`:
- `_Bucket` gains `window: timedelta`. `check` stores `limit.window` when it creates a bucket.
- `_prune(self, now: datetime) -> None` drops buckets where `now - held.started_at >= held.window`.
  Update the one caller in `check`.
- Add
  ```python
  def blocked(self, bucket: str, limit: RateLimit, *, now: datetime | None = None) -> bool:
      """True when `bucket` has already spent its budget in the current window. Records nothing."""
  def record(self, bucket: str, limit: RateLimit, *, now: datetime | None = None) -> None:
      """Count one attempt (a failure, for failure-only buckets) without deciding anything."""
  ```
  Both take the lock. `record` shares the start-or-increment logic with `check`: extract a private
  `_hit(bucket, limit, moment) -> _Bucket` that both call (zero duplication), with `check`
  returning `_hit(...).attempts <= limit.max_attempts`. `blocked` treats an elapsed window as not blocked.
- Add `def _bucket_address(address: str) -> str:`. It parses with `ipaddress.ip_address`. On
  `ValueError` it returns the input unchanged (covers `"unknown"`). For IPv6 it returns
  `str(ipaddress.IPv6Network(f"{address}/64", strict=False).network_address) + "/64"`, after first
  unwrapping an IPv4-mapped address (`ip.ipv4_mapped`) to the IPv4 string. IPv4 is returned unchanged.
  `client_bucket` and `session_bucket`'s address fallback both call
  `_bucket_address(client_ip(request))`. `client_ip` itself is unchanged, because logging should
  keep the full address.
- Update the module docstring: login and claim, sync and search; windows are per bucket.

### Step 3 — Per-account login failure ceiling (#39b)
**Model:** sonnet — wiring with a named setting
- `c:\Users\localuser\dev\evertold\backend\src\evertold\config.py`: add after
  `login_attempts_per_hour`:
  `login_failures_per_account_per_hour: int = Field(default=20, ge=1, le=1000)`, with a comment:
  wrong passwords for one Steward name, from any address; correct passwords never count.
- `c:\Users\localuser\dev\evertold\backend\src\evertold\api\auth.py::login`:
  ```python
  account_limit = RateLimit(
      max_attempts=get_settings().login_failures_per_account_per_hour, window=timedelta(hours=1)
  )
  account_bucket = f"login:account:{payload.display_name}"
  ```
  After `_enforce_rate_limit(request, "login")` and before the DB lookup: if
  `limiter.blocked(account_bucket, account_limit)`, log a warning (no name in the log line) and
  raise the same 429 `_TOO_MANY_ATTEMPTS`. In the reject branch, call
  `limiter.record(account_bucket, account_limit)` before raising 401. The check runs before
  `verify_password`, so a blocked name costs no argon2 work. That is fine, because the per-address
  bucket already ran. Unknown names get buckets too, so a blocked response says nothing about
  whether the name exists.
- `c:\Users\localuser\dev\evertold\.env.example`: add, under the login/claim rate-limit keys (comment
  on the line above, never inline):
  ```
  # Wrong passwords allowed per hour for one Steward name, from every address combined. A
  # correct password never counts. Locked out? "Forgot password" still works.
  EVERTOLD_LOGIN_FAILURES_PER_ACCOUNT_PER_HOUR=20
  ```
- `c:\Users\localuser\dev\evertold\frontend\e2e\instances.ts::backendEnv`: add
  `EVERTOLD_LOGIN_FAILURES_PER_ACCOUNT_PER_HOUR: '500'` beside the other raised limits.
- `c:\Users\localuser\dev\evertold\docs\ops\SECURITY.md` `## Rate limits`: one paragraph on the
  per-account bucket, the IPv6 /64 rule, and per-bucket windows.

### Step 4 — Tests
**Model:** sonnet — from the Tests table
Limiter unit cells go in `backend/tests/test_ratelimit_sync_search.py`, or a new
`backend/tests/test_ratelimit.py` if that file is subject-specific. Pure functions, no `client`:
call `RateLimiter()` directly with injected `now`. Login cases go in `backend/tests/test_auth.py`,
sync cases in `backend/tests/test_sync_api.py`. Build entries with whatever factory that file
already uses for a draft, a published private entry and a conflict copy.

### Step 5 — Backlog bookkeeping
**Model:** sonnet — doc edit
`c:\Users\localuser\dev\evertold\docs\BACKLOG.md`: remove 37 and 39 from `## Open`, adjust the
intro's remaining range, and add closing paragraphs. #37 names the residual (published-private still
tombstones), which is also listed under the strategy's Deferred.

## Tests
| Test | Setup | Expected |
|---|---|---|
| `test_pull_viewer_gets_no_tombstone_for_private_draft` | Journaler autosaves a private draft; Viewer with grant pulls from cursor 0 | draft id absent from `entry_tombstones` and `entries`; `new_cursor` ≥ draft's rev |
| `test_pull_viewer_gets_no_tombstone_for_conflict_copy` | create a conflict copy (`journals.service.create_conflict_copy`) | absent for Viewer |
| `test_pull_viewer_still_tombstones_entry_made_private` | published shared entry; Viewer pulls (sees it); Journaler sets visibility private; Viewer pulls from prior cursor | entry id in `entry_tombstones` |
| `test_pull_viewer_tombstones_trashed_published_entry` | published shared entry trashed | in Viewer's tombstones |
| `test_pull_journaler_still_gets_own_draft_tombstone_on_trash` | Journaler trashes own draft; Journaler pulls | in Journaler's tombstones |
| `test_prune_keeps_long_window_buckets` | limiter with 1-hour login bucket at t0; fill to `_PRUNE_THRESHOLD` with 1-minute buckets via monkeypatched threshold (e.g. 3); add a new 1-minute bucket at t0+2min | login bucket survives with its count |
| `test_blocked_and_record` | `record` × max; `blocked` | False before max, True at max; True→False after window |
| `test_bucket_address_ipv6_collapses_to_64` | `2001:db8::1` and `2001:db8::ffff:1` | same key; `2001:db8:0:1::1` differs |
| `test_bucket_address_ipv4_and_unknown_unchanged` | `203.0.113.5`, `unknown`, `::ffff:203.0.113.5` | unchanged / unchanged / `203.0.113.5` |
| `test_login_account_ceiling_spans_addresses` | `EVERTOLD_LOGIN_FAILURES_PER_ACCOUNT_PER_HOUR=2`, `EVERTOLD_TRUSTED_PROXY=1`, `get_settings.cache_clear()`; 2 wrong logins with different `CF-Connecting-IP`; third from a new IP with the **right** password | third is 429 |
| `test_login_correct_password_does_not_count` | limit 2; 3 correct logins | all 200 |

## Verification
- `just check-fast`
- `just check-e2e-smoke e2e/auth.spec.ts e2e/offline.spec.ts e2e/revoke.spec.ts`
- Smoke (intent): `just dev-api`. POST `/api/auth/login` with a wrong password 21 times for the
  Steward name. The 21st returns 429 even after changing `EVERTOLD_TRUSTED_PROXY=1` and the
  `CF-Connecting-IP` header between calls. `/api/auth/forgot` still answers 202.
