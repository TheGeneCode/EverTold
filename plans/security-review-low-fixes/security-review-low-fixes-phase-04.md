## Phase Context
Phase 4 of 6. Phases 1–3 closed BACKLOG #33–#37 and #39; phase 3 added
`EVERTOLD_LOGIN_FAILURES_PER_ACCOUNT_PER_HOUR` to `.env.example` and `frontend/e2e/instances.ts`.
This phase closes #38 (first-run setup is first-come over the public tunnel) by requiring a
setup code on `/api/auth/bootstrap`. Index:
`plans/security-review-low-fixes/strategy-security-review-low-fixes.md`.
Run after `security-review-low-fixes-phase-03.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes
from its checkpoint.

# Plan: First-run setup code (BACKLOG #38)

## Context
`/api/auth/bootstrap` is open until a Steward exists. In production `cloudflared` publishes the
hostname as soon as the app is healthy, and `/api/auth/status` advertises
`setup_complete: false`, so the first stranger to POST becomes the Steward. After this phase
bootstrap needs a setup code that only the person with shell or log access to the box can read.
The code comes from `EVERTOLD_SETUP_CODE` if set. Otherwise it is minted once into the data
directory and printed in the app log on every boot until setup is done.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Bootstrap route | `backend/src/evertold/api/auth.py::bootstrap` (~line 122); docstring currently says "there is no setup code to fetch from a log" — that decision is reversed here |
| `BootstrapIn` | `backend/src/evertold/api/schemas/auth.py:18` |
| Minted data-dir file | `backend/src/evertold/datadir_file.py::DataDirFile(filename, *, max_len, label)`; shape to copy: `backend/src/evertold/auth/link_secret.py` (read it for the exact `get`/mint call pattern) |
| Startup hook | `backend/src/evertold/main.py::_lifespan` (~line 150; reservoir load in a `try/except OperationalError`) |
| Steward-exists probe | `backend/src/evertold/api/auth.py::_steward_exists` |
| Settings | `backend/src/evertold/config.py` |
| Test autouse env fixtures | `backend/tests/conftest.py` (`_disable_email_worker` pattern, ~line 60) |
| Test bootstrap callers | `backend/tests/factories.py::steward_client` (line ~312); `backend/tests/test_auth_sessions.py` (`_BOOTSTRAP`, 4 uses); bootstrap tests in `backend/tests/test_auth.py` (grep `bootstrap`) |
| Frontend | `frontend/src/lib/api/auth.ts::bootstrap` (line 40), `frontend/src/lib/api/auth.test.ts` (lines ~108, 125), `frontend/src/routes/setup/+page.svelte`, `frontend/src/lib/strings.ts` `setup:` block (~line 64) |
| e2e | `frontend/e2e/instances.ts::backendEnv`, `frontend/e2e/global-setup.ts::bootstrap` (line ~39), `frontend/e2e/onboarding-drill.spec.ts` (fills `setup-name`/`setup-password`, ~line 71) |

## Approach
A new `auth/setup_code.py` owns the code. `current_setup_code()` returns the normalised env
value if set, otherwise the `DataDirFile("setup_code")` value. That value is minted as
`XXXX-XXXX-XXXX` from an unambiguous alphabet so a person can read it out of a log and type it.
`setup_code_matches(candidate)` normalises both sides (upper-case, drop spaces and hyphens) and
compares with `hmac.compare_digest`. `announce_setup_code(session)` logs the code at WARNING
while no Steward exists, and is called from `_lifespan` on every boot. Bootstrap order is: rate
limit, then 409 if already set up, then 403 on a wrong code. A finished instance keeps
answering "already set up" and never says whether a code was right. The code is not deleted
after setup: it is useless once a Steward exists, and deleting it would add a write path.
Rejected: holding `cloudflared` back until setup is done. Compose cannot depend on
application state.

## Implementation Steps
**Model profile:** 0 opus · 6 sonnet · 0 haiku

### Step 1 — `auth/setup_code.py` and the setting
**Model:** sonnet — modelled on `auth/link_secret.py`
- `c:\Users\localuser\dev\evertold\backend\src\evertold\config.py`: add
  `setup_code: str | None = None` with a comment explaining that this is the first-run code. Unset means one is
  minted into the data dir and printed in the log until a Steward exists. Blank is treated as unset.
  Add a validator that turns blank or whitespace into `None`, if config already uses that pattern
  anywhere (grep `field_validator` in config.py); otherwise handle blank in `current_setup_code`.
- New `c:\Users\localuser\dev\evertold\backend\src\evertold\auth\setup_code.py`:
  ```python
  """The first-run setup code (BACKLOG #38).

  `/api/auth/bootstrap` is reachable over the public tunnel before anyone has set up the
  instance, so creating the first Steward needs a code only someone with access to the box
  can read: `EVERTOLD_SETUP_CODE` if the owner set one, otherwise a code minted into the data
  directory and printed in the app log on every boot until a Steward exists.
  """
  _ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
  _GROUPS, _GROUP_LEN = 3, 4
  _FILE = DataDirFile("setup_code", max_len=64, label="setup code")

  def _mint() -> str: ...          # secrets.choice over _ALPHABET, "-".join of 3 groups of 4
  def normalise(code: str) -> str: # upper(), strip spaces and "-"
  def current_setup_code() -> str: # settings.setup_code (stripped) if truthy else _FILE value
  def setup_code_matches(candidate: str) -> bool:
      return hmac.compare_digest(normalise(candidate).encode(), normalise(current_setup_code()).encode())
  def announce_setup_code(session: Session) -> None:
      """Log the code at WARNING while no Steward exists; silent once one does."""
  ```
  Copy how `auth/link_secret.py` calls `DataDirFile` (data dir from `get_settings().data_dir`, or
  whatever attribute that file uses, and the mint callable). The steward-exists query must not import
  from `api/`: move `_steward_exists` from `api/auth.py` to
  `people/service.py::steward_exists(session) -> bool` and have both call sites use it (zero
  duplication). The log line: `"Evertold is not set up yet. Setup code: %s — enter it on the /setup page."`.
  When the env var is set, log `"Evertold is not set up yet. Use the setup code from EVERTOLD_SETUP_CODE."`
  and do not echo the owner's chosen value.

### Step 2 — Bootstrap requires the code; startup announces it
**Model:** sonnet — two call sites
- `c:\Users\localuser\dev\evertold\backend\src\evertold\api\schemas\auth.py::BootstrapIn`: add
  `setup_code: str = Field(min_length=1, max_length=64)`.
- `c:\Users\localuser\dev\evertold\backend\src\evertold\api\auth.py::bootstrap`: after the 409 check,
  `if not setup_code_matches(payload.setup_code): logger.warning("Refused a bootstrap with a wrong setup code"); raise HTTPException(status_code=403, detail=_WRONG_SETUP_CODE)`,
  with `_WRONG_SETUP_CODE = "That setup code isn't right. It's printed in the app's log (docker compose logs app)."`.
  Rewrite the docstring to say why the code exists (public tunnel before setup) and where it comes
  from. Keep the concurrent-bootstrap recount.
- `c:\Users\localuser\dev\evertold\backend\src\evertold\main.py::_lifespan`: after the reservoir block,
  in its own `try/except OperationalError` (unmigrated DB → skip quietly, like the reservoir), run
  `with db.session_scope() as session: announce_setup_code(session)`.

### Step 3 — Backend test wiring
**Model:** sonnet — mechanical across named files
- `c:\Users\localuser\dev\evertold\backend\tests\factories.py`: add `SETUP_CODE = "TEST-SETUP-CODE"` beside
  `STEWARD_PASSWORD`. `steward_client` sends `"setup_code": SETUP_CODE`.
- `c:\Users\localuser\dev\evertold\backend\tests\conftest.py`: add an autouse fixture
  `_fixed_setup_code(monkeypatch)` that sets `EVERTOLD_SETUP_CODE` to `factories.SETUP_CODE`, in the same
  style as `_disable_email_worker`. Import the constant, don't restate it.
- Update every direct POST in `backend/tests/test_auth_sessions.py` (`_BOOTSTRAP`) and
  `backend/tests/test_auth.py` to include `setup_code`. Run
  `grep -rn "auth/bootstrap\|_BOOTSTRAP" backend/tests` and fix every hit.

### Step 4 — Frontend setup page
**Model:** sonnet — one form field
- `c:\Users\localuser\dev\evertold\frontend\src\lib\api\auth.ts::bootstrap`: the input type gains
  `setup_code: string`. Update `auth.test.ts` expectations.
- `c:\Users\localuser\dev\evertold\frontend\src\routes\setup\+page.svelte`: add `let setupCode = $state('')`.
  Put a first field before the name: label `strings.setup.codeLabel`, help text
  `strings.setup.codeHint` shown always (help before the mistake, as the password hint does),
  `autocomplete="one-time-code"`, `autocapitalize="characters"`, `data-testid="setup-code"`,
  `required`. Send `setup_code: setupCode.trim()`.
- `c:\Users\localuser\dev\evertold\frontend\src\lib\strings.ts` `setup:` add
  `codeLabel: 'Setup code'` and
  `codeHint: "It's in the app's log the first time Evertold starts — run: docker compose logs app"`.

### Step 5 — e2e wiring and docs
**Model:** sonnet — named call sites
- `c:\Users\localuser\dev\evertold\frontend\e2e\instances.ts`: `export const E2E_SETUP_CODE = 'E2E-SETUP-CODE';`
  and in `backendEnv` add `EVERTOLD_SETUP_CODE: E2E_SETUP_CODE`. The drill config already uses
  `backendEnv`.
- `frontend/e2e/global-setup.ts::bootstrap`: include `setup_code: E2E_SETUP_CODE` in the body.
- `frontend/e2e/onboarding-drill.spec.ts`: before `setup-name`, fill
  `getByTestId('setup-code')` with `E2E_SETUP_CODE`.
- `grep -rn "auth/bootstrap\|setup-name" frontend/e2e frontend/src` and update any remaining caller.
- `c:\Users\localuser\dev\evertold\.env.example`: add, with the comment above the key:
  ```
  # First-run setup code. Leave blank: Evertold mints one and prints it in `docker compose logs
  # app` until the first Steward is created. Set it only if you'd rather choose your own.
  EVERTOLD_SETUP_CODE=
  ```
- Update the first-run instructions in `README.md` and the deploy doc under `docs/ops/`
  (`grep -rln "/setup\|first Steward\|bootstrap" README.md docs/ops`) with one line each:
  read the code from `docker compose logs app`. Add `## First-run setup` to `docs/ops/SECURITY.md`
  covering the threat, the mechanism, and the fact that the code is useless after setup.

