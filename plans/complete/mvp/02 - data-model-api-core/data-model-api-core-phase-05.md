# Plan: Data model & API core — Phase 5: Entry service + REST API

## Phase Context

Phase 5 of 6. Phases 1–4 delivered migrated tables, sync stamping, auth, and the
visibility predicate. This phase adds the write/read service layer (shared later by the
MVP phase-5 sync push path) and the journals/entries REST endpoints with happy-path tests;
the exhaustive error-matrix and leak tests land in phase 6.
Run after `data-model-api-core-phase-04.md` is green.
Sized for one `/implement-plan` session; re-run `/implement-plan` to resume if interrupted.

## Context

All writes must flow through one service so the sync push path reuses identical rules
(soft-delete only, conflict copies later, rev stamping via the session listener). Routers
stay thin: parse/validate → service → serialize.

## Critical Reference Files / Infrastructure to Reuse

| Capability | File or import path |
|---|---|
| Visibility predicate | `from evertold.journals.visibility import visible_entry_filter` |
| Soft delete/restore | `from evertold.sync.revision import restore, soft_delete` |
| Auth dependency | `from evertold.auth.deps import CurrentPersonDep` |
| Router registration pattern | `backend/src/evertold/api/__init__.py` (health router precedent) |
| Factories + login | `backend/tests/factories.py` (`login_as` et al.) |

## Approach

Service functions raise a small domain exception set (`NotFoundError`, `ForbiddenError`,
`ConflictStateError`) that a FastAPI exception-handler trio maps to 404/403/409 — keeps
HTTP out of the service so the sync path can reuse it. Access policy (strategy §Stack
decisions): entries the caller cannot *see* → 404 everywhere (no existence oracle);
entries they can see but cannot *write* (any non-journaler) → 403. v1 entry writes are
journaler-only — Steward administers people/links (MVP phase 3), not entry content.

## Implementation Steps

### Step 1 — `journals/service.py`
**Model:** opus — authorization-bearing write logic; the reuse surface for sync.

Create `backend/src/evertold/journals/service.py`. Exceptions at top:
`class NotFoundError(Exception)`, `class ForbiddenError(Exception)`,
`class ConflictStateError(Exception)` (message = kind, plain text).

Internal guards:
- `_get_visible_entry(session, person_id, entry_id) -> Entry` — `select(Entry)` where id
  matches AND `visible_entry_filter(person_id)`; miss → `NotFoundError`. (Trashed entries
  remain fetchable by their journaler; the predicate covers who.)
- `_require_journaler(session, person_id, entry_or_journal) -> Journal` — load journal,
  `ForbiddenError` unless `journal.journaler_person_id == person_id`. For journal ids that
  don't exist → `NotFoundError`.

Public API (all take `session: Session, person_id: str` first):
- `list_journals(session, person_id) -> list[Journal]` — journals where
  `journaler_person_id == person_id` OR a `Grant` row exists for person; ordered by `created_at`.
- `create_entry(session, person_id, journal_id, *, title, body, visibility, occurred_precision, occurred_start, occurred_end, era_label) -> Entry` —
  journaler-only; creates a `draft`; `visibility` defaults standing. Commit; return.
- `get_entry(...) -> Entry` — `_get_visible_entry`.
- `update_entry(session, person_id, entry_id, *, fields: dict) -> Entry` — visible →
  journaler-only → `ConflictStateError` if `deleted_at` is set ("editing trash") →
  apply only provided fields (title, body, occurred_precision, occurred_start,
  occurred_end, era_label). Commit.
- `publish_entry(...) -> Entry` — journaler-only; trashed → `ConflictStateError`;
  already published → return unchanged (idempotent, no rev burn — rely on the
  `is_modified` guard); else `status = published`. Commit.
