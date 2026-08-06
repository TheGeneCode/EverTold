# Strategy: Export & Import (MVP Phase 10)

## Overview

A family must be able to walk away with everything, and a wiped NAS must be able to become
the same instance again. Both are the same machinery: a deterministic zip that anyone can
open with a text editor, and an id-preserving importer that reports what it will do before
it does it. Export scopes are whole journal / a selection (dates, era, hand-picked entries) /
a single entry; the caller's content is always resolved through `visible_entry_filter`, so a
Viewer's archive is exactly what a Viewer can read, with no second permission rule to keep in
sync. Import is Steward-only, always dry-run-then-apply, and never overwrites a newer local
revision — it lays a conflict copy beside it exactly as the sync push path does.

This is phased across eight plans because it spans three layers and because two parts deserve
a session alone with the phase-2 permission-matrix oracle pointed at them: "an export must
never contain an entry the caller cannot read" (phase 4) and "a hostile zip must be rejected
with nothing written" (phase 5). Each phase is sized to finish in one `/implement-plan`
session, so a token or time limit costs at most one phase — the same shape as
`plans/complete/09 - search/`.

**No migration is added by this phase.** Export streams synchronously and import re-uploads
the archive for apply, so neither an `export_job` nor an `import_staging` table exists.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Export delivery | Synchronous `StreamingResponse` over a `NamedTemporaryFile` | At family scale a whole-journal archive is a few hundred KB of plain text and builds in milliseconds. A job table plus polling plus a retention sweep would be three new failure modes guarding against a problem this instance does not have. |
| Import staging | Stateless: the browser re-posts the same file for apply | Dry-run/apply parity becomes provable rather than asserted — both are the same parse of the same bytes. No staging row to expire, no orphaned uploads accumulating on the NAS. |
| Archive JSON layout | One file per **collection** (`data/entries.json` as a JSON array), not one file per record | Deterministic ordering is expressible once, `git diff` on an unpacked archive stays readable, and a family-scale journal is one small file rather than 400 tiny ones. Deviates from ARCHITECTURE.md's looser "one canonical JSON per entry" wording; ARCHITECTURE.md is updated in phase 3. |
| Canonical encoding | `json.dumps(..., sort_keys=True, ensure_ascii=False, indent=2)` + trailing newline, UTF-8 | Sorted keys and fixed indent make byte-identity a real property. `ensure_ascii=False` keeps a family's own accents and names legible in the file rather than as `é`. |
| Zip determinism | Every member written with `ZipInfo(date_time=(1980,1,1,0,0,0))`, `ZIP_DEFLATED`, fixed `external_attr`/`create_system`, fixed member order, no archive comment | `ZipFile.writestr(str, ...)` stamps the current clock into each local header, which alone would make two identical exports differ in bytes. |
| Import write path | SQLAlchemy **Core** `insert()`/`update()`, deliberately bypassing the `before_flush` rev stamper | A restore must *preserve* the rev sequence, not renumber it — otherwise every client's sync cursor is invalidated and a re-export cannot be byte-identical. Core statements never enter `session.new`/`session.dirty`, so `stamp_sync_columns` does not see them. The importer then raises `rev_counter` to the highest imported rev so future local writes cannot collide. SQL triggers **do** still fire, so `entry_fts` stays correct. |
| Conflict rule | `rev` when the archive's `instance_id` matches this instance, `updated_at` otherwise | A `rev` is an instance-local counter: comparing revs across two installs is meaningless. This is exactly the brief's "conflicts by rev/timestamp", made explicit. |
| Losing side of a conflict | `journals.service.create_conflict_copy` — the existing sync function, unchanged | CLAUDE.md's "nothing may overwrite an entry body destructively" already has one implementation. A second one in the importer would be a second thing to get wrong. |
| Instance identity | A `data/instance_id` file, created on first read | Needed by the manifest and by the conflict rule, and a file avoids the migration that a column would cost. It lives on the same volume as the database, which is the thing being identified. |
| Unknown people on import | Created as unclaimed (display name only, no email, no password, no session); grants restored only where the Steward ticked them | Audiences and shares resolve so the sharing structure survives a restore, but nobody gains reading access without a deliberate act — and a created person cannot sign in until the Steward issues a claim link. |
| Secrets in the archive | `password_hash`, `device_session`, and `link_token` are **never** serialised | An export is a file that gets emailed, copied to a stick, and left on a laptop. A phase-1 test asserts the exclusion by name so a later field addition cannot quietly widen it. |
| Print keepsake | One `@media print` block in `frontend/src/routes/layout.css` plus a Print button on both reading views | A dedicated print route would duplicate the reading view in two shells (route groups do not change the URL, so `(journaler)` and `(viewer)` cannot share one path). CSS on the screen that already exists is the smaller, truer thing. |
| Viewer bulk-export UI | None in v1 — endpoint plus tests only | The Viewer shell has no settings surface, and inventing one adds a control the brief did not ask for. Every reader still gets the single-entry keepsake from the reading view. |

