## Phase Context
Phase 1 of 5. No prior phase. This phase closes BACKLOG #30 (SMTP TLS without certificate
verification) and #31 (raw claim/invite/reset URLs stored in `email_job.payload` forever).
Strategy index: `plans/security-review-medium-fixes/strategy-security-review-medium-fixes.md`.
Sized for one `/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` —
it resumes from its checkpoint.

# Plan: Mail — verified TLS and emailed links never at rest

## Context
`mail/transport.py` opens SMTP TLS with Python's unverified default context, so anyone on path
to the relay reads every message and the SMTP password. Separately, `mail/producers.py::
enqueue_link_delivery` stores the raw-token URL in `email_job.payload` and nothing ever clears
it; a DB-only copy (Litestream replica, checkpoint, pre-migration copy) plus a `/forgot` call
yields a Steward takeover. After this phase the relay must present a valid certificate, and an
emailed link's raw token is never written to the database — it is re-derived at send time from
a data-volume secret.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Minted-on-first-read data-volume file | `backend/src/evertold/datadir_file.py::DataDirFile` |
| Pattern to mirror (unsubscribe key) | `backend/src/evertold/mail/secret.py` |
| Token hash | `from evertold.auth.tokens import hash_token` |
| Link minting / URLs | `backend/src/evertold/auth/links.py` (`issue_link`, `claim_url`, `reset_password_url`, `IssuedLink`, `LINK_TOKEN_BYTES`) |
| Link job producer | `backend/src/evertold/mail/producers.py::enqueue_link_delivery` (lines 123-146) |
| Link job context | `backend/src/evertold/mail/context.py::_link_context` (lines 203-218) |
| Email callers | `backend/src/evertold/api/admin/links.py::send_link_by_email` (~line 148), `backend/src/evertold/api/auth.py` forgot route (~line 273) |
| Worker suppression contract | `backend/src/evertold/mail/worker.py::build_message` — a `None` context ⇒ job marked sent, not dead |
| ID generator | `from evertold.models.base import new_id` |
| Alembic head (down_revision) | `89987affba45` (`backend/alembic/versions/89987affba45_add_device_session_key_and_revoke_reason.py`) |
| Pre-migration backup gate | `evertold.ops.migrate` (docs/ops/UPDATE.md) |

## Approach
#30 is two keyword arguments. #31 uses deterministic derivation (user decision 2026-11-16): a
link minted *for email* gets `raw = base64url(HMAC-SHA256(link_secret, b"evertold-link-v1:" +
token_id))`, so the DB keeps only `hash_token(raw)` as today and the job payload keeps only
`link_token_id`. At send time `_link_context` reloads the `LinkToken`, refuses it if used or
expired (which also covers re-issue, since `_invalidate_unused` burns prior links), re-derives
the raw token, checks `hash_token(raw) == token.token_hash` (a lost/replaced secret file shows
up as a mismatch → suppress with a warning), and builds the URL. Links shown on screen
(`reissue_link`, demo seed) stay `secrets.token_urlsafe` — only emailed links are derivable.
Rejected: Fernet encryption (new dependency, ciphertext still in WAL history, same threat
model) and blank-after-send (URL still in the DB and replica while pending).

Threat-model note for the docs: a copy of the **whole data volume** (DB + `link_secret`) can
still derive unused emailed links — the same exposure the unsubscribe key already accepts;
restic snapshots are encrypted client-side.

## Implementation Steps
**Model profile:** 1 opus · 4 sonnet · 0 haiku

### Step 1 — Verified TLS on the SMTP transport
**Model:** sonnet — two call sites, test fakes need the new kwarg
`c:\Users\localuser\dev\evertold\backend\src\evertold\mail\transport.py`:
- `import ssl`.
- In `SmtpTransport.send`, build `context = ssl.create_default_context()` once before the
  `try`; pass `context=context` to `smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port,
  timeout=..., context=context)` and to `client.starttls(context=context)`.
