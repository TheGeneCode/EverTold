## Notes for future plans (from phase 6)
- Transcript words stay on the attachment; they reach the entry body only when the Journaler taps "Add these words to my memory" (an ordinary `change()` autosave). Search should index attachment transcripts separately from the body.
- `pickResumableDraft` is unchanged: a voice-only entry is still not reopened by `/write`.
- e2e backends now run with `E2E_TRANSCRIBER_TOKEN` (`e2e/instances.ts`), so the worker API (`/api/transcriber/*`) is reachable from specs.
- `viewer-family-loop.spec.ts` (2 tests) and the new voice viewer spec fail on this machine at "Saved on this device" never reaching "Safe ✓"; the family-loop failures reproduce with phase 6 edits reverted, so look at that before trusting e2e green.

## Phase Context
Phase 7 of 7. Recordings are captured, uploaded, transcribed, played, and their words shown
(phases 1-6). Transcripts live in `attachment.transcript` (server) and in each mirrored entry's
`attachments[].transcript` (client). This phase makes **spoken words searchable** — server FTS and
on-device search — and closes the feature out in the docs. Strategy:
`plans/voice-capture-transcription/strategy-voice-capture-transcription.md`.
Run after `voice-capture-transcription-phase-06.md` is complete and green. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes from
its checkpoint.

# Plan: Transcript search + close-out

## Context
A memory told aloud must be as findable as one typed. The substrate deliberately left transcripts
out of FTS (`models/attachment.py` comment) pending this decision; the user chose to include them.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| `entry_fts` DDL + triggers to mirror | `backend/alembic/versions/1312f37a0f4b_v1_schema.py` (`_FTS_UP`: `fts5(title, body, content='entry', content_rowid='rowid', tokenize='porter unicode61')`; triggers `entry_fts_ai/_ad/_au`) |
| Search pipeline | `backend/src/evertold/search/service.py` (`search`, `_fts_pass`, `_literal_pass`, `_build_hit`, `Candidate`, `merge`, `rank` from `search/ranking.py`) |
| Snippets | `backend/src/evertold/search/highlight.py::make_snippet(text, terms)` |
| FTS maintenance | `backend/src/evertold/search/maintenance.py` (`check_integrity`, `rebuild_index`, `main`; `just rebuild-index`) |
| Migration test | `backend/tests/test_migrations.py::test_migration_matches_metadata` (ignores raw FTS objects by name — extend the ignore list) |
| Local search | `frontend/src/lib/search/local.ts` (`searchMirror`, `buildHit`, `contains`, `makeSnippet`) |

## Approach
A second external-content FTS5 table `attachment_fts(transcript)` over `attachment`, same
tokenizer, same three-trigger shape. A new `_transcript_pass` returns **candidate entry ids only**
(joining `attachment` → `entry`, excluding trashed attachments), merged into the existing
candidate list *before* the single `visible_entry_filter` query — so the security argument in
`search()`'s docstring is unchanged: no pass can leak an unreadable entry. Transcript hits rank as
body hits. The snippet falls back to the transcript when the body has no match, so the result
shows *why* it matched. Rejected: adding a column to `entry_fts` (external-content columns must
exist on the content table); a contentless FTS table (no `rebuild`, harder integrity check).

**Search ignores the Steward switches.** The transcript pass and the local mirror search run
whether or not voice recording / transcription are switched on: words that already exist stay
findable (a family that turns transcription off later has not asked to lose them). With nothing
transcribed the pass costs one empty FTS lookup. Add one test proving it (see Tests).

## Implementation Steps
**Model profile:** 2 opus · 2 sonnet · 1 haiku

