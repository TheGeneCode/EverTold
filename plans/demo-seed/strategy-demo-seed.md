# Strategy: Demo / Test Environment Seeder

## Overview

A one-command local test environment: `just demo` wipes the local SQLite database, migrates it
fresh, seeds a deterministic cast (Steward, two Journalers, four Viewers, three audiences, a
full matrix of entries and prompts), starts the API and the Vite dev server, waits for both to
answer, and opens the browser already signed in as a chosen persona. Today the only fixture is
`backend/src/evertold/dev_seed.py` — a boot hook gated on `EVERTOLD_DEV_SEED` that creates one
Steward who doubles as their own Journaler, one journal, and five life facts. That is enough to
exercise personalization but cannot express *sharing*: no second person, no audiences, no
private/custom/trashed entries, no viewer-authored questions. This strategy adds a separate,
explicitly-invoked seeder alongside it and leaves the boot hook untouched.

Three phases: the cast and the reset machinery, then the content matrix, then the launcher.
Each is sized for one `/implement-plan` session so a token/time-limit kill loses at most one
phase.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Seeder runs in-process, not over HTTP | `python -m evertold.demo_seed` against `db.session_scope()` | The service layer (`journals/service.py`, `prompts/service.py`, `facts/service.py`, `people/service.py`) already enforces every invariant the API enforces, and the flush listener + FTS triggers fire the same way. No server needs to be running to seed, which is what lets the launcher seed *before* it boots anything. Precedent: `python -m evertold.search.maintenance`. |
| Writes go through the service layer, never raw ORM inserts | `create_journaler`, `create_viewer`, `create_entry`, `publish_entry`, `set_visibility`, `trash_entry`, `compose_custom`, `upsert_fact` … | Hand-built rows drift from the invariants (default audience never set, `rev` never stamped, `entry_fts` never populated, prompt/entry answer link half-applied). Direct ORM construction is used **only** for states the service layer deliberately has no door for: a pre-expired `LinkToken`, an already-used `LinkToken`, and a second live `DeviceSession`. |
| Auto-login = open a real claim link | `auth.links.issue_link(...)` → `/join#<raw-token>` | The session cookie is set server-side by `POST /api/claim`; nothing outside the browser can install it. Issuing a real single-use claim link and opening `/join#token` uses the product's own front door, so the flow under test is the flow that ships. The Steward is the exception — they hold a password, so the launcher opens `/login` and prints `"Demo Steward"` / `demo-password`. |
| Reset backs up rather than deletes | rename to `evertold.db.pre-demo-reset.bak` + a `.demo-seed` marker file | CLAUDE.md: *memories are sacred, no hard deletes*. The marker records "this database was created by the seeder", and `--reset` refuses to touch a database without it unless `--force` is passed — so pointing the script at a real family database fails loudly instead of destroying it. |
| Deterministic data, seeded RNG for bulk | fixed constants + `random.Random(1979)` in `bulk.py` | Tests assert on named entries; re-running the seeder twice must produce the same fixture so a bug is reproducible. |
| Launcher is PowerShell, invoked from `just` | `scripts/demo.ps1` | The justfile runs under `sh -c` (`set windows-shell`), which cannot manage detached Windows processes or poll a health endpoint cleanly. `scripts/` already holds `.sh` helpers for Linux/NAS paths; this is the Windows-dev-box counterpart. |

## Architecture Overview