## Architecture Overview

```
backend/src/evertold/
    instance.py                     # get_instance_id(): data/instance_id, created on first read
    export/
        __init__.py
        canonical.py                # dump_json + one record serializer per collection
        dates.py                    # memory_date_words(): fuzzy dates as prose, for journal.md
        markdown.py                 # render_journal_md()
        scope.py                    # ExportScope + resolve(): entry ids via visible_entry_filter
        manifest.py                 # FORMAT_VERSION, MEMBER_*, build_manifest()
        archive.py                  # write_archive(): the deterministic zip writer
        service.py                  # build_archive(session, person_id, scope) -> Path
    importer/
        __init__.py
        reader.py                   # ArchiveReader: bounded, allowlisted, never extracts to disk
        plan.py                     # ImportPlan: new / updated / identical / conflict
        people.py                   # person matching + PersonDecision
        apply.py                    # apply_plan(): Core writes, one transaction
    api/
        export.py                   # GET /api/journals/{id}/export, GET /api/entries/{id}/export
        imports.py                  # POST /api/admin/import/preview, .../apply  (Steward-only)
        schemas.py                  # + ImportPlanOut / ImportPersonOut / ImportDecisionsIn / ImportResultOut

backend/tests/
    test_instance_id.py             test_export_canonical.py      test_export_dates.py
    test_export_markdown.py         test_export_scope.py          test_export_archive.py
    test_export_service.py          test_export_api.py            test_export_visibility.py
    test_import_reader.py           test_import_plan.py           test_import_people.py
    test_import_apply.py            test_import_roundtrip.py      test_import_api.py

frontend/src/lib/
    api/export.ts                   # buildExportUrl + downloadArchive (blob -> anchor click)
    api/imports.ts                  # requestForm + previewImport / applyImport
    admin/importPlan.ts             # pure: plan -> plain sentences; default decisions
frontend/src/routes/
    (journaler)/export/+page.svelte
    admin/journals/[id]/export/+page.svelte
    admin/import/+page.svelte
    layout.css                      # + the @media print block
frontend/e2e/export-import.spec.ts
```

### Archive format v1

```
manifest.json
journal.md
data/journal.json
data/people.json
data/grants.json
data/audiences.json
data/audience_members.json
data/entries.json
data/entry_shares.json
data/prompts.json
data/life_facts.json
```