- `set_visibility(session, person_id, entry_id, *, visibility, audience_ids, person_ids) -> Entry` —
  journaler-only; trashed → `ConflictStateError`. Validation: when
  `visibility != custom`, `audience_ids`/`person_ids` must be empty (`ValueError` → 422 via
  handler or plain 400; choose 422 by validating in the Pydantic schema instead — see Step 2,
  keep the service assert as a safety net). When `custom`: every audience must belong to
  `entry.journal_id`, every person must hold a `Grant` on it — violations raise
  `ForbiddenError`? No — they are bad requests, raise a dedicated
  `class InvalidShareTargetError(Exception)` mapped to 400. Replace-all semantics: hard-
  delete existing `EntryShare` rows for the entry (shares carry no rev — not a synced
  table), insert the new set, set `entry.visibility`. Empty custom share set is legal
  (journaler-only entry). Commit.
- `trash_entry(...) -> Entry` — journaler-only; already trashed → idempotent return;
  else `soft_delete(entry)`. Commit.
- `restore_entry(...) -> Entry` — journaler-only; not trashed → idempotent return; else
  `restore(entry)`. Commit.
- `list_entries(session, person_id, journal_id, *, status, visibility, occurred_from, occurred_to) -> list[Entry]` —
  journal must exist and person must be journaler **or** hold a grant (else `NotFoundError`
  — same no-oracle rule). Base query: `select(Entry)` where journal matches AND
  `visible_entry_filter(person_id)`. `status` filter: `None` → exclude trashed;
  `"draft"`/`"published"` → that status AND not trashed; `"trashed"` → `deleted_at.is_not(None)`
  (only the journaler can see those anyway via the predicate). `visibility` filter: exact
  match when given. Date filter: entries where `occurred_start` is not null and
  `occurred_start >= occurred_from` / `<= occurred_to` (each bound independent). Order:
  `occurred_start` desc nulls last, then `created_at` desc. Document the date-filter
  semantics in the docstring (filters on when the memory happened, not when typed).

### Step 2 — `api/schemas.py`
**Model:** sonnet — pure declarations mirroring the service.

Create `backend/src/evertold/api/schemas.py` (Pydantic v2):

- `EntryCreate`: `title: str | None = None`; `body: str = ""`;
  `visibility: Visibility = Visibility.standing`;
  `occurred_precision: OccurredPrecision = OccurredPrecision.unknown`;
  `occurred_start: date | None = None`; `occurred_end: date | None = None`;
  `era_label: str | None = None`.
- `EntryPatch`: all of title/body/occurred_precision/occurred_start/occurred_end/era_label
  optional; use a sentinel-free "only apply set fields" approach via
  `model_dump(exclude_unset=True)` in the router.
- `VisibilityUpdate`: `visibility: Visibility`; `audience_ids: list[str] = []`;
  `person_ids: list[str] = []`; `@model_validator` rejecting non-empty id lists when
  `visibility != custom` (422 with a clear message).
- `EntryOut` (`model_config = ConfigDict(from_attributes=True)`): id, journal_id, title,
  body, status, visibility, occurred_precision, occurred_start, occurred_end, era_label,
  answered_prompt_id, conflict_of_entry_id, created_at, updated_at, deleted_at, rev.
- `JournalOut` (from_attributes): id, journaler_person_id, title, default_audience_id,
  cadence, cadence_n, timezone, created_at.

### Step 3 — Routers + exception handlers
**Model:** sonnet — thin wiring over a fully specified service.

`backend/src/evertold/api/journals.py`: `router = APIRouter()`;
`GET /journals` → `list[JournalOut]` via `service.list_journals(db, current.person.id)`.

`backend/src/evertold/api/entries.py`:

