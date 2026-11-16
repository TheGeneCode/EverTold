## Phase Context
Phase 2 of 5. Independent of phase 1 (mail). This phase closes BACKLOG #28 (import stores the
archive's `mime` verbatim → stored XSS on the app origin). Phase 3 edits `importer/apply.py`
after this one, so run this first.
Strategy index: `plans/security-review-medium-fixes/strategy-security-review-medium-fixes.md`.
Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` —
it resumes from its checkpoint.

# Plan: Attachments — sandboxed blob serving and import re-sniff

## Context
`importer/apply.py::_attachment_row` writes `record["mime"]`/`record["kind"]` straight from the
archive, and `api/attachments.py` serves the blob with `media_type=attachment.mime` and
`Content-Disposition: inline`, so an archive declaring `text/html` for an HTML blob runs script
on the app origin for whoever opens the link. The upload path sniffs bytes against an
allowlist (`attachments/mime.py`); import never does. After this phase the importer stores the
*sniffed* type (or drops the row), and the blob route can never render a document even for a
row that is already bad.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Byte sniff + allowlist | `backend/src/evertold/attachments/mime.py` (`sniff`, `MAX_SNIFF_BYTES`, `MediaType`, `media_for_mime`, `UnsupportedMediaError`) |
| Stream sniffer used by upload | `backend/src/evertold/attachments/service.py::_sniff_head` (lines 150-174), called in `add_attachment` (~line 214) |
| Import attachment apply | `backend/src/evertold/importer/apply.py::_attachment_row` (421-440), `_apply_attachments` (448-531), `_stream_member` (443-445) |
| Blob route | `backend/src/evertold/api/attachments.py` (~160-195) |
| CSP directives + `setdefault` merge | `backend/src/evertold/middleware/security_headers.py` (`_CSP_DIRECTIVES`, `SecurityHeadersMiddleware`) |
| Import test helpers | `backend/tests/test_import_plan.py` (`_export_bytes`, `_edit_member`, `_set_record_fields`); `backend/tests/test_import_apply.py` |

## Approach
Two independent layers. **Serve time:** the blob route sets its own
`Content-Security-Policy` = the middleware's directives + `sandbox; default-src 'none';
img-src 'self'; media-src 'self'; style-src 'unsafe-inline'` (a CSP on an image/audio response
does not affect `<img>`/`<audio>` embedding, and lets a top-level navigation still display the
media), and any stored mime not on the allowlist is served `application/octet-stream` with
`Content-Disposition: attachment` — this neutralises rows imported before the fix. The
middleware `setdefault`s CSP, so the route's header wins. **Import time:** move `_sniff_head`
into `mime.py` as public `sniff_stream` (upload keeps using it), wrap each media member stream
with it, and write the sniffed `mime`/`kind`; `UnsupportedMediaError` drops the row and counts
a dropped reference exactly like a hash mismatch. Rejected: validating the declared mime
against `media_for_mime` only (an allowlisted label on HTML bytes would still pass through to a
download filename/kind mismatch).

## Implementation Steps
**Model profile:** 0 opus · 3 sonnet · 0 haiku

### Step 1 — `sniff_stream` becomes a shared public helper
**Model:** sonnet — move + rename
- Move `_sniff_head` from `c:\Users\localuser\dev\evertold\backend\src\evertold\attachments\service.py`
  to `c:\Users\localuser\dev\evertold\backend\src\evertold\attachments\mime.py` as
  `def sniff_stream(chunks: Iterable[bytes]) -> tuple[MediaType, Iterator[bytes]]`, body and
  docstring unchanged except one added sentence: "Shared by upload and import
  (`importer/apply.py`), so both decide a stored type the same way." Add
  `from collections.abc import Iterable, Iterator` to `mime.py`.
- In `service.py`, import `sniff_stream` from `evertold.attachments.mime` and replace the call
  in `add_attachment`; drop now-unused imports (`sniff`, `MAX_SNIFF_BYTES` if unused). Grep
  `_sniff_head` in `backend/tests` and update any direct references.

### Step 2 — Import stores the sniffed type, or drops the row
**Model:** sonnet — localised change in one function, test-backed
`c:\Users\localuser\dev\evertold\backend\src\evertold\importer\apply.py`:
- Imports: `from evertold.attachments.mime import MediaType, UnsupportedMediaError, sniff_stream`.
- `_attachment_row(record, media: MediaType)`: `"kind": media.kind.value`, `"mime": media.mime`;
  every other field unchanged. Docstring: the archive's `mime`/`kind` are labels, never trusted
  (BACKLOG #28).
- In `_apply_attachments`, replace the `blobs.put_stream(root, _stream_member(...), ...)` call:
  ```python
  try:
      media, stream = sniff_stream(_stream_member(zf, f"media/{sha256}"))
  except UnsupportedMediaError:
      dropped += 1
      logger.error("Import: refused attachment %s — media/%s is not a photo or recording", key, sha256)
      continue
  try:
      ref = blobs.put_stream(root, stream, max_bytes=max_bytes)
  except blobs.BlobError as exc: ...  # unchanged
  ```
  After the hash check, if `media.mime != record["mime"]` log INFO
  `"Import: attachment %s declared %s, stored as %s"`. Pass `media` to `_attachment_row`.
- Docstring of `_apply_attachments`: add that a member whose bytes are not on the upload
  allowlist drops the row too.

### Step 3 — Blob route serves under a sandbox CSP and never renders an unknown type
**Model:** sonnet — header wiring with a named pattern
`c:\Users\localuser\dev\evertold\backend\src\evertold\middleware\security_headers.py`: add public
```python
#: The policy for an attachment blob response (`api/attachments.py`). A route-set header wins
#: over the middleware's `setdefault`, so this must restate `_CSP_DIRECTIVES` itself.
#: `sandbox` + `default-src 'none'` mean that even a mislabelled document opened by top-level
#: navigation cannot run script or reach the origin; img/media/style allowances let a photo
#: or recording opened directly still display. BACKLOG #28.
ATTACHMENT_CSP = "; ".join((*_CSP_DIRECTIVES, "sandbox", "default-src 'none'", "img-src 'self'", "media-src 'self'", "style-src 'unsafe-inline'"))
```
`c:\Users\localuser\dev\evertold\backend\src\evertold\api\attachments.py` blob route:
- `from evertold.middleware.security_headers import ATTACHMENT_CSP`.
- Add `"Content-Security-Policy": ATTACHMENT_CSP` to `shared_headers` (so the 304 carries it too).
- `media = media_for_mime(attachment.mime)`; if `media is None`: log WARNING with the
  attachment id and stored mime, respond `FileResponse(path, media_type="application/octet-stream",
  headers={**shared_headers, "Content-Disposition": f'attachment; filename="{attachment.id}.bin"'})`.
  Otherwise unchanged (`media_type=media.mime`, `inline`).
- Extend the route docstring: CSP is enforced even when `EVERTOLD_CSP_REPORT_ONLY` is on — the
  middleware's report-only header is a different header name and does not replace this one.
`c:\Users\localuser\dev\evertold\docs\ops\SECURITY.md` § "Response headers: who sets what": one
bullet — the attachment blob route sets its own enforced CSP (`ATTACHMENT_CSP`).
`c:\Users\localuser\dev\evertold\docs\BACKLOG.md`: move #28 to Closed with mechanism and files.

## Tests
Shared fixtures: `db_session`, `client`, factories (`make_person`, `make_journal`,
`make_entry`), `add_attachment` for real rows; tampered archives via the helpers in
`tests/test_import_plan.py` (copy or import them — do not duplicate if a shared module exists;
check `backend/tests/` for an import-helpers module first).

| Test name (file) | Setup | Expected |
|---|---|---|
| `test_import_stores_sniffed_mime_not_declared` (test_import_apply.py) | export a journal with one JPEG attachment; edit `attachments.json` → `"mime": "text/html", "kind": "audio"`; import into a fresh instance | row `mime == "image/jpeg"`, `kind == photo` |
| `test_import_drops_attachment_whose_bytes_are_html` (test_import_apply.py) | archive with `media/<sha256(b"<html><script>…")>` holding HTML and a record `"mime": "image/png"` | no Attachment row; `dropped_references` includes it; entry still imported |
| `test_blob_response_carries_sandbox_csp` (test_api_attachments.py) | journaler uploads JPEG, GETs blob | 200; `Content-Security-Policy` contains `sandbox` and `default-src 'none'` and `frame-ancestors 'none'`; `Content-Type: image/jpeg`; `inline` |
| `test_blob_with_unknown_mime_is_downloaded_not_rendered` (test_api_attachments.py) | upload JPEG, then Core-update the row's `mime` to `text/html` | `Content-Type: application/octet-stream`; `Content-Disposition` starts `attachment`; CSP present |
| `test_blob_304_carries_csp` (test_api_attachments.py) | GET with `If-None-Match` = ETag | 304 with CSP header |
| `test_sniff_stream_restreams_head` (test_attachment_mime.py) | chunks `[b"\xff\xd8", b"\xff" + 40*b"x"]` | media jpeg; joined restream equals input |
| `test_sniff_stream_empty_is_unsupported` (test_attachment_mime.py) | `[]` | `UnsupportedMediaError` |

## Verification
- `just check-fast` (lint + unit tests, both stacks) — once, after the QA handoff.
- Smoke (intent): with the dev server running, upload a photo to an entry, then
  `curl -sI -b <session cookie> http://localhost:<port>/api/attachments/<id>/blob` → headers
  include `Content-Security-Policy: … sandbox; default-src 'none' …` and
  `Content-Type: image/jpeg`.