```
backend/src/evertold/
  migrations.py              NEW  upgrade_to_head() — the one alembic entry point
  dev_seed.py                     unchanged (boot hook, EVERTOLD_DEV_SEED)
  demo_seed/                 NEW
    __init__.py                   public surface: seed_all(), DemoWorld
    __main__.py                   argparse CLI: --reset/--no-reset --force --bulk N
                                  --json PATH --base-url URL
    personas.py                   frozen dataclasses + the cast constants
    reset.py                      guard, backup, migrate, load_reservoir, marker file
    people.py                     Steward, Journalers, journals, audiences, Viewers,
                                  grants, device sessions, claim links
    facts.py                      life facts incl. one suggested + one trashed
    entries.py             P2     the entry matrix (status × visibility × trash × dates)
    prompts.py             P2     the prompt matrix (every PromptState + fan-out)
    bulk.py                P2     --bulk N filler entries for paging/search
    report.py                     console table + JSON manifest the launcher reads
backend/tests/
  test_demo_seed.py          NEW  cast, reset guard, link/session states
  test_demo_seed_content.py  P2   per-persona visibility assertions
  test_demo_seed_prompts.py  P2   prompt states + fan-out
  conftest.py                     run_migrations() delegates to evertold.migrations
scripts/
  demo.ps1                   P3   seed → launch API + Vite → wait → open browser
justfile                     P3   demo / demo-seed / demo-stop recipes
README.md                    P3   "Demo environment" section
.gitignore                   P3   /.demo/
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/people/service.py` | `create_journaler(session, *, display_name, email=None, journal_title=None) -> tuple[Person, Journal]` (creates journal + starter audience + sets it default), `create_viewer(session, *, display_name, journal_id, audience_ids, email=None) -> Person`, `grant_viewer(...)`, `create_audience(session, *, journal_id, name) -> Audience`, `set_audience_members(session, *, audience_id, person_ids)`, `set_default_audience(session, *, journal_id, audience_id)` |
| `backend/src/evertold/journals/service.py` | `create_entry(session, person_id, journal_id, *, entry_id=None, title=None, body="", visibility=Visibility.standing, occurred_precision=OccurredPrecision.unknown, occurred_start=None, occurred_end=None, era_label=None, answered_prompt_id=None) -> Entry`, `publish_entry`, `set_visibility(..., *, visibility, audience_ids=None, person_ids=None)`, `trash_entry`, `create_conflict_copy(session, entry, *, fields)`, `set_cadence(session, *, journal_id, cadence, cadence_n=None, timezone="UTC")` |
| `backend/src/evertold/prompts/service.py` | `draw_reservoir`, `offer_next(session, journal_id, *, exclude_ids=(), exclude_reservoir_ids=())`, `compose_custom(session, person_id, journal_id, *, text, author_person_id, prompt_id=None)`, `compose_viewer_prompt(session, person_id, journal_id, *, text, about_entry_id=None, prompt_id=None)`, `compose_fanout(session, person_id, journal_id, *, template_text, author_person_id) -> list[Prompt]`, `snooze_prompt(..., *, until)`, `skip_prompt`, `retire_prompt` |
| `backend/src/evertold/facts/service.py` | `upsert_fact(session, person_id, journal_id, *, kind, name, role=None, relation=None, birth_year=None, …, status=LifeFactStatus.confirmed)`, `suggest_fact(session, person_id, journal_id, *, kind, name, relation=None, …)`, `trash_fact(session, person_id, journal_id, fact_id)` |
| `backend/src/evertold/auth/links.py` | `issue_link(session, *, person, purpose, created_by, grant_payload=None) -> IssuedLink` (`.raw_token`, `.url`), `claim_url(raw_token)` |
| `backend/src/evertold/auth/sessions.py` | `create_device_session(session, person, *, label) -> tuple[DeviceSession, str]` |
| `backend/src/evertold/auth/passwords.py` | `hash_password(raw) -> str` |
| `backend/src/evertold/prompts/reservoir.py` | `load_reservoir(session) -> int` — must run after migrate, or no prompt can be drawn |
| `backend/src/evertold/db.py` | `session_scope()`, `reset_engine()` |
| `backend/src/evertold/config.py` | `get_settings()` / `get_settings.cache_clear()`, `settings.data_dir`, `settings.public_base_url` |
| `backend/tests/conftest.py` | `run_migrations()` — the alembic-from-Python pattern the new `evertold/migrations.py` generalises |
| `backend/src/evertold/models/` | `Person`, `Journal`, `Audience`, `AudienceMember`, `Grant`, `GrantRole`, `Entry`, `EntryStatus`, `Visibility`, `OccurredPrecision`, `EntryShare`, `Prompt`, `PromptState`, `PromptSource`, `LifeFact`, `LifeFactKind`, `LifeFactStatus`, `Relation`, `LinkToken`, `LinkPurpose`, `DeviceSession`, `Cadence` |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | demo-seed-phase-01.md | Reset + cast | `uv run python -m evertold.demo_seed` wipes and rebuilds the DB, seeds Steward + 2 Journalers + 4 Viewers + audiences + life facts, prints a persona table with claim URLs, writes a JSON manifest | — |
| 2 | demo-seed-phase-02.md | Content matrix | Entries covering every status × visibility × trash × date-precision combination, a conflict-copy pair, prompts in every `PromptState` incl. a fan-out, and `--bulk N` filler | Phase 1 |
| 3 | demo-seed-phase-03.md | One-command launcher | `just demo` seeds, starts API + Vite, waits for health, opens the browser signed in; `just demo-stop` tears down; README documents it | Phase 2 |

