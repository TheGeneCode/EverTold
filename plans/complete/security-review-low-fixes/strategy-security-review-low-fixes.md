# Strategy: Security review — Low fixes (BACKLOG #33–#43)

## Overview

Closes the eleven Low findings from the 2026-11-13 whole-application security review
(`docs/BACKLOG.md` items 33–43; the Medium items 28–32 shipped as
`plans/complete/security-review-medium-fixes/`). They cluster into five areas: **auth links
and Steward identity** (#33 claim ignores link purpose, #34 a reset leaves other links live and
a Steward's email changes with no re-authentication), **prompt privacy** (#35 a Viewer's
question renders Journaler-only facts back to Viewers, #36 an asker can undo someone else's
retirement), **sync and throttling** (#37 pull tombstones reveal hidden entries, #39 login
throttling is per-address only and the prune is wrong), **first-run** (#38 bootstrap is
first-come over the public tunnel), and **deploy hygiene** (#40 duplicate
`EVERTOLD_TRUSTED_PROXY`, #41 committed cookie jar, #42 open rest-server, #43 no dependency
automation and a root container). End state: every link is redeemable only on its own route
and dies with a password reset; a Steward's email changes only with their password; no
non-Journaler ever receives text rendered from life facts; only the person who withdrew a
question can bring it back; drafts and conflict copies leave no trace in a Viewer's pull; login
has a per-account failure ceiling, IPv6 buckets by /64, and pruning respects each bucket's own
window; bootstrap requires a setup code; `.env.example` has one `TRUSTED_PROXY` (0) with the
prod overlay setting 1; the dev port binds to localhost; the cookie jar is gone; the restic
repository needs credentials; dependabot watches every ecosystem; CI audits weekly; actions
and base images are digest-pinned; the app process runs as a non-root user. Phased so each
phase fits one `/implement-plan` session; the non-root container is its own phase because it
is the one change that can break the NAS deploy.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| #33 purpose check | `claim()` refuses any purpose other than `claim`/`invite` with the same `ClaimUnusableOut` 400; `LinkReissueIn.purpose` narrowed to `Literal["claim","invite"]` | One outcome for every unusable link (no oracle). Narrowing the admin re-issue closes the on-screen mint of a reset link, which only `/forgot` should mint. |
| #34 links on reset | New public `auth/links.py::invalidate_unused_links(session, *, person_id, purposes=ALL)`; `reset_password` burns every purpose; `people/service.py::remove_person` switches from the private `_invalidate_unused` import to it | Zero duplication; the private import across modules goes away. |
| #34 email change | `PATCH /api/auth/me` requires `current_password` when the caller is a Steward and `email` is in the payload; checked under its own `reauth` rate-limit bucket. `PATCH /api/admin/people/{id}/contact` refuses an `email` change for a Steward target (409) | One password UI (the Steward's own Settings), not two. Rate-limited because an intruder with a stolen session could otherwise brute-force the password via this route. |
| #35 facts leak | Keep storing the rendered text (the Journaler's pile needs it); every serializer that can reach a non-Journaler goes through `PromptOut.for_reader(prompt, sees_facts=...)`, which substitutes `template_text` and `{}` for `rendered_text`/`render_context`. `AskOut` always shows `template_text` | Store-unrendered would make the elder read a literal `{name}`. Redact-at-the-edge keeps one stored truth and one rule. |
| #36 who trashed | New nullable `prompt.deleted_by_person_id` FK (migration). Withdraw stamps the asker; `retire_prompt` stamps its `person_id`; restore is allowed only when `deleted_by_person_id == asker`, and clears the column | Smallest schema that answers the question. Rows trashed before the migration have NULL, so the asker cannot restore them (conservative). Not exported: it is metadata about the trash, not a memory. |
| #37 tombstones | No schema. A not-visible entry is tombstoned to the caller only if the caller writes that journal **or** `entry.status == published` | Drafts never become visible to a non-Journaler and publishing cannot be undone (`journals/service.py:334` is the only status write besides creation), so a draft can never be in a Viewer's mirror. This closes the draft-count and autosave-timing leak, conflict copies included. The fail direction is "too many tombstones", never "stale content left in a mirror". Remaining gap: a published entry that was private from the start still tombstones (count and edit timing). Accepted and documented. |
| #39 limiter | `_Bucket` stores its own `window`, `_prune(now)` uses it; new `blocked()`/`record()` pair for failure-only counting; IPv6 bucketed by /64; login gets a per-account failure bucket (`login_failures_per_account_per_hour`, default 20) | Failure-only counting means the real Steward's correct password never adds to the count. If an attacker exhausts the budget, `/forgot` → `/reset` signs the Steward in through a different bucket. |
| #38 setup code | `auth/setup_code.py`: `EVERTOLD_SETUP_CODE` if set, else a `DataDirFile("setup_code")` minted as `XXXX-XXXX-XXXX` (unambiguous alphabet), logged at WARNING on every boot while no Steward exists; `BootstrapIn.setup_code` is required and compared after normalisation with `hmac.compare_digest` | The owner already reads `docker compose logs` during first deploy. The env override makes tests and e2e deterministic. Rejected: holding `cloudflared` back until setup (it would need a compose dependency on application state). |
| #40 trusted proxy | `.env.example` carries one key, `=0`; `docker-compose.prod.yml` sets `EVERTOLD_TRUSTED_PROXY=1` in the `app` service's `environment:` (which wins over `env_file`); the dev override binds `${EVERTOLD_DEV_BIND:-127.0.0.1}:8081:8000` | The prod-only value lives in the prod-only file. LAN phone testing stays possible by opting in. |
| #42 rest-server | `--htpasswd-file` + `--private-repos`; repository user `evertold` (matches the existing `C:\restic-repos\evertold` path, so no move); credentials in `RESTIC_REPOSITORY` | Fix as specified in the backlog. Plain-HTTP credentials on the LAN are a remaining risk, documented; TLS is deferred. |
| #43 automation | dependabot: `uv` (/backend), `npm` (/frontend), `docker` (/ and /ops), `docker-compose` (/), grouped minor+patch; new `.github/workflows/audit.yml` (weekly + manual) running `just audit`; every `uses:` SHA-pinned; every `FROM` digest-pinned | Dependabot's docker and github-actions ecosystems update digest and SHA pins, so pinning costs no manual upkeep. |
| #43 non-root | Image creates `evertold` (uid/gid 10001); `entrypoint.sh` runs as root only long enough to `chown` drift in `/data` to 10001, then re-execs itself via `setpriv --reuid/--regid --init-groups --no-new-privs`; Python runs from `/app/.venv/bin` (on `PATH`), not `uv run`; every `compose exec app` in scripts/docs runs `-u evertold` | Self-heals the root-owned files that host-side restores, the Litestream sidecar and old exec'd processes leave in `/data`, with no manual `chown` step on the NAS. Rejected: `USER` in the Dockerfile plus a one-off host `chown`, because the next root-run restore would break it again. |