### Step 6 — Tests, then backlog
**Model:** sonnet — from the Tests table
Write the Tests-table cases: setup_code unit cells in a new `backend/tests/test_setup_code.py`
(pure, no client), endpoint cases in `backend/tests/test_auth.py`. Then in
`c:\Users\localuser\dev\evertold\docs\BACKLOG.md`, remove #38 from `## Open`, adjust the intro range,
and add the closing paragraph.

## Tests
| Test | Setup | Expected |
|---|---|---|
| `test_bootstrap_rejects_wrong_setup_code` | fresh app; POST bootstrap with `setup_code="WRONG"` | 403; `/api/auth/status` still `setup_complete: false` |
| `test_bootstrap_accepts_code_case_and_hyphen_insensitive` | env code `TEST-SETUP-CODE`; send `"test setup code"` | 200 |
| `test_bootstrap_missing_code_is_422` | body without `setup_code` | 422 |
| `test_bootstrap_after_setup_is_409_regardless_of_code` | Steward exists; POST with wrong code | 409 (not 403) |
| `test_minted_code_shape_and_persistence` (`test_setup_code.py`) | env unset (`monkeypatch.delenv`), `tmp_path` data dir, `get_settings.cache_clear()` | matches `^[A-HJ-NP-Z2-9]{4}-…{4}-…{4}$`; second call returns same value |
| `test_env_code_overrides_file` | env set | `current_setup_code()` equals env; no `setup_code` file written |
| `test_blank_env_falls_back_to_minted` | env `"  "` | minted value |
| `test_announce_logs_code_only_before_setup` (`caplog`) | DB without Steward, env unset → announce; then add Steward → announce | first logs the code at WARNING; second logs nothing |
| `test_announce_does_not_echo_env_code` | env set, no Steward | log line has no env value |

## Verification
- `just check-fast`
- `just check-e2e-smoke e2e/auth.spec.ts e2e/shell-guard.spec.ts`
- `just drill-onboarding` (the drill config is separate from the smoke tier and covers the `/setup` form)
- Smoke (intent): delete a scratch data dir and run `just dev-api`. The log shows
  `Setup code: XXXX-XXXX-XXXX`. `/setup` refuses a wrong code with the kind copy and accepts the logged
  one. Restart: no code is logged.