- Docstring line on `SmtpTransport`: the relay must present a certificate valid for
  `EVERTOLD_SMTP_HOST`; `ssl.SSLCertVerificationError` is an `OSError` subclass, so it is
  already wrapped as `TransportError` (retry, then dead-letter) — say so in a comment.
`c:\Users\localuser\dev\evertold\backend\tests\test_mail_transport.py`: the existing fakes
(`lambda host, port, timeout: _FakeSmtpClient(...)`) must accept `context=None`; make
`_FakeSmtpClient.starttls` accept `context=None` and record it. Add the tests in the Tests
table.
`c:\Users\localuser\dev\evertold\.env.example`: on the comment line above `EVERTOLD_SMTP_USE_TLS`
(no inline comments), add that the relay's certificate is verified against the system CA store.

### Step 2 — The link secret file
**Model:** sonnet — mirror of `mail/secret.py`
New `c:\Users\localuser\dev\evertold\backend\src\evertold\auth\link_secret.py`:
```python
"""The HMAC key emailed link tokens are derived from (auth/links.py::derive_link_token).

A file on the data volume for the same reason as mail/secret.py: a database-only copy —
Litestream replica, checkpoint, pre-migration copy — must carry no usable link. Losing it
only suppresses link mails still queued (their re-derived token no longer matches the stored
hash); links already delivered keep working, because redemption checks the hash alone.
"""
import logging
import secrets
from pathlib import Path

from evertold.config import get_settings
from evertold.datadir_file import DataDirFile

logger = logging.getLogger(__name__)

LINK_SECRET_FILENAME = "link_secret"
LINK_SECRET_BYTES = 32
_MAX_SECRET_LEN = 128
_file = DataDirFile(LINK_SECRET_FILENAME, max_len=_MAX_SECRET_LEN, label="link secret")

def link_secret_path() -> Path: ...          # _file.path(get_settings().data_dir)
def _mint_secret() -> str: ...               # logger.info("Minted a new link secret"); token_urlsafe(LINK_SECRET_BYTES)
def get_link_secret() -> bytes: ...          # _file.read(get_settings().data_dir, _mint_secret).encode("utf-8"); never log
```
`c:\Users\localuser\dev\evertold\backend\src\evertold\datadir_file.py`: module docstring "Two things
live this way" → three, naming `auth/link_secret.py`.

### Step 3 — Derivable emailed links and send-time re-derivation
**Model:** opus — security invariant; a silent hash mismatch would quietly stop every link mail
File: `c:\Users\localuser\dev\evertold\backend\src\evertold\auth\links.py`. Existing imports:
`secrets`, `sqlalchemy as sa`, `Session`, `hash_token` (`evertold.auth.tokens`), `get_settings`,
`LinkPurpose, LinkToken, Person` (`evertold.models`), `utcnow` (`evertold.models.base`). Add
`import base64, hashlib, hmac`, `from evertold.auth.link_secret import get_link_secret`,
`from evertold.models.base import new_id`.

1. `IssuedLink` gains `emailable: bool = False` (frozen dataclass; keep field order
   `token, raw_token, url, emailable`).
2. New `_DERIVE_CONTEXT = b"evertold-link-v1:"` and
   ```python
   def derive_link_token(token_id: str) -> str:
       """The raw token of an emailed link, recomputable from its id and the link secret.
       43 urlsafe chars, the same shape as secrets.token_urlsafe(LINK_TOKEN_BYTES)."""
       digest = hmac.new(get_link_secret(), _DERIVE_CONTEXT + token_id.encode("utf-8"), hashlib.sha256).digest()
       return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
   ```
3. Extract the purpose→URL conditional at the end of `issue_link` into
   `def link_url(purpose: LinkPurpose, raw_token: str) -> str` (password_reset →
   `reset_password_url`, else `claim_url`) and use it in `issue_link`.
4. `issue_link(..., grant_payload=None, emailable: bool = False)`: when `emailable`, set
   `token_id = new_id()`, `raw_token = derive_link_token(token_id)`, and construct
   `LinkToken(id=token_id, ...)`; otherwise unchanged (`secrets.token_urlsafe`, default id).
   Return `IssuedLink(..., emailable=emailable)`.