## Architecture Overview

```
backend/src/evertold/
  api/auth.py                    MOD (p1) claim purpose guard, reset burns links, patch_me reauth
                                 MOD (p3) per-account login failure bucket
                                 MOD (p4) bootstrap requires setup code
  auth/links.py                  MOD (p1) invalidate_unused_links (public), _invalidate_unused removed
  people/service.py              MOD (p1) remove_person uses invalidate_unused_links
  api/admin/people.py            MOD (p1) contact patch refuses a Steward's email
  api/schemas/auth.py            MOD (p1) MePatch.current_password; (p4) BootstrapIn.setup_code
  api/schemas/admin.py           MOD (p1) LinkReissueIn.purpose narrowed
  api/schemas/prompts.py         MOD (p2) PromptOut.for_reader, AskOut uses template_text
  journals/visibility.py         MOD (p2) journals_written_by (reused p3)
  api/viewer.py, api/sync.py     MOD (p2) redacted serialisation
  models/prompt.py               MOD (p2) deleted_by_person_id
  prompts/authoring.py, prompts/actions.py MOD (p2) stamp / check deleted_by
  alembic/versions/<rev>_add_prompt_deleted_by.py NEW (p2)
  sync/service.py                MOD (p3) tombstone rule
  auth/ratelimit.py              MOD (p3) per-bucket window, blocked/record, IPv6 /64
  config.py                      MOD (p3) login_failures_per_account_per_hour; (p4) setup_code
  auth/setup_code.py             NEW (p4)
  main.py                        MOD (p4) announce setup code at startup
frontend/src/
  lib/api/auth.ts                MOD (p1) saveMyEmail(email, currentPassword?); (p4) bootstrap setup_code
  lib/components/SettingsSheet.svelte MOD (p1) Steward email form with password
  routes/admin/people/[id]/+page.svelte MOD (p1) Steward's email read-only
  routes/setup/+page.svelte      MOD (p4) setup-code field
  lib/strings.ts                 MOD (p1, p4)
frontend/e2e/instances.ts, global-setup.ts, onboarding-drill.spec.ts MOD (p3, p4)
.env.example                     MOD (p3, p4, p5)
docker-compose.prod.yml, docker-compose.override.yml MOD (p5)
.gitignore, backend/cookies.txt  MOD / DEL (p5)
docs/ops/BACKUPS.md              MOD (p5)
.github/dependabot.yml, workflows/ci.yml, workflows/e2e.yml MOD (p5); workflows/audit.yml NEW (p5)
Dockerfile, ops/Dockerfile.backup MOD (p5 digests; p6 non-root)
scripts/entrypoint.sh, scripts/restore-drill.sh, scripts/nas-checkpoint.ps1, docs/ops/CHECKPOINTS.md MOD (p6)
docs/BACKLOG.md, docs/ops/SECURITY.md MOD (every phase closes its items)
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/auth/links.py::_invalidate_unused` | Becomes the body of the public `invalidate_unused_links` |
| `backend/src/evertold/auth/passwords.py::verify_password` | Re-auth check on `PATCH /me` (dummy-hash timing already handled) |
| `backend/src/evertold/api/auth.py::_enforce_rate_limit` | Shape for the `reauth` bucket |
| `backend/src/evertold/datadir_file.py::DataDirFile` | Setup-code file (p4), same as `mail/secret.py` / `auth/link_secret.py` |
| `backend/src/evertold/sync/service.py::_reachable_journal_ids` | Shape for `journals_written_by` |
| `backend/alembic/versions/f3a9c1d84b27_add_prompt_fanout_provenance.py` | Analogue for adding an FK column to `prompt` |
| `backend/tests/factories.py::steward_client`, `login_as` | Test sign-in |
| `backend/tests/test_ops_compose.py::_run_compose`, `empty_env_file`, `token_env_file` | Compose config assertions (p5) |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `security-review-low-fixes-phase-01.md` | Links & Steward identity | #33, #34 closed | — |
| 2 | `security-review-low-fixes-phase-02.md` | Prompt privacy | #35, #36 closed (one migration) | — |
| 3 | `security-review-low-fixes-phase-03.md` | Sync tombstones & login throttling | #37, #39 closed | — |
| 4 | `security-review-low-fixes-phase-04.md` | First-run setup code | #38 closed | 3 (both edit `.env.example`, `instances.ts`) |
| 5 | `security-review-low-fixes-phase-05.md` | Deploy config, backups, dependency automation | #40, #41, #42 closed; #43 narrowed to the non-root half | 4 |
| 6 | `security-review-low-fixes-phase-06.md` | Non-root app container | #43 closed | 5 (same `Dockerfile`) |

