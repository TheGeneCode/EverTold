# Plan: Data model & API core — Phase 6: Hardening, property leak test, purge stub, docs

## Phase Context

Phase 6 of 6 — the closeout. Phases 1–5 delivered schema, conventions, auth, predicate,
and the CRUD API with happy-path tests. This phase adds the exhaustive error matrix
(403/404/409), the property-style "random graphs never leak" test, the disabled-by-default
purge stub, and the docs/env bookkeeping that ends the MVP-phase-2 feature.
Run after `data-model-api-core-phase-05.md` is green.
Sized for one `/implement-plan` session; re-run `/implement-plan` to resume if interrupted.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Predicate + oracle target | `backend/src/evertold/journals/visibility.py` |
| Factories | `backend/tests/factories.py` |
| Settings pattern | `backend/src/evertold/config.py` |
| Purge invariant source | `CLAUDE.md` §Safety invariants (soft-delete + 30-day trash) |
| Next-phase orientation file | `docs/plan-notes.md`, `plans/mvp/phase-03-accounts-claim-links.md` |

## Approach

The property test is the crown: a seeded random generator builds arbitrary
grant/audience/share graphs, a pure-Python oracle recomputes expected visibility
from first principles (a second, independent implementation of ARCHITECTURE §Visibility
resolution), and the test asserts the SQL predicate returns exactly the oracle's set —
both directions, so it catches leaks *and* over-hiding. Deterministic seeds keep failures
reproducible without a Hypothesis dependency (strategy §Stack decisions).

## Implementation Steps

### Step 1 — `tests/test_entries_api_errors.py` — the 403/404/409 matrix
**Model:** sonnet — enumerated below; each row is one request + one status assert.