| Route | Service call | Status |
|---|---|---|
| `POST /journals/{journal_id}/entries` (body: EntryCreate) | `create_entry` | 201 → EntryOut |
| `GET /journals/{journal_id}/entries` (query: `status`, `visibility`, `occurred_from`, `occurred_to` — typed `Literal["draft","published","trashed"] | None` etc.) | `list_entries` | 200 → list[EntryOut] |
| `GET /entries/{entry_id}` | `get_entry` | 200 |
| `PATCH /entries/{entry_id}` (EntryPatch) | `update_entry` | 200 |
| `POST /entries/{entry_id}/publish` | `publish_entry` | 200 |
| `PUT /entries/{entry_id}/visibility` (VisibilityUpdate) | `set_visibility` | 200 |
| `POST /entries/{entry_id}/trash` | `trash_entry` | 200 |
| `POST /entries/{entry_id}/restore` | `restore_entry` | 200 |

All routes depend on `CurrentPersonDep` + `Depends(get_session)`.

Exception handlers: in `backend/src/evertold/main.py` `create_app()`, register handlers
mapping `NotFoundError → 404`, `ForbiddenError → 403`, `ConflictStateError → 409`,
`InvalidShareTargetError → 400`, each as `JSONResponse({"detail": str(exc) or default})`.
Default details in kind plain language (project error-copy rule), e.g. 404 "We couldn't
find that entry.", 403 "Only the journal's writer can change entries.", 409 "This entry is
in the trash — restore it first."

Register both routers in `backend/src/evertold/api/__init__.py` after health.

### Step 4 — `tests/test_journals_api.py`
**Model:** sonnet.

| Test | Setup | Expected |
|---|---|---|
| `test_list_journals_requires_auth` | no cookie | 401 |
| `test_list_journals_mine_and_granted` | journaler owns J1; viewer has grant on J1; stranger has none | journaler → [J1]; viewer → [J1]; stranger → [] |
| `test_journal_out_shape` | any | JournalOut fields present, cadence serialized as string |

### Step 5 — `tests/test_entries_api.py` (happy paths + lifecycle)
**Model:** sonnet — matrix specified; failures verifier-caught.

Using `client` + `app_db` + factories (`login_as` for cookies):

| Test | Setup | Expected |
|---|---|---|
| `test_create_entry_draft` | journaler POSTs minimal body | 201; status draft; rev ≥ 1; visibility standing |
| `test_create_entry_full_fields` | all occurred fields + era | 201; round-tripped exactly |
| `test_edit_then_publish_flow` | create → PATCH body → publish | 200s; status published; rev strictly increased each step |
| `test_publish_is_idempotent` | publish twice | both 200; rev identical between the two publishes |
| `test_set_visibility_custom_with_audience_and_person` | audience of journal + granted person | 200; GET as those members sees entry; non-member 404 |
| `test_set_visibility_replaces_shares` | custom→share A; then custom→share B | member of A loses access (404), member of B gains |
| `test_visibility_back_to_standing_clears_shares` | custom then standing | entry_share rows for entry = 0 |
| `test_trash_restore_cycle` | publish → trash → restore | trash: deleted_at set, excluded from default list; restore: back in list, status still published |
| `test_trash_is_idempotent` | trash twice | 200 both; rev unchanged on second call |
| `test_list_filters_status` | one draft + one published + one trashed | default: draft+published; `?status=draft` → 1; `?status=trashed` → 1 (journaler) |
| `test_list_filters_visibility_and_date` | entries with varying visibility + occurred_start | filters compose; date bounds inclusive |
| `test_list_as_viewer_hides_drafts_and_private` | mixed entries; viewer in default audience | viewer sees only standing published |

## Tests

Steps 4–5 tables (15 API tests). Full earlier suite green. (403/404/409 exhaustives and
the property leak test are phase 6 — do not duplicate here.)

## Verification

```powershell
cd backend; uv run pytest -q          # all green, 0 warnings
cd backend; uv run ruff check src tests; uv run ruff format --check src tests
```

Manual smoke (with `EVERTOLD_DEV_SEED=1 just dev-api` + a journaler seeded via a quick
python shell or by extending dev_seed): create → publish → GET flow via curl with the dev
cookie.