Each phase is sized to finish in one `/implement-plan` session (≤8 steps, ≤400 new lines).

## Deferred / Out of Scope for v1

- **Retiring `dev_seed.py`.** It is a boot hook with ten tests and two documented env vars; it
  serves a different job (fixture-at-startup vs. explicit local reset). Leaving it alone keeps
  this work additive.
- **Seeding sync/outbox state.** Offline conflict *results* are seeded (a conflict copy exists),
  but no IndexedDB mirror is pre-populated — that is a browser-side concern the Playwright
  offline specs already cover.
- **Email jobs and delivered notifications.** `record_answer` fires naturally on publish, so
  Viewers get real bells; no `EmailJob` rows are fabricated.
- **Attachments/photos.** Not in the v1 data model.
- **Reusing the seeder from Playwright e2e.** Attractive, but the e2e suite builds its own state
  per spec today; wiring it in is a separate change.
- **A Linux/macOS launcher.** `scripts/demo.ps1` targets the Windows dev box. The Python seeder
  itself is cross-platform, so `just demo-seed` works anywhere.

## End-to-End Verification

After all three phases:

```powershell
just demo
```

Expected, in order:

1. The console prints the backup path (`backend/data/evertold.db.pre-demo-reset.bak`) if a
   previous demo database existed, then `Migrated to head`, then `Reservoir loaded (N prompts)`.
2. A persona table prints: every person, their role, their journal(s), and a `/join#…` URL —
   plus `Steward login: "Demo Steward" / demo-password`.
3. Two new terminal windows appear (uvicorn on :8000, Vite on :5173) and the script reports both
   healthy.
4. The default browser opens at `http://localhost:5173/join#<marjorie-token>` and lands on the
   Journaler home already signed in as Marjorie Hale.

Then confirm the data by hand:

| Check | Where | Expect |
|---|---|---|
| Journaler sees everything | Marjorie → Journal | Drafts, private, published, and trashed entries all present; trash view non-empty |
| Standing sharing works | open Ruth's claim URL in a private window → Feed | Marjorie's published/standing entries; **no** drafts, **no** private, **no** trashed |
| Custom-audience sharing | same window | The "Grandchildren"-only entry is absent for Ruth, present for Alan |
| Grant without default-audience membership | open Dana's claim URL | Grant exists, feed shows only the entries explicitly shared with the Grandchildren audience — no standing entries |
| Cross-journal viewer | open Alan's claim URL | Both Marjorie's and Harold's journals listed |
| Prompt states | Marjorie → Questions | One offered "today's question", a pile with custom + viewer-authored questions, a snoozed one absent from the pile, fan-out children present |
| Suggested fact review | Steward → admin → Marjorie's facts | One `suggested` fact from Ruth awaiting confirmation, one fact in the trash |
| Link states | Steward → admin → people | Live, used, and expired claim links all render distinctly; Marjorie and Ruth each show a device to revoke |
| Search has volume | `just demo-seed -- --bulk 200`, then Find | Paging and FTS behave with hundreds of entries |

Finally:

```powershell
just demo-stop     # both server windows close
cd backend; uv run pytest -x -q
cd backend; uv run ruff check src tests; uv run ruff format --check src tests
```