Fixture: journaler J with entry E (published, standing, default audience {member M});
viewer M (grant + default audience); steward S (is_steward + grant role steward, **not**
in default audience); stranger X (no grant). Private entry P and trashed entry T (both
J's).

| Test | Actor → action | Expected |
|---|---|---|
| `test_unauth_all_endpoints_401` | no cookie → each of the 8 entry/journal routes | 401 every route (parametrize) |
| `test_create_in_others_journal_403` | M POSTs entry to J's journal | 403 |
| `test_create_in_unknown_journal_404` | J POSTs to random uuid journal | 404 |
| `test_edit_as_viewer_403` | M PATCHes E (visible to M) | 403 |
| `test_edit_invisible_entry_404` | X PATCHes E; M PATCHes P | 404 both (no oracle) |
| `test_publish_as_viewer_403` | M publishes E | 403 |
| `test_visibility_as_viewer_403` | M PUTs visibility on E | 403 |
| `test_trash_restore_as_viewer_403` | M trashes / restores E | 403 both |
| `test_steward_cannot_read_private_404` | S GETs P | 404 |
| `test_steward_cannot_write_403_or_404` | S PATCHes E (visible: 403); S PATCHes P (invisible: 404) | as stated |
| `test_edit_trashed_409` | J PATCHes T | 409 |
| `test_publish_trashed_409` | J publishes T | 409 |
| `test_set_visibility_trashed_409` | J PUTs visibility on T | 409 |
| `test_share_target_wrong_journal_400` | J sets custom with an audience from another journal | 400 |
| `test_share_target_person_without_grant_400` | J sets custom with person_id lacking a grant | 400 |
| `test_non_custom_with_share_ids_422` | J PUTs standing + audience_ids | 422 (schema validator) |
| `test_get_trashed_entry_visible_to_journaler_only` | J GETs T (200); M GETs T (404) | as stated |

### Step 2 — `tests/test_visibility_property.py` — random graphs never leak
**Model:** opus — the oracle must be independently correct; subtle to get right.

Structure (all in one file):

- `def build_random_world(session, rng: random.Random) -> World` — dataclass `World`
  holding persons, journals, entries, and raw relation dicts. Generation, per world:
  4–8 persons (some `is_steward`); 1–3 journals with random journalers;
  0–3 audiences per journal with random member subsets (members drawn from **all**
  persons — including some without grants, deliberately); each journal randomly gets a
  default audience or None; random grants (each person 0–60% chance per journal, random
  role); 3–8 entries per journal with random status/visibility; for custom entries 0–3
  share rows targeting random audiences **of any journal** only when valid per service —
  no: build shares directly via factories, restricted to same-journal audiences and any
  person (bypassing service validation is fine — the predicate must be safe even against
  weird data), plus occasional direct person shares.
- `def oracle_visible(world, person, entry) -> bool` — pure-Python transcription of
  ARCHITECTURE §Visibility resolution, computed from `World`'s dicts (not from SQL):
  journaler → True; else needs grant AND published AND (standing → membership of the
  journal's default audience; custom → person in any shared audience or shared directly;
  private → False).
- `@pytest.mark.parametrize("seed", range(25))` `test_predicate_matches_oracle(seed, db_session)`:
  build world with `random.Random(seed)`; for every person: run ONE query
  `select(Entry.id).where(visible_entry_filter(person.id))`, compare
  `set(result)` == `{e.id for e in world.entries if oracle_visible(...)}`. Assert equality
  (not ⊆): leaks AND over-hiding both fail. On mismatch, emit the seed and the differing
  entry ids in the assert message.
- One directed regression: `test_membership_without_grant_never_leaks` — person in the
  default audience and in a shared audience but with no grant sees nothing (this is the
  classic bug the random test is hunting; pin it explicitly too).

25 seeds × ~6 persons ≈ 150 full-set comparisons — fast on SQLite in-file.

### Step 3 — `jobs/purge.py` stub
**Model:** sonnet — small, fully specified, invariant-quoting.

`backend/src/evertold/config.py`: add `purge_enabled: bool = False` and
`purge_retention_days: int = 30`.

Create `backend/src/evertold/jobs/__init__.py` (empty) and
`backend/src/evertold/jobs/purge.py`:

```python
def purge_expired_trash(session: Session, *, now: datetime | None = None) -> int:
    """Hard-delete entries trashed more than the retention window ago.

    v1 SAFETY INVARIANT: memories are sacred — this is the ONLY hard-delete path
    for entries, it is disabled by default (EVERTOLD_PURGE_ENABLED), and nothing
    schedules it in v1. Returns the number of entries purged.
    """
```

Behavior: `if not get_settings().purge_enabled: return 0` (guard lives inside so a future
scheduler can call it unconditionally). Compute cutoff `(now or utcnow()) - timedelta(days=get_settings().purge_retention_days)`;
select entries with `deleted_at < cutoff`; for each: delete its `EntryShare` rows, delete
the entry; commit; log count at warning level. No scheduler wiring anywhere.

`.env.example` (comment above key, never inline):

```
# Hard-delete entries 30+ days after trashing. OFF in v1 — soft delete only.
EVERTOLD_PURGE_ENABLED=0
```

### Step 4 — `tests/test_purge.py`
**Model:** sonnet.

| Test | Setup | Expected |
|---|---|---|
| `test_purge_disabled_by_default_deletes_nothing` | entry trashed 40 days ago (backdate `deleted_at`) | returns 0; entry still in db |
| `test_purge_enabled_deletes_only_expired_trash` | enable flag (monkeypatch env + cache_clear); entries: trashed 40d ago, trashed 5d ago, published live | returns 1; only the 40-day entry (and its shares) gone; FTS index row gone too (the delete trigger — assert MATCH count 0) |
| `test_purge_boundary_exact_30_days` | trashed exactly retention_days ago minus/plus 1 min | 29d23h59m kept; 30d0h1m purged (pin the strict `<` comparison) |

### Step 5 — Docs & closeout
**Model:** haiku — mechanical doc edits, content dictated here.

1. `docs/plan-notes.md`: extend the `## From data-model-api-core` section (started in
   plan phase 4) with: writes go through `journals/service.py` (sync push must reuse it,
   never the routers); error mapping (404 invisible / 403 unwritable / 409 trashed / 400
   bad share target); `purge_expired_trash` is the only hard-delete path and is off;
   `rev_counter` is seeded by the migration — a db without the row fails loudly by design;
   test fixtures run real migrations (`run_migrations` in conftest).
2. Prepend a `## Notes for future plans` block to
   `plans/mvp/phase-03-accounts-claim-links.md` (per `plans/mvp/README.md` convention):
   auth core lives in `evertold/auth/` (`hash_token`, `get_current_person`,
   `CurrentPersonDep`); dev seed exists behind `EVERTOLD_DEV_SEED` and MVP phase 3
   replaces it with real session creation (keep the fixture for tests); `login_as` factory
   is the test entry point for sessions; audiences/grants already have models + factories.
3. `README.md`: add a short "API (v1 core)" section listing the routes (one line each) and
   the two new env flags; point at `docs/ARCHITECTURE.md` for the model.
4. Check `GLOSSARY.md` — if terms like Grant, Audience, standing/custom visibility, trash,
   rev already exist, leave untouched; add only genuinely missing entries.

### Step 6 — Full-feature verification pass
**Model:** opus — judgment on failures, closes the whole strategy.

Run the strategy's end-to-end verification: `just check` (both stacks, 0 warnings);
migration downgrade/upgrade round-trip on a scratch data dir; dev-seed manual smoke
(`EVERTOLD_DEV_SEED=1 just dev-api`, cookie `evertold_session=dev-steward-token`,
`GET /api/health` → schema_revision, `GET /api/journals` → 200 `[]`). Then hand off to the
qa-boundary-tester agent per the project workflow (this phase closes the feature — the
agent reviews the whole diff since phase 1, adds missing edge tests, and re-runs the
suite/linters before commit).

## Tests

Steps 1, 2, 4 tables: ~21 new tests + 26 property runs. Entire suite green, 0 warnings.

## Verification

```powershell
just check                                        # lint + test, both stacks
cd backend; uv run pytest -q -n auto              # only if the suite has grown slow; else plain -q
cd backend; uv run ruff check src tests; uv run ruff format --check src tests
```

Manual smoke sequence (dev server, dev cookie): POST entry → PATCH body → POST publish →
PUT visibility custom → GET as journaler (200) → trash → restore. Each response carries an
increasing `rev`.
