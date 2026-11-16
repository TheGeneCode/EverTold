## Phase Context
Phase 5 of 5. Independent of phases 1-4 (export only). This phase closes BACKLOG #32: a
Viewer's export contains what no other Viewer read path gives them.
Strategy index: `plans/security-review-medium-fixes/strategy-security-review-medium-fixes.md`.
Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` —
it resumes from its checkpoint.

# Plan: Viewer export scope

## Context
`export/scope.py::resolve` correctly limits a Viewer's *entries* to `visible_entry_filter`, but
then selects every attachment and reaction on those entries with no `deleted_at` filter, every
audience / membership / grant on the journal, and every referenced `Person`, whose `email` and
`phone` `export/canonical.py::person_record` emits. So `GET /api/journals/{id}/export` hands any
Viewer removed photos, the family's contact details and the full sharing graph. After this
phase a non-owner archive contains only what that Viewer can already read; owners (Journaler,
Steward) are unchanged — their archive is the family's walk-away copy.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Scope resolution | `backend/src/evertold/export/scope.py::resolve` (`is_owner`, attachments ~139-150, reactions ~163-170, audiences/members/grants ~218-245, people ~247-265) |
| Serializers | `backend/src/evertold/export/canonical.py::person_record` (74-84) |
| Writer | `backend/src/evertold/export/service.py::_write_scoped_archive` (`data/people.json` at ~99; media from `rows.attachments` ~117-127) |
| The read rule being mirrored | `backend/src/evertold/attachments/service.py::readable_attachment` (tombstoned attachment = Journaler only) |
| Importer ignores contact fields | `backend/src/evertold/importer/apply.py::_apply_people` (email/phone/steward forced off) |
| Tests | `backend/tests/test_export_scope.py` (`_journal_scope`, `two_prompt_world`), `test_export_service.py`, `test_export_api.py`, `test_export_visibility.py` |

## Approach
All filtering stays in `resolve()` — the module docstring already makes it the one place scope
is decided. For `not is_owner`: attachments and reactions keep only live rows
(`deleted_at IS NULL`); audiences are only those the caller is a member of; audience members
and grants only rows whose `person_id` is the caller; entry shares only those naming the caller
directly or one of the caller's audiences. People stay the union of what is still referenced
(journaler, caller, reactors on live reactions, authors of included prompts), and the writer
serialises them through a new `person_public_record` that keeps the key set but nulls
`email`, `email_verified_at` and `phone`, so any importer keeps reading the file. Rejected:
dropping keys (changes the archive format per caller) and dropping reactor names (Viewers
already see who reacted in the app).

## Implementation Steps
**Model profile:** 0 opus · 3 sonnet · 0 haiku

### Step 1 — Non-owner filters in `resolve()`
**Model:** sonnet — query predicates on an existing function, test-backed
`c:\Users\localuser\dev\evertold\backend\src\evertold\export\scope.py`, all inside `resolve`, each
guarded by `if not is_owner` (owners unchanged):
- attachments query: add `.where(Attachment.deleted_at.is_(None))`. Rewrite the comment above
  it: tombstoned rows are owner-only, mirroring `attachments/service.py::readable_attachment`.
- reactions query: add `.where(Reaction.deleted_at.is_(None))`; adjust the "Live and
  tombstoned" comment to say so for owners only.
- After the audiences query: for non-owners,
  `my_audience_ids = select(AudienceMember.audience_id).where(AudienceMember.person_id == person_id)`;
  audiences filtered to `Audience.id.in_(my_audience_ids)`; audience_members filtered to
  `AudienceMember.person_id == person_id`; grants filtered to `Grant.person_id == person_id`.
- entry_shares for non-owners: `.where(sa.or_(EntryShare.person_id == person_id,
  EntryShare.audience_id.in_(my_audience_ids)))`. Because shares are computed before audiences
  today, compute `my_audience_ids` (a scalar subquery / list) near the top of the function,
  once, and reuse it in both places.
- The `referenced_person_ids` union needs no change — it is built from the already-filtered
  collections.
- Module docstring: add a paragraph — a non-owner archive is exactly what that Viewer can read
  (live attachments/reactions, their own grant/memberships/shares, people as names only), and
  why (BACKLOG #32).
Keep `resolve` readable: if it grows past ~230 lines, extract the non-owner predicates into a
private `_viewer_filters(person_id)` helper returning the subquery.

### Step 2 — Names-only people for non-owner archives
**Model:** sonnet — one serializer + one call site
`c:\Users\localuser\dev\evertold\backend\src\evertold\export\canonical.py`: add
```python
def person_public_record(person: Person) -> Record:
    """`person_record` as a non-owner archive carries it: same keys, contact details withheld
    (null). A Viewer's export must not hand them the family's emails and phone numbers
    (BACKLOG #32); importers already ignore these fields (`importer/apply.py::_apply_people`)."""
    return {**person_record(person), "email": None, "email_verified_at": None, "phone": None}
