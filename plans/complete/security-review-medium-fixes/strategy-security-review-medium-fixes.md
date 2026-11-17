# Strategy: Security review — Medium fixes (BACKLOG #28–#32)

## Overview

Closes the five Medium findings from the 2026-11-13 security review (`docs/BACKLOG.md` items
28–32). They cluster into three subsystems: **mail** (#30 SMTP TLS unverified, #31 raw link
tokens at rest in `email_job.payload`), **import** (#28 archive-supplied `mime` served inline →
stored XSS, #29 records not bound to the archive's journal + silent entry overwrite +
ungated audience memberships), and **export** (#32 a Viewer's archive carrying removed photos,
everyone's contact details and the whole sharing graph). End state: every emailed link is
re-derived at send time and never stored; SMTP verifies certificates; attachment blobs are
served under a sandbox CSP and import re-sniffs every blob; an import refuses any record bound
to another journal, gates memberships behind the Steward's per-person consent, snapshots any
entry it overwrites and names every replaced memory in the preview; a Viewer's export contains
only what that Viewer can already read. Phased because the import work alone exceeds one
session; #28 is split from #29 so the XSS fix can ship first, and the #29 preview UI is its own
phase for session size.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| #31 link at rest | Emailed links' raw token = `HMAC-SHA256(link_secret, "evertold-link-v1:" + link_token.id)`; payload stores `link_token_id` only; URL re-derived at send | User decision 2026-11-16. No new dependency, no ciphertext in the DB or Litestream WAL history, and a link already used / expired / re-issued is suppressed instead of mailed dead. |
| Link secret storage | New `link_secret` file via `datadir_file.DataDirFile` | Same reasoning as `mail/secret.py` (unsubscribe key): a DB-only copy must carry no usable credential. |
| Legacy link jobs | One-way Alembic data migration strips `claim_url` from every `kind='link'` payload | `evertold.ops.migrate` writes a verified pre-migration backup, which satisfies the "reversible or back up" invariant. Pending legacy jobs are suppressed (Steward re-sends). |
| #30 TLS | `ssl.create_default_context()` on `SMTP_SSL(context=)` and `starttls(context=)` | Backlog fix; a relay with a private CA is deferred (no setting added). |
| #28 serving | Blob route sets its own `Content-Security-Policy` (`sandbox; default-src 'none'` + media allowances + the middleware's own directives); any mime not on the allowlist is served `application/octet-stream` + `attachment` | Covers rows already imported before the fix, not just future imports. Middleware uses `setdefault`, so a route-set CSP wins. |
| #28 import | Re-sniff each media member through the upload path's own sniffer (`_sniff_head` made public as `sniff_stream`) and store the *sniffed* mime/kind; unsupported → drop row | Zero duplication with the upload path. |
| #29 binding | New `importer/binding.py::assert_bound_to_journal` called from `build_plan` | One place answers "does every record and every same-id local row belong to `archive.journal_id`"; replaces the entries-only loop in `_guard_journal_identity`. |
| #29 overwrite | Snapshot-then-update: before an `updated` entry overwrites content, store the local version via `create_conflict_copy(fields={})` | User decision 2026-11-16. Lossless; legitimate restores still update. |
| #29 memberships | Inserted only for archive people whose `restore_grant` is ticked; default tick turned off when the person would join a new audience | Reuses the existing per-person consent checkbox rather than adding a second one. |
| #32 people | Non-owner archives emit `people.json` with `email`, `email_verified_at`, `phone` = `null` (keys kept) | Import already ignores those fields (`apply._apply_people`), so the format stays readable by every importer. |

## Architecture Overview

```
backend/src/evertold/
  auth/link_secret.py            NEW  (phase 1) DataDirFile "link_secret" + get_link_secret()
  auth/links.py                  MOD  (phase 1) derive_link_token, link_url, issue_link(emailable=), deliverable_link_url
  mail/transport.py              MOD  (phase 1) verified TLS context
  mail/producers.py              MOD  (phase 1) payload carries link_token_id, not claim_url
  mail/context.py                MOD  (phase 1) _link_context re-derives URL or suppresses
  datadir_file.py                MOD  (phase 1) docstring: three files now
  api/admin/links.py, api/auth.py MOD (phase 1) issue_link(..., emailable=True) on the email paths
  alembic/versions/<rev>_scrub_link_job_urls.py NEW (phase 1)
  attachments/service.py         MOD  (phase 2) _sniff_head -> sniff_stream (public)
  middleware/security_headers.py MOD  (phase 2) ATTACHMENT_CSP constant
  api/attachments.py             MOD  (phase 2) CSP + octet-stream fallback on blob route
  importer/apply.py              MOD  (phase 2) re-sniff media; (phase 3) membership gating, entry snapshot
  importer/binding.py            NEW  (phase 3) assert_bound_to_journal
  importer/plan.py               MOD  (phase 3) call binding guard; new_memberships; updated-entry reason
  api/schemas/imports.py         MOD  (phase 4) replacements[], new_audiences[], suggested_restore_grant rule
  export/canonical.py            MOD  (phase 5) person_public_record
  export/scope.py                MOD  (phase 5) non-owner filters
  export/service.py              MOD  (phase 5) choose person serializer by is_owner
frontend/src/
  lib/api/imports.ts             MOD  (phase 4) types
  lib/strings.ts                 MOD  (phase 4) importArchive copy
  routes/admin/import/+page.svelte MOD (phase 4) replacements section + per-person audience line
docs/
  ops/SECURITY.md, ops/BACKUPS.md, ARCHITECTURE.md (Export / import), BACKLOG.md
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/datadir_file.py::DataDirFile` | Minted-on-first-read secret file (phase 1) |
| `backend/src/evertold/mail/secret.py` | Shape to mirror for `auth/link_secret.py` |
| `backend/src/evertold/auth/tokens.py::hash_token` | Hash check of a re-derived token |
| `backend/src/evertold/attachments/service.py::_sniff_head` | Becomes `sniff_stream`, shared by upload and import |
| `backend/src/evertold/attachments/mime.py::media_for_mime`, `UnsupportedMediaError` | Allowlist test at serve time; drop signal at import |
| `backend/src/evertold/middleware/security_headers.py::_CSP_DIRECTIVES` | Composed into the blob CSP so frame-ancestors etc. are not lost |
| `backend/src/evertold/journals/service.py::create_conflict_copy` | Snapshot the local entry before an import overwrite |
| `backend/src/evertold/importer/people.py::resolve_id_map` (`grant_restores`) | Consent set gating memberships |
| `backend/tests/test_import_plan.py::_export_bytes/_edit_member/_set_record_fields/plan_for` | Tampered-archive test construction |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `security-review-medium-fixes-phase-01.md` | Mail: verified TLS + links never at rest | #30, #31 closed | — |
| 2 | `security-review-medium-fixes-phase-02.md` | Attachments: sandboxed serving + import re-sniff | #28 closed | — |
| 3 | `security-review-medium-fixes-phase-03.md` | Import: journal binding, membership consent, overwrite snapshot (backend) | #29 backend | 2 (same file `importer/apply.py`) |
| 4 | `security-review-medium-fixes-phase-04.md` | Import preview: replaced memories + new audiences | #29 closed | 3 |
| 5 | `security-review-medium-fixes-phase-05.md` | Viewer export scope | #32 closed | — |

Phases 1, 2 and 5 are independent; 3→4 are ordered. Run in numeric order for a clean queue.

## Deferred / Out of Scope for v1

- A setting for an SMTP relay with a private CA (`EVERTOLD_SMTP_CA_FILE`) — add when a family needs it.
- Signing export archives so an importer can tell an owner's export from a Viewer-edited one.
- Re-sniffing blobs already stored by past imports (the serve-time guard neutralises them; an
  `attachments/integrity.py` deep-check could repair the column later).
- Low items 33–43 (separate plans). #33/#34 touch `auth/links.py` too — do them after phase 1.
- Purging Litestream WAL history that already holds plaintext link URLs — it ages out with the
  replica's retention; documented in `docs/ops/SECURITY.md` by phase 1.

## End-to-End Verification

- `just check-fast` green after each phase.
- `just check-e2e-smoke e2e/export-import.spec.ts` after phase 4.
- Manual, after all phases (dev server, `just dev` or equivalent):
  1. With the dev mailbox on, `POST /api/auth/forgot` for the Steward → the dev mailbox JSON
     holds a working `/reset-password#…` link; `SELECT payload FROM email_job` shows
     `link_token_id`, no URL.
  2. Import an export whose `attachments.json` claims `"mime": "text/html"` for a real JPEG →
     the row stores `image/jpeg`; `GET /api/attachments/<id>/blob` returns
     `Content-Security-Policy` containing `sandbox`.
  3. Import a Viewer-edited export that adds the Viewer to the wider audience and bumps one
     entry's `updated_at` → preview lists the entry under "will be replaced" and the person row
     shows the new audience with the restore box unticked; applying leaves a private draft
     conflict copy of the old text.
  4. As a Viewer, `GET /api/journals/{id}/export` → `people.json` has null emails/phones,
     `grants.json` holds only the caller's grant, no removed photo in `media/`.
- Close items 28–32 in `docs/BACKLOG.md` (move to Closed with mechanism + files), per phase.
