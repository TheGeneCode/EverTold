# Phase 10 — Export & import

Builds on Phase 2 (schema) and benefits from 6–8 content. Paste into `/plan-feature`:

---

/plan-feature Implement export and import per `docs/ARCHITECTURE.md` §Export/import — the
"a family can always walk away with everything" guarantee, doubling as disaster recovery.
Scopes: whole journal, a selection (date/era/entry picks), or a single entry.

Requirements:
- Export zip format: `manifest.json` (format version, instance id, journal metadata, counts,
  export scope, generated-at), canonical JSON files for entries/prompts/life-facts/audiences
  (ids, revs, and links preserved), and a generated human-readable `journal.md` (entries in
  memory-date-then-written order with prompt context and fuzzy dates in words — pleasant to
  read as-is). Deterministic output for identical input (stable ordering) so diffs are
  meaningful.
- Access rules: Journaler and Steward export anything in the journal (including drafts +
  trash, flagged as such); a Viewer's export contains exactly what they can see (reuse the
  visibility predicate).
- Import: upload the zip to a fresh or existing instance (Steward-only); **dry-run report
  first** (N new, N updated, N identical, N conflicts by rev/timestamp) then apply;
  id-preserving so re-import is idempotent; never overwrites a newer local rev without
  flagging (create conflict copies per the sync rule). People/grants import maps by display
  name with a review step — access is re-granted deliberately, not blindly restored.
- Single-entry share/export: same zip in miniature, plus a print-friendly reading view
  (print CSS: big serif, prompt context, date words) as the poor-man's keepsake until the
  future book feature.
- UI: export lives in My Journal settings (Journaler) and admin (Steward); import in admin
  with the dry-run diff presented plainly. Long exports stream/background politely.

Tests: round-trip property — export → import into a fresh instance → export again →
byte-identical second archives (excluding generated-at); viewer-scoped export honors the
permission matrix; import dry-run vs apply parity; malformed/hostile zips rejected safely
(path traversal, oversized, wrong version → clear errors, nothing partial). Playwright:
Steward exports Grandma's journal, wipes a dev instance, imports, family sees identical
content. Out of scope: scheduled automatic exports (phase 12 backups cover disaster
recovery), typeset PDF books (FUTURE-IDEAS).