```
`c:\Users\localuser\dev\evertold\backend\src\evertold\export\service.py` (~line 99):
`serialize = person_record if rows.is_owner else person_public_record` and use it for
`data/people.json`. Leave `generated_by=person_record(actor)` — that is the caller's own record.
Export it in `export/__init__.py` only if `person_record` is exported there.

### Step 3 — Docs and backlog
**Model:** sonnet — prose
- `c:\Users\localuser\dev\evertold\docs\ARCHITECTURE.md` § "Export / import": state what a
  Viewer's archive contains vs an owner's.
- `c:\Users\localuser\dev\evertold\docs\BACKLOG.md`: move #32 to Closed with mechanism and files.

## Tests
Fixtures: `db_session`, `client`, factories (`make_person`, `make_journal`, `make_entry`),
`add_attachment` + `trash_attachment` from `evertold.attachments.service`, `_journal_scope`
from `test_export_scope.py`. Scope cells go on `resolve` (no `client`); one endpoint test for
wiring.

| Test name (file) | Setup | Expected |
|---|---|---|
| `test_scope_viewer_excludes_trashed_attachment` (test_export_scope.py) | shared entry with 2 photos, one trashed | viewer rows: 1 attachment; journaler rows: 2 |
| `test_scope_viewer_excludes_withdrawn_reaction` (test_export_scope.py) | live + withdrawn reaction | viewer 1, journaler 2 |
| `test_scope_viewer_sees_only_own_grant_and_memberships` (test_export_scope.py) | viewer V and W both granted; audiences "Close" (V) and "Everyone" (V, W) | viewer `grants` == [V's]; `audience_members` all `person_id == V`; audiences == both V's |
| `test_scope_viewer_hides_audience_not_joined` (test_export_scope.py) | audience "Kids" without V | not in V's `audiences` |
| `test_scope_viewer_shares_only_naming_them` (test_export_scope.py) | entry shared to V directly, to W directly, and to "Everyone" | V's shares: the V row and the "Everyone" row, not W's |
| `test_scope_owner_unchanged` (test_export_scope.py) | same world | journaler/steward rows include every grant, member, share, trashed attachment |
| `test_person_public_record_nulls_contact` (test_export_canonical.py) | person with email/phone | keys equal `person_record`'s; email/email_verified_at/phone None; display_name kept |
| `test_viewer_export_people_have_no_contact_details` (test_export_api.py) | viewer GETs `/api/journals/{id}/export`, unzip `data/people.json` | every record's `email`/`phone` null; no `media/` member for the trashed photo's sha (unless shared by a live row) |
| `test_viewer_export_round_trips_through_import` (test_import_roundtrip.py) | viewer export, import into fresh instance as Steward | preview builds without error |

## Verification
- `just check-fast` (lint + unit tests, both stacks) — once, after the QA handoff.
- Smoke (intent): sign in as a dev Viewer, download `/api/journals/<id>/export`, open
  `data/people.json` → no emails or phones; `data/grants.json` → one row, the Viewer's own;
  `media/` lacks any photo the Journaler removed from a still-visible entry.