Members are written in exactly that order — which is also the FK-safe insert order the
importer replays, because `PRAGMA foreign_keys=ON` (`backend/src/evertold/db.py:25`) makes
order load-bearing. Within each file, records sort by primary key (UUIDv7, so id order is
creation order); `journal.md` alone uses the human order, memory-date then written.

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/journals/visibility.py` | `visible_entry_filter(person_id)` — compose it for every export scope; never branch it. |
| `backend/src/evertold/journals/service.py:381` | `list_entries(...)` — its `occurred_from`/`occurred_to` semantics and `order` values are the selection scope's semantics, already tested. |
| `backend/src/evertold/journals/service.py:447` | `create_conflict_copy(session, entry, fields=...)` — the losing side of an import conflict, unchanged. |
| `backend/src/evertold/sync/service.py:113-136` | The prompt-visibility rule (journaler-or-author) and the fact rule (journaler-only). The export must scope prompts and facts identically or an archive leaks what a pull would not. |
| `backend/src/evertold/sync/revision.py` | `next_rev`, and the `stamp_sync_columns` contract the importer deliberately steps around. |
| `backend/src/evertold/search/maintenance.py` | `check_integrity` / `rebuild_index` — the post-import assertion that `entry_fts` survived a Core-level write. |
| `backend/src/evertold/api/search.py` | Router style for a route that is neither Journaler-only nor Viewer-only: own module, `CurrentPersonDep`, `DbDep`. |
| `backend/src/evertold/auth/deps.py` | `CurrentPersonDep` for export, `get_current_steward` as a router-level dependency for import. |
| `backend/src/evertold/main.py:39-48` | `_ERROR_MAP` — new domain exceptions get their status and plain-language fallback here, not in a router. |
| `backend/tests/factories.py` | `make_person`, `make_steward`, `make_journal`, `make_audience`, `make_grant`, `make_entry`, `make_prompt`, `make_life_fact`, `share_entry`, `steward_client`, `login_as`. |
| `backend/tests/test_visibility_property.py` | `build_random_world` + `oracle_visible` — the phase-2 permission-matrix generator. Phase 4 points it at export. |
| `backend/tests/conftest.py` | `client`, `app_db`, `db_session`, `run_migrations`. `app_db` must be requested *with* `client`. |
| `frontend/src/lib/api/client.ts` | `ApiError` and the `request` shape. Import adds a `requestForm` sibling — `request` is JSON-only by construction. |
| `frontend/src/lib/journaler/entryDisplay.ts` | `entryHeading`, `memoryDateSummary` — the export screens and the print view must name and date a memory exactly as every other screen does. |
| `frontend/src/lib/strings.ts` | Every word. New `exportArchive: { … }` and `importArchive: { … }` blocks; no copy authored in a component. |
| `frontend/src/lib/components/SettingsSheet.svelte` | Where the Journaler's export link lives, beside "Refresh from server". |
| `frontend/e2e/steward.ts`, `frontend/e2e/viewer.ts` | `signInAsSteward`, `createJournaler`, `aFamily`, `publishEntry`, `reloadUntil`. `reloadUntil` is the waiting rule for every cross-context hand-off. |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | export-import-phase-01.md | Instance identity + canonical records | `instance.py`, `export/canonical.py`: the JSON encoder and one serializer per collection, with the secrets-exclusion test. Pure. | — |
| 2 | export-import-phase-02.md | Fuzzy date words + `journal.md` | `export/dates.py`, `export/markdown.py`: memory dates as prose and the readable journal, in memory-date-then-written order with prompt context. Pure. | 1 |
| 3 | export-import-phase-03.md | Scope, manifest, deterministic zip | `export/scope.py`, `export/manifest.py`, `export/archive.py`, `export/service.py`. Determinism proved by building twice. ARCHITECTURE.md updated. | 2 |
| 4 | export-import-phase-04.md | Export API + permission proof | `api/export.py`, the download-filename rule, streaming, and the phase-2 oracle pointed at export output. | 3 |
| 5 | export-import-phase-05.md | Import reader + hostile-zip defence | `importer/reader.py`: bounded, allowlisted, never extracts. Traversal / bomb / oversize / wrong-version / truncated all rejected with nothing written. | 3 |
| 6 | export-import-phase-06.md | Import plan (dry run) | `importer/plan.py`, `importer/people.py`: the new/updated/identical/conflict classification and display-name person matching. No writes. | 5 |
| 7 | export-import-phase-07.md | Import apply + API + round-trip proof | `importer/apply.py`, `api/imports.py`, the schemas, and the two round-trip properties. | 6 |
| 8 | export-import-phase-08.md | UI: export screens, import screen, print keepsake, e2e | `$lib/api/export.ts`, `$lib/api/imports.ts`, `$lib/admin/importPlan.ts`, three routes, the print CSS, strings, and `export-import.spec.ts`. | 4, 7 |

Each phase is sized to finish in one `/implement-plan` session (≈ ≤8 steps, ≤400 new lines).
Phases 1–3 and 5–7 are split for size rather than by the two-signal rule: the export builder
and the importer are each one architectural layer, but each is a session's work before any
HTTP exists. Phase 8 is the only frontend phase and carries the whole UI plus e2e; if it runs
long, the print keepsake (steps 5–6) is the natural place to break and resume.

## Deferred / Out of Scope for v1

- **Scheduled automatic exports.** Phase 12 covers disaster recovery with Litestream + restic;
  a cron that writes zips to the same volume the database lives on is not a backup.
- **Typeset PDF books.** FUTURE-IDEAS. The `@media print` view is the deliberate stand-in.
- **Media and attachments.** Entries are plain text in v1 (`models/entry.py:41`); there is
  nothing else to pack.
- **Reservoir prompts in the archive.** Global product content, reloaded on every boot
  (`main.py` lifespan). A `prompt.reservoir_prompt_id` naming a reservoir row this instance
  does not have is nulled on import rather than failing the FK.
- **Merging two live instances.** Import is a restore, not a two-way sync: it moves an archive
  into an instance, never the reverse, and it has no notion of what the source instance did
  after the archive was taken.
- **Cross-journal export in one archive.** One archive is one journal. A Viewer with two
  grants downloads two files; the manifest names exactly one journal, which is what makes the
  format simple enough to hand to a stranger.
- **Encrypted or password-protected archives.** A family that cannot open its own archive has
  not been given anything. Protecting the file is the filesystem's job.

## End-to-End Verification

After all eight phases:

```
just lint-api            # ruff check + format --check, 0 findings
just test-api            # full pytest suite
just lint-web            # eslint + svelte-check, 0 warnings
just test-web            # vitest
just test-e2e            # playwright, desktop + iPhone projects
```

Then a manual smoke against `just dev-api` + `just dev-web`:

1. Sign in as the Steward. `/admin/journals/{id}/export` → **Everything** → a zip downloads.
   Unpack it: `manifest.json` counts match the journal, `journal.md` reads like a life story
   with the question above each answer, and `data/entries.json` is sorted and human-legible.
2. Export the same journal again without changing anything. `unzip -p` both and diff every
   member except `manifest.json` → no differences.
3. Sign in as the Journaler. Settings → **Download my journal** → the same archive, minus
   nothing (drafts and trash present, each flagged in the manifest).
4. Sign in as a Viewer with a grant, `GET /api/journals/{id}/export` → the archive contains
   only published, non-trashed, permitted entries; no private ones, no drafts, no life facts.
5. Wipe the dev instance (`rm -rf backend/data`, `just migrate`), sign in as a new Steward,
   `/admin/import` → drop the step-1 zip → the dry-run says "N new, 0 updated, 0 identical,
   0 conflicts" and lists every person by display name for review. Tick the journaler and one
   viewer → **Import**.
6. The journal reads identically: same entry ids in the URL, same dates, same prompt context.
   Re-export and diff against the step-1 archive's `data/` members → no differences.
7. Import the same zip a second time → "0 new, 0 updated, N identical, 0 conflicts". Apply →
   nothing changes.
8. Edit one entry, then import the zip again → that entry alone is a conflict; the edit is
   untouched and a conflict copy appears on `/conflicts/{id}`.
9. Open any memory → **Print this memory** → the browser print preview shows large serif text,
   the question above the answer, the date in words, and no tab bar or buttons.