5. New:
   ```python
   def deliverable_link_url(session: Session, token_id: str | None) -> str | None:
       """The URL an emailed link job should carry right now, or None to suppress the mail.
       None when: no id (a pre-migration job), no row, used (incl. burned by a re-issue),
       expired, or the re-derived token no longer hashes to the stored one (link_secret
       lost or replaced — logged WARNING with the token id, never the token)."""
   ```
   Load via `session.get(LinkToken, token_id)`; used = `used_at is not None`; expired =
   `expires_at <= utcnow()`; compare with `hmac.compare_digest(hash_token(raw), token.token_hash)`.
   Return `link_url(token.purpose, raw)`.
6. Update the module docstring: "only `hash_token(raw)` is stored" stays true; add one
   paragraph on emailed links being derived and never stored (point at
   `docs/ops/SECURITY.md` § Emailed links).

Callers — pass `emailable=True`:
- `c:\Users\localuser\dev\evertold\backend\src\evertold\api\admin\links.py::send_link_by_email`
  (`issue_link(db, person=person, purpose=purpose, created_by=current.person, emailable=True)`).
- `c:\Users\localuser\dev\evertold\backend\src\evertold\api\auth.py` forgot route
  (`issue_link(db, person=person, purpose=LinkPurpose.password_reset, created_by=person, emailable=True)`).
Do not change `reissue_link` or `demo_seed` — on-screen links stay random.

### Step 4 — Producer and context carry the id, not the URL
**Model:** sonnet — two small edits plus test fixture updates
`c:\Users\localuser\dev\evertold\backend\src\evertold\mail\producers.py::enqueue_link_delivery`:
- First line: `if not issued.emailable: raise ValueError("enqueue_link_delivery needs a link issued with emailable=True")` (programming error, caught by tests).
- Payload becomes `{"purpose": issued.token.purpose.value, "link_token_id": issued.token.id, "journaler": journaler_display_name}`. Rewrite the comment: the raw token is never stored; the URL is re-derived at send (`auth/links.py::deliverable_link_url`).
`c:\Users\localuser\dev\evertold\backend\src\evertold\mail\context.py::_link_context`:
- `url = deliverable_link_url(session, job.payload.get("link_token_id"))`; `if url is None: return None` (worker marks the job sent — suppression, not failure). Context key stays `"claim_url": url` so `mail/render.py` and its tests are untouched. Update the docstring.
Fix existing tests that assert the old payload: `tests/test_mail_producers.py` (~62-73,
~131: issue with `emailable=True`, assert `payload["link_token_id"] == issued.token.id` and
`"claim_url" not in payload`), `tests/test_password_reset_api.py` (~333-345: assert the URL
via `deliverable_link_url(db_session, job.payload["link_token_id"])` contains
`/reset-password#` and not `/join#`), `tests/test_mail_context.py` (~453-460),
`tests/test_mail_worker.py` (~41) and `tests/test_dev_run_jobs_api.py` (~25) — build link
payloads from a real `issue_link(..., emailable=True)` row instead of a literal URL. Grep
`claim_url` under `backend/tests` for any other payload literal.

### Step 5 — Scrub stored URLs from existing link jobs
**Model:** sonnet — single SQL statement migration
New `c:\Users\localuser\dev\evertold\backend\alembic\versions\b4e8d2a61c95_scrub_link_job_urls.py`
(`revision = "b4e8d2a61c95"`, `down_revision = "89987affba45"`). Docstring: one-way data
scrub for BACKLOG #31; the reversibility invariant is met by `evertold.ops.migrate`'s verified
pre-migration backup; pending legacy link jobs lose their URL and are suppressed at send
(Steward re-sends from the person page).
```python
def upgrade() -> None:
    op.execute(
        "UPDATE email_job SET payload = json_remove(payload, '$.claim_url') "
        "WHERE kind = 'link' AND json_extract(payload, '$.claim_url') IS NOT NULL"
    )

def downgrade() -> None:
    # Intentionally nothing: a scrubbed secret cannot be restored, and must not be.
    pass
```
Verify the column name/table (`email_job.payload`, `kind`) against
`backend/src/evertold/models/` before writing.