### Step 1 — Migration: `attachment_fts`
**Model:** opus — raw FTS5 DDL + triggers in a reversible migration, and the metadata-comparison test
Create `backend/alembic/versions/<new_rev>_add_attachment_fts.py`, `down_revision` = the phase-1
revision (confirm with `uv run alembic heads`). Upgrade:
```sql
CREATE VIRTUAL TABLE attachment_fts USING fts5(
    transcript,
    content='attachment', content_rowid='rowid',
    tokenize='porter unicode61'
);
CREATE TRIGGER attachment_fts_ai AFTER INSERT ON attachment BEGIN
    INSERT INTO attachment_fts(rowid, transcript) VALUES (new.rowid, new.transcript);
END;
CREATE TRIGGER attachment_fts_ad AFTER DELETE ON attachment BEGIN
    INSERT INTO attachment_fts(attachment_fts, rowid, transcript) VALUES ('delete', old.rowid, old.transcript);
END;
CREATE TRIGGER attachment_fts_au AFTER UPDATE OF transcript ON attachment BEGIN
    INSERT INTO attachment_fts(attachment_fts, rowid, transcript) VALUES ('delete', old.rowid, old.transcript);
    INSERT INTO attachment_fts(rowid, transcript) VALUES (new.rowid, new.transcript);
END;
INSERT INTO attachment_fts(attachment_fts) VALUES ('rebuild');
```
Check how the v1 migration wrote the `delete` command (copy its exact column list) and confirm
`attachment` is a rowid table (it is unless declared `WITHOUT ROWID`; check the substrate
migration). Batch-mode table rebuilds of `attachment` in **future** migrations would drop these
triggers — say so in the docstring, as the v1 migration does for `entry_fts` if it does.
Downgrade: drop the three triggers, then `DROP TABLE IF EXISTS attachment_fts`.
Extend `test_migrations.py`'s FTS ignore list to `attachment_fts` and its shadow tables
(`attachment_fts_data`, `_idx`, `_content`?, `_docsize`, `_config` — match how `entry_fts` is ignored).
Docstring: reversible; no data change; rebuild indexes existing transcripts.

### Step 2 — Server transcript pass
**Model:** opus — composes with the visibility security argument; trashed-attachment exclusion is a silent leak if missed
`backend/src/evertold/search/service.py`:
- New `_transcript_pass(session, searched) -> list[Candidate]`:
  ```sql
  SELECT e.id AS entry_id, e.journal_id, e.created_at, bm25(attachment_fts) AS score
  FROM attachment_fts JOIN attachment AS a ON a.rowid = attachment_fts.rowid
                      JOIN entry AS e ON e.id = a.entry_id
  WHERE attachment_fts MATCH :expression AND a.deleted_at IS NULL
  ORDER BY score LIMIT :limit
  ```
  Same `match_expression`, same `OperationalError` fallback as `_fts_pass`. Candidates:
  `body_hit=True`, `title_hit=False`, `name_hit=False`, `fts_score=score`. Several recordings on
  one entry → several candidates; `merge` already folds by entry id (verify in `ranking.py`).
- `search()`: `fts_candidates = _fts_pass(...) + _transcript_pass(...)` **before** `body_scope`
  is computed, so a large journal's literal name scan also reads entries found only by their
  recordings. The single `select(Entry).where(... visible_entry_filter(person_id))` remains the
  only gate — add a sentence to the docstring naming the transcript pass among the candidate-only passes.
- `_build_hit`: if the body contains no highlight term (use the snippet's marks, or
  `highlight.mark_all(entry.body, terms)` empty), build the snippet from the first live audio
  attachment transcript that does match (`entry.attachments`, already filtered to live rows by
  the relationship). Keep the `Snippet` shape; no new wire field.
- `backend/src/evertold/search/maintenance.py`: `check_integrity` and `rebuild_index` run for
  both `entry_fts` and `attachment_fts` (loop over a tuple of names; keep return types —
  `rebuild_index` returns the entry count as today, log the attachment count too).

### Step 3 — Local (offline) search
**Model:** sonnet — extend an existing pure function
`frontend/src/lib/search/local.ts::searchMirror`: treat the concatenated
`entry.attachments.filter(a => a.kind === 'audio' && a.transcript).map(a => a.transcript).join('\n')`
as a third text, matched with `contains` like the body; a transcript match sets `body_hit`.
`buildHit`: when the body has no mark, `makeSnippet` from the transcript text. Mirror rows from
before phase 2 may lack the field — guard with `?? []` / `?? null`.