## Deferred / Out of Scope for v1

- Rewriting git history to purge `backend/cookies.txt` / `jar`: only if the repo is ever made public (#41's own condition).
- TLS for rest-server on the LAN (#42): plain-HTTP basic-auth credentials can be sniffed on the home LAN. Documented, not fixed.
- Removing `uv` from the runtime image (#43): the venv's interpreter symlinks tie the runtime to the uv base image; `uv` stays installed but is no longer invoked.
- A global (all-accounts) login failure counter (#39): only one password-bearing role exists, so the per-account counter covers it.
- Tombstone suppression for published-but-always-private entries (#37): needs per-entry "ever shared" history.
- `deleted_by_person_id` in the export archive (#36).

## End-to-End Verification

After all six phases: `just check-fast`, `just test-api-ops`, and
`just check-e2e-smoke e2e/auth.spec.ts e2e/onboarding-drill.spec.ts e2e/public-private-questions.spec.ts e2e/journaler-prompts.spec.ts`.
Then the human's `just check-full`. Then `just smoke` (local compose: the app comes up healthy as
uid 10001 and `/setup` asks for the code from `docker compose logs app`). Last, a NAS deploy
via `just nas-deploy`, checking `docker compose exec app id -u` → `10001`, that a write works
(publish one entry), and that the Litestream and restic status on the Steward's backup screen
stays green.