### Step 6 — Docs and backlog
**Model:** sonnet — prose
- `c:\Users\localuser\dev\evertold\docs\ops\SECURITY.md`: new section `## Emailed links` after
  `## The unsubscribe token`: derivation, what a DB-only copy yields (nothing), what a
  data-volume copy yields (unused emailed links), WAL history from before this release ages
  out with the Litestream retention, SMTP certificate verification (relay must present a
  publicly valid cert; private-CA relays unsupported for now).
- `c:\Users\localuser\dev\evertold\docs\ops\BACKUPS.md`: wherever `unsubscribe_secret` is listed
  as a data-volume file, add `link_secret` with the loss consequence (queued link mails
  suppressed; nothing else).
- `c:\Users\localuser\dev\evertold\docs\BACKLOG.md`: move #30 and #31 to Closed with mechanism
  and files (match the existing Closed-section style). Do not touch "Next issue number".

## Tests
Shared fixtures: `db_session`, `client` (`backend/tests/conftest.py`), `factories.make_person`;
mailbox fixture as used in `tests/test_mail_worker.py`. Data dir is per-test, so the link secret
is minted fresh per test.

| Test name (file) | Setup | Expected |
|---|---|---|
| `test_smtp_starttls_uses_verifying_context` (test_mail_transport.py) | fake SMTP records `starttls(context=)` | context is `ssl.SSLContext`, `verify_mode == CERT_REQUIRED`, `check_hostname is True` |
| `test_smtp_ssl_uses_verifying_context` (test_mail_transport.py) | fake `SMTP_SSL` records kwargs | same assertions on `context` kwarg |
| `test_derive_link_token_is_stable_and_shaped` (test_links.py) | same id twice; two ids | equal for same id, differ across ids, length 43, urlsafe alphabet |
| `test_emailable_issue_hash_matches_derivation` (test_links.py) | `issue_link(..., emailable=True)` | `hash_token(derive_link_token(token.id)) == token.token_hash`; `issued.url` ends with derived token |
| `test_deliverable_link_url_happy` (test_links.py) | emailable reset link | returns `/reset-password#<raw>`; that raw redeems via `/api/auth/reset` |
| `test_deliverable_link_url_none_cases` (test_links.py, parametrize) | id None / unknown id / used / expired / re-issued (old id) / non-emailable link id | `None` each |
| `test_deliverable_link_url_secret_replaced` (test_links.py) | emailable link, then overwrite `link_secret_path()` with a new value | `None`, WARNING logged without the token |
| `test_enqueue_link_delivery_refuses_non_emailable` (test_mail_producers.py) | `issue_link` default | `ValueError` |
| `test_link_job_payload_has_no_url` (test_mail_producers.py) | emailable invite + enqueue | payload keys == `{"purpose","link_token_id","journaler"}` |
| `test_worker_sends_working_link_and_suppresses_dead_one` (test_mail_worker.py) | two link jobs; second link re-issued before tick | first: mailbox message contains derived URL; second: job `sent`, no mailbox file |
| `test_scrub_link_job_urls_migration` (test_migrations.py) | `migrated_engine`; downgrade to `89987affba45`; insert a link job with `claim_url` and a digest job; upgrade head | link payload lacks `claim_url`, keeps `purpose`; digest payload unchanged |

## Verification
- `just check-fast` (lint + unit tests, both stacks) — once, after the QA handoff.
- No `just test-api-ops`: no `scripts/`, `ops/`, compose or deploy-config change.
- Smoke (intent): run the dev server with `EVERTOLD_DEV_MAILBOX=1`; `POST /api/auth/forgot`
  with the dev Steward's display name; after the email tick, observe a new JSON file in
  `Settings.dev_mailbox_dir` whose text
  contains `/reset-password#`; open that URL and set a password — succeeds. In SQLite,
  `SELECT payload FROM email_job ORDER BY updated_at DESC LIMIT 1` shows `link_token_id` and no
  `#`.