### Step 4 — Docs close-out
**Model:** haiku — doc edits fully specified
- `docs/FUTURE-IDEAS.md`: remove item 1's text, leaving the gap per the file's numbering rule;
  add one line in its place: `1. *(shipped — see plans/complete/<n> - voice-capture-transcription/)*`
  **only if** that is the file's convention for shipped items (check how item 4's shipped half
  is cited); update the "attachment substrate now exists" sentence in item 2 if it references item 1.
  Add a Tier-2/3 entry for the Deferred list in the strategy: cloud/third-party transcription
  engines (with the privacy note), name hints via `initial_prompt`, transcript backfill, offline
  transcript edits. Bump "Next item number" accordingly.
- `backend/src/evertold/models/attachment.py`: replace "nothing indexes it" in the `transcript`
  comment with a pointer to `attachment_fts`.
- `docs/ARCHITECTURE.md` §Search: one paragraph on `attachment_fts` and the transcript pass.
- `GLOSSARY.md` §Journal objects: add **Recording** (an audio Attachment a Journaler made in the
  app or uploaded), **Transcript** (the words written down from a Recording — by the
  Transcriber or fixed by the Journaler; never written into the Entry body by the server), and
  **Transcriber** (the pull worker that turns Recordings into Transcripts; `docs/ops/TRANSCRIPTION.md`).
- `README.md` features list: voice answers with private transcription — **optional**: the Steward
  can switch recording and transcription off separately (both on by default), and a host that
  cannot run Whisper just leaves the transcriber unconfigured.
- `docs/ARCHITECTURE.md`: a short "Feature switches" note — `app_setting` key/value table,
  `evertold.features`, default-on, "off hides the recorder and stops new work; never hides, blocks or
  deletes what exists". Keep the pattern generic so a future optional feature reuses it.
- `GLOSSARY.md`: add **Feature switch** (a Steward-controlled on/off for an optional capability).

### Step 5 — Tests
**Model:** sonnet — tests from the table
Backend in `backend/tests/test_search_*.py` (find the file covering `_fts_pass`; add a sibling
`test_search_transcripts.py` if it would mix subjects); frontend in `frontend/src/lib/search/local.test.ts`.

## Tests
| Test | Setup | Expected |
|---|---|---|
| `test_attachment_fts_tracks_insert_update_delete` | insert attachment with transcript; update; delete row | MATCH count 1 → reflects new words → 0 |
| `test_search_finds_entry_by_spoken_word_only` | body lacks "accordion", transcript has it | entry in results; snippet contains "accordion" |
| `test_search_transcript_hit_respects_visibility` | private entry of another journal with matching transcript | not returned to a Viewer without access |
| `test_search_finds_spoken_word_with_both_switches_off` | existing transcript; `set_features(voice_recording=False, transcription=False)` | entry still found |
| `test_search_ignores_trashed_recording` | trashed attachment with matching transcript | no hit |
| `test_search_body_snippet_preferred_when_both_match` | both match | snippet from body |
| `test_rebuild_and_integrity_cover_attachment_fts` | corrupt-free DB | `check_integrity` True; `rebuild_index` runs both |
| `test_migration_matches_metadata` (existing) | — | still green with the new ignore entries |
| `searchMirror matches transcript` (vitest) | mirror entry with audio transcript | hit with `body_hit: true`, snippet from transcript |
| `searchMirror tolerates attachments without transcript field` | legacy row | no throw |

## Verification
- `cd backend; uv run alembic upgrade head`, `uv run alembic downgrade -1`, `uv run alembic upgrade head` on a scratch data dir.
- `just check-fast`
- `just check-e2e-smoke e2e/search.spec.ts e2e/search-offline.spec.ts e2e/voice-recording.spec.ts`
- `just rebuild-index` on a dev DB — completes and reports both indexes.
