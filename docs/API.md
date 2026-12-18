# REST API

Everything lives under `/api`. Requests and responses are JSON unless a section says otherwise (attachments and exports are files). This page is for people writing tools against an Evertold server or changing the backend. A family never needs it.

- [Conventions](#conventions)
- [No OpenAPI endpoint](#no-openapi-endpoint)
- [Health](#health)
- [Accounts and sessions](#accounts-and-sessions)
- [Claim links](#claim-links)
- [Steward admin](#steward-admin)
- [Journals and entries](#journals-and-entries)
- [Attachments](#attachments)
- [Sync](#sync)
- [Search](#search)
- [Export](#export)
- [Import](#import)

## Conventions

- **Auth is by cookie.** A Steward signs in with a password and gets a session cookie. Everyone else (Journalers and Viewers) redeems a single-use claim link and gets a long-lived device session. Details are under [Accounts and sessions](#accounts-and-sessions) and [Claim links](#claim-links).
- **Errors** come back with an HTTP status and a JSON body `{"detail": "..."}`. The text is kind, plain language. Validation failures use FastAPI's own `422` shape.
- **Lists are paginated** with `limit` and `offset` and an `{items, has_more, next_offset}` envelope. See [REST list pagination](ARCHITECTURE.md#rest-list-pagination).
- **Rate limits** return `429`. The limits are settings: see [Rate limits](CONFIGURATION.md#rate-limits).

## No OpenAPI endpoint

Evertold serves no Swagger UI, ReDoc or `/openapi.json`, in any mode. Those pages load assets from a CDN, and Evertold serves nothing from third parties. To get the schema, generate it from the code:

```sh
cd backend && uv run python -c "import json; from evertold.main import create_app; print(json.dumps(create_app().openapi(), indent=2))" > openapi.json
```

Open the file in any OpenAPI viewer.

## Health

`GET /api/health` reports the app version, confirms SQLite connectivity plus WAL mode, and
names the applied schema revision:

```sh
just dev-api
curl http://localhost:8000/api/health
# {"status":"ok","version":"0.1.0","database":{"connected":true,"journal_mode":"wal",
#  "schema_revision":"1312f37a0f4b"}}
```

`schema_revision` is the Alembic revision the database is on. It is `null` when the database
has never been migrated — a health signal rather than an error, so the endpoint still
returns 200.

WAL is enforced by a SQLAlchemy `connect` event listener, so every connection — the app's,
Alembic's, and the tests' — gets `journal_mode=WAL`, `foreign_keys=ON`, and a busy timeout.

## Accounts and sessions

A fresh instance has no accounts. The Steward creates their own by calling `bootstrap`,
which needs the **setup code** until the first Steward exists and answers `409` forever
after. The code is `EVERTOLD_SETUP_CODE` if set, otherwise one Evertold mints into the data
directory and prints in the log on every boot until setup is done (`docker compose logs app`).
Everyone else (Journalers and Viewers) gets in by [claim link](#claim-links)
instead — they never have a password at all.

`EVERTOLD_DEV_SEED` predates all of this. It exists only to make the API exercisable before
real sessions were available, and real bootstrap/claim flows have superseded it: **leave it
at `0`**. When enabled it creates a live Steward session for the cookie value in
`EVERTOLD_DEV_SESSION_TOKEN`, and the app refuses to boot with it on an https
(`EVERTOLD_COOKIE_SECURE=1`) deployment.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/api/auth/status` | none | `{"setup_complete": bool, "signed_in": bool}`. Never `401` — the SPA calls it before it knows anything. |
| `POST` | `/api/auth/bootstrap` | none | Create the first Steward and sign them in; body needs `setup_code`. `403` on a wrong code, `409` once a Steward exists. |
| `POST` | `/api/auth/login` | none | Steward password login. `401` on failure, `429` when rate-limited. |
| `POST` | `/api/auth/forgot` | none | Request a password-reset link by Steward name. Always `202` with the same body, whether or not the name matched — see below. `429` when rate-limited. |
| `POST` | `/api/auth/reset` | none | Redeem a reset link and set a new password; revokes every other live session for that Steward and signs this device in. `400` for any unusable/wrong-purpose/ineligible token, `429` when rate-limited. |
| `POST` | `/api/auth/logout` | session | Revoke this device session and clear the cookie → `204`. |
| `GET` | `/api/auth/me` | session | The signed-in person. |
| `PATCH` | `/api/auth/me` | session | Self-edit contact details (`email`, `phone`); only fields you send change, and an explicit `null` clears one. |
| `GET` | `/api/auth/help-contact` | session | `{"steward_name", "phone"}` for the "Need help? Call ⟨Steward⟩" footer. Signed-in, **not** Steward-only — the Journaler who sees the footer has no admin scope. |

```sh
curl -i -X POST http://localhost:8000/api/auth/bootstrap \
  -H 'content-type: application/json' \
  -d '{"display_name":"Sam","password":"correct-horse-battery","setup_code":"ABCD-EFGH-JKMN"}'
```

Passwords are at least 12 characters and stored as argon2 hashes; session, claim, and
invite tokens are high-entropy random values stored as sha256 — the two are deliberately
different and must not be merged. A wrong password and an unknown name return the same
message, so there is no way to enumerate which Steward names are real.

The session cookie is `HttpOnly; SameSite=Lax; Secure; Path=/`, which is the whole CSRF
story for v1. Expiry is computed, not stored: a session is live while
`last_seen_at + window > now`, and the window is short for a Steward and ~13 months for
everyone else, because an elder device must never be shown a login screen.

**Password reset** is self-service by email: `/forgot-password` takes a display name and,
if it matches a live Steward who has an email on file and mail is configured, queues a
reset link — but the response is identical either way (`202`, same body), so no caller,
including one who typed a real Steward's name, learns from it whether that name matched,
whether the match has an email on file, or whether mail is configured. Opening the link
lands on `/reset-password`, which sets the new password, revokes every other live session
for that Steward (a reset is also the recovery path after a suspected compromise), and
signs the browser in directly. When a Steward has no email on file or the SMTP relay is
down, someone with server access can write a new hash directly, using the command in
[USER-GUIDE.md § Locked out of the Steward account](USER-GUIDE.md#locked-out-of-the-steward-account).

## Claim links

Nobody but the Steward ever types a password. Everyone else gets a **single-use link**:
the Steward creates the person, hands over the URL (copied, texted, or scanned as a QR),
and one open turns into a device session that lasts about thirteen months.

The token rides in the URL **fragment** — `https://your-host/join#<token>` — which browsers
never send to a server, so it cannot land in an access log, a proxy log, or a `Referer`
header. The page reads it from `location.hash`, POSTs it to `/api/auth/claim`, and wipes it
from the address bar.

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `POST` | `/api/auth/claim` | none | Redeem a link and sign in. `400` when unusable, `429` when rate-limited. |

Rules worth knowing:

- **Single use.** Redeeming stamps the token spent, in the same transaction that mints the
  session — a failure part-way rolls both back rather than burning someone's only link.
- **Re-issuing kills the old link.** Sending a fresh link is the recovery path for one that
  leaked or got lost, so the previous one dies at that moment instead of staying live.
- **Unknown, already-used, and expired are one answer.** The API says only "unusable" and
  names the Steward to ask; distinguishing them would let a stranger probe for real tokens.
- Links expire after `EVERTOLD_LINK_TOKEN_TTL_DAYS` (default 14).

## Steward admin

Everything under `/api/admin` requires a signed-in **Steward**. A signed-in Journaler or
Viewer gets `403` (they are already known, so there is nothing to hide); an anonymous caller
gets the usual `401`.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/admin/people` | Everyone, with role, journal, device count, newest link state. `?include_removed=true` also returns removed people |
| `POST` | `/api/admin/people/journaler` | Create a Journaler + their journal + a "Family" audience, and issue a claim link |
| `POST` | `/api/admin/people/viewer` | Create a Viewer with a grant and audience membership, and issue an invite link |
| `POST` | `/api/admin/people/{id}/journal` | Give somebody who already exists a journal of their own (`409` if they already write one), and issue a claim link |
| `GET` | `/api/admin/people/{id}/removal-impact` | What removing this person would do: their written journal (if any), entry/reader/read/device counts, and whether removal is blocked |
| `DELETE` | `/api/admin/people/{id}` | Take them out of the family — soft delete, reversible. Refuses (`409`) removing yourself or the last Steward |
| `POST` | `/api/admin/people/{id}/restore` | Put a removed person back; their journal (if any) un-retires with cadence off |
| `GET` | `/api/admin/people/{id}/links` | Link history — state only, **never** a token or URL |
| `POST` | `/api/admin/people/{id}/links` | Re-issue a link (invalidates prior unused ones) |
| `GET` | `/api/admin/people/{id}/devices` | Devices, including revoked ones |
| `DELETE` | `/api/admin/devices/{id}` | Revoke a device; idempotent |
| `GET`/`POST` | `/api/admin/journals/{id}/audiences` | List / create audiences |
| `PATCH` | `/api/admin/audiences/{id}` | Rename, and/or replace membership |
| `PUT` | `/api/admin/journals/{id}/default-audience` | Set (or clear) the standing default |
| `GET` | `/api/admin/journals/{id}` | One journal's settings, including its cadence (a Steward is not a member of any journal, so `GET /api/journals` cannot answer this) |
| `GET`/`POST` | `/api/admin/journals/{id}/prompts` | The full pile in every state / add a custom question, authored by the Steward |
| `POST` | `/api/admin/journals/{id}/prompts/preview` | What a template would queue — count and exact questions. Writes nothing |
| `POST` | `/api/admin/journals/{id}/prompts/fanout` | Queue one question per collection member (`{each sibling}`) → `201`; all of them or none |
| `PATCH` | `/api/admin/prompts/{id}` | Move a custom question to a new pile position (reservoir questions are `409`) |
| `POST` | `/api/admin/prompts/{id}/retire` | Retire a question to the 30-day trash; soft delete, idempotent |
| `PATCH` | `/api/admin/journals/{id}/cadence` | How often the journal surfaces a question, and in which timezone |
| `POST` | `/api/admin/links/qr` | Render a claim URL as an SVG QR code |

```sh
# create Grandma and get her claim link (cookie jar from the bootstrap call above)
curl -s -b jar -X POST http://localhost:8000/api/admin/people/journaler \
  -H 'content-type: application/json' -d '{"display_name":"Grandma"}'
# {"person":{...},"link":{"id":"...","purpose":"claim",
#  "url":"http://localhost:5173/join#<token>","expires_at":"..."}}
```

Under `just dev-api`, `link.url` points at :5173 (the Vite dev server, where `/join` lives),
not the API's own :8000 — see `EVERTOLD_PUBLIC_BASE_URL` above.

The claim URL is returned **once**, by the endpoint that issues it. It is never in the link
listing: a raw token exists exactly at issue time, and a Steward who loses it re-issues.
The QR endpoint therefore takes the URL in a POST body rather than a path or query
parameter — same reasoning as the fragment. Its response carries `Cache-Control: no-store`.

Audiences can be created, renamed, and re-membered, but **not deleted** in v1: entries are
shared with audiences, and a cascading delete would quietly unshare memories.

## Journals and entries

Every route below requires the `evertold_session` cookie; without it the answer is `401`.
Entry writes are **journaler-only** — a Steward administers people and links, never entry
content.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/journals` | Journals you write or have been granted |
| `POST` | `/api/journals/{journal_id}/entries` | Create an entry (always starts as a draft) → `201` |
| `GET` | `/api/journals/{journal_id}/entries` | A bounded page of visible entries; filters and paging below |
| `GET` | `/api/journals/{journal_id}/audiences` | Journaler-only: group names for the visibility picker |
| `GET` | `/api/journals/{journal_id}/readers` | Journaler-only: people (viewer grants only) who can be named on one entry |
| `GET` | `/api/entries/{entry_id}` | One entry |
| `PATCH` | `/api/entries/{entry_id}` | Edit `title`/`body`/`occurred_*`/`era_label`; only fields you send change |
| `POST` | `/api/entries/{entry_id}/publish` | Draft → published (idempotent) |
| `PUT` | `/api/entries/{entry_id}/visibility` | Set visibility, replacing all shares |
| `POST` | `/api/entries/{entry_id}/trash` | Soft-delete (idempotent) |
| `POST` | `/api/entries/{entry_id}/restore` | Restore from trash (idempotent) |
| `GET` | `/api/journals/{journal_id}/prompts/today` | Journaler-only: today's question, or `null` when none is offered |
| `POST` | `/api/journals/{journal_id}/prompts/draw` | Journaler-only: pull a question on demand; `{"shuffle": true}` asks for a different one |
| `POST` | `/api/journals/{journal_id}/prompts/preview` | Journaler-only: what a template would queue — count and exact questions. Writes nothing |
| `POST` | `/api/journals/{journal_id}/prompts/fanout` | Journaler-only: queue one question per collection member → `201`; all of them or none |

The prompt routes are **online-only by design**. Everything else about an elder's pile syncs
through the offline outbox, but a fan-out expands against their life facts as those stand
*right now* and writes N rows in one transaction — neither is a decision a client mirror can
make, and a fan-out replayed later would queue against a collection nobody previewed. So
`preview` plans without writing (safe behind a keystroke debounce) and `fanout` commits the
whole set or none of it. A template with no `{each …}` in it falls through to an ordinary
single compose with `parent: null`, so the composer calls one endpoint whatever was typed.
An empty collection or two collections in one template is a `409` with plain-language copy.

The two listing routes above are read-only and exist because the Steward's `/api/admin/...`
audience routes are privilege-gated, while the Journaler is the only person who ever sets an
entry's visibility. They answer `404` (never `403`) for a journal you do not write, and
`/readers` lists **viewer grants only** — a Steward's grant administers a journal, it does not
read it.

List filters (all optional, all combinable): `status=draft|published|trashed` (omitted means
everything except the trash), `visibility=standing|private|custom`, and `occurred_from` /
`occurred_to` as `YYYY-MM-DD`. The date bounds are inclusive and filter on **when the memory
happened**, not when it was typed, so undated entries drop out once a bound is given.

`order` picks the sort (default `occurred`): `occurred` is the memory timeline — newest-memory-first
with undated entries last — while `order=written` lists newest-*typed*-first, which is what the
Journaler's "My Journal" shows so a just-written, still-undated entry does not sink below every
dated one.

The list is paged: `limit` (1–500, default 100) and `offset` (default 0) bound the page, and
the response is an envelope rather than a bare array —

```json
{
  "items": [{ "id": "…", "body": "…", "…": "…" }],
  "has_more": true,
  "next_offset": 100
}
```

— `next_offset` is the `offset` to request for the next page, or `null` on the last page.
`has_more` is a fact the query checked (it fetches one extra row), not a guess from page
fullness, so a caller can tell "exactly one page" from "the first of many" apart. An out-of-range
`limit`/`offset` is a `422` at the door rather than a silently truncated page.

```sh
# with EVERTOLD_DEV_SEED=1 and a journal owned by the signed-in person
curl -b "evertold_session=$EVERTOLD_DEV_SESSION_TOKEN" \
  -H 'content-type: application/json' \
  -d '{"body":"the day we moved house","occurred_start":"1962-04-01"}' \
  http://localhost:8000/api/journals/YOUR_JOURNAL_ID/entries
```

Status codes follow one rule: an entry you cannot **see** is `404` (never `403`, which would
confirm it exists), one you can see but cannot **write** is `403`, and an operation blocked by
the entry's state — editing something in the trash — is `409`.

## Attachments

Photos and voice recordings on an entry. Every route requires the `evertold_session` cookie
(`401` without it); upload, caption, trash, and restore are **journaler-only** — the same
`403`/`404`/`409` rule above applies. Fetching the bytes is the one read route, and it's open
to anyone who can already see the entry (grant + share + visibility, exactly as for the entry
itself) — a stranger, a revoked Viewer, or a Viewer looking at a trashed attachment all get
`404`.

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/entries/{entry_id}/attachments` | Upload one file (`multipart/form-data`, field `file`; optional `caption`) → `201` |
| `GET` | `/api/attachments/{attachment_id}/blob` | The raw bytes, with `Range` support |
| `PUT` | `/api/attachments/{attachment_id}/caption` | Set or clear (`{"caption": null}`) the caption |
| `POST` | `/api/attachments/{attachment_id}/trash` | Soft-delete (idempotent); the file itself is never touched |
| `POST` | `/api/attachments/{attachment_id}/restore` | Restore from trash (idempotent) |

The file type is decided by sniffing its first bytes on upload, never by the declared
`Content-Type` — an allowlist of photo and audio formats (JPEG, PNG, GIF, WebP, HEIC/HEIF,
plus OGG/MP3/M4A/WAV audio), everything else is `415`. Size is capped by
`EVERTOLD_MAX_ATTACHMENT_BYTES` (enforced while the upload streams, not from a declared
length) and by `EVERTOLD_ATTACHMENT_UPLOADS_PER_HOUR`'s per-session rate limit; either ceiling
answers `413`/`429` before a byte reaches disk. A trashed attachment's file stays on disk —
only the row is tombstoned — so restoring one six months later returns the same photo, not a
broken image.

```sh
# with EVERTOLD_DEV_SEED=1 and an entry owned by the signed-in person
curl -b "evertold_session=$EVERTOLD_DEV_SESSION_TOKEN" \
  -F 'file=@grandma.jpg' -F 'caption=At the lake, 1962' \
  http://localhost:8000/api/entries/YOUR_ENTRY_ID/attachments
# {"id":"…","kind":"photo","mime":"image/jpeg","sha256":"…","size_bytes":482113,"caption":"At the lake, 1962",…}

curl -b "evertold_session=$EVERTOLD_DEV_SESSION_TOKEN" \
  http://localhost:8000/api/attachments/YOUR_ATTACHMENT_ID/blob -o grandma.jpg
```

`GET /api/entries/{entry_id}` now includes an `attachments` array (live ones only, in
display order) — a trashed attachment simply disappears from it, which is what tells a
client mirror the photo is gone; there is no separate tombstone list for attachments.

## Sync

The two routes an offline device talks to. Both need the `evertold_session` cookie (`401`
without it), and both are `POST` — the cursor and the op batch are request state, not
addressable resources, and a `GET` would be eligible for service-worker caching.

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/api/sync/pull` | Everything visible to you with `rev > cursor`, plus tombstones |
| `POST` | `/api/sync/push` | Apply a batch of queued client ops, idempotently |

**Pull** takes `{"cursor": 0, "limit": 200}` (`cursor` defaults to `0` = "send me
everything"; `limit` is 1–1000, default 200) and answers:

```json
{
  "entries": [{ "id": "…", "body": "…", "rev": 42, "…": "…" }],
  "prompts": [{ "id": "…", "state": "offered", "rev": 44, "…": "…" }],
  "facts": [{ "id": "…", "role": "self", "birth_year": 1942, "rev": 46, "…": "…" }],
  "entry_tombstones": [{ "id": "…", "rev": 43 }],
  "prompt_tombstones": [{ "id": "…", "rev": 45 }],
  "fact_tombstones": [{ "id": "…", "rev": 47 }],
  "new_cursor": 47,
  "has_more": false
}
```

Entries, prompts and facts share one global `rev` sequence, fetched and merged in rev order
so the cursor can never skew between them and skip a row. Prompts pull
**Journaler-or-author**: a Journaler mirrors every prompt in journals they write, and anybody
else mirrors exactly the questions they themselves asked — never the pile, its ordering, what
was skipped, or a question somebody else asked. That is what lets a Viewer see their own
"waiting / answered" list with no signal. Facts stay **Journaler-only** — a Viewer's `facts`
and their tombstones are always empty.
Unconfirmed life-fact suggestions arrive **live** (not as tombstones) so the Journaler can
review them; the client filters `status === 'confirmed'` before a fact personalizes a prompt,
exactly as the server does.

A **tombstone means "drop this id from your mirror"** — the row was trashed/retired *or* it
is no longer visible to you (the Journaler made an entry private). It carries an id and a
rev, never any content. Entry, prompt, and fact tombstones arrive as three separate lists
(`entry_tombstones`, `prompt_tombstones`, `fact_tombstones`) rather than one tagged list.
Keep pulling with the returned `new_cursor` while `has_more` is true; `new_cursor` never
advances past a row that the limit cut off, so no rev is ever skipped.

**Push** takes a batch of at most 200 ops:

```json
{
  "ops": [
    {
      "op_id": "0197…",
      "entity": "entry",
      "action": "create",
      "entity_id": "0197…",
      "payload": { "journal_id": "…", "body": "written on the train" },
      "base_rev": null
    }
  ]
}
```

- `entity` is `entry`, `prompt`, or `fact`.
- `action` for an `entry` op is one of `create | update | publish | trash | restore |
  set_visibility`; for a `prompt` op it's `create | skip | snooze | reorder | answer |
  retire`; for a `fact` op it's `create | update | trash | restore | confirm` (`suggest` is
  absent — only Viewers suggest, and only Journalers push, so it could never be a legal op
  here). An action illegal for the op's entity (e.g. a `prompt` op with `publish`) comes
  back `rejected`, not a 422 — it must not take the rest of the batch down with it.
- `op_id` is the **idempotency key** and is always client-minted. Every settled op is
  recorded in `sync_op` and the ledger is never purged, so replaying a push after a dropped
  response is a no-op rather than a second memory.
- `entity_id` is a client-minted UUIDv7 — required for `create` too, so a row keeps one
  identity from the first offline keystroke.
- `base_rev` matters **only** for entry `update`; `null` skips the conflict check. Publish,
  trash, restore, visibility, and every prompt verb are idempotent state-sets where a stale
  rev means nothing.
- Answering a prompt is usually implicit: an entry `create` op's payload may carry
  `answered_prompt_id`, and the server flips that prompt to `answered` in the same
  transaction as the entry — no separate op to lose. The explicit `answer` verb stays
  available for belt-and-braces replay.

Each op is applied in its own transaction and gets its own result, so one bad op never rolls
back the ops around it:

| `status` | Meaning | Client action |
|---|---|---|
| `applied` | The op ran; `entry`, `prompt`, or `fact` (matching the op's entity) is the authoritative row | Update the mirror, drop the op |
| `duplicate` | Already applied (replayed `op_id`, or the row already exists) | Drop the op |
| `conflict` | `base_rev` did not match (entry `update` only); `entry` is the untouched winner and `conflict_entry` is your text, saved as a private draft | Drop the op, surface the conflict |
| `rejected` | The op can never succeed (entry trashed, journal not yours, illegal action for the entity, unreadable payload); `detail` carries plain-language copy | Drop the op, log only — never a dialog |

`rejected` is why the outbox cannot wedge: without it, a permanently-invalid op would sit at
the head of the queue retrying forever and block every write behind it.

```sh
# with EVERTOLD_DEV_SEED=1; re-run with the returned new_cursor and all lists come back empty
curl -s -b "evertold_session=$EVERTOLD_DEV_SESSION_TOKEN" \
  -H 'content-type: application/json' \
  -d '{"cursor":0}' \
  http://localhost:8000/api/sync/pull
```

A **tombstone is a hard delete on the client** ("drop this id from your mirror"), so `pull`
issues one only when the row has genuinely left that caller's visibility. A Journaler's own
trashed entry is therefore *not* a tombstone — it comes back as an ordinary entry carrying
`deleted_at`, which is what gives the 30-day restore window something to list. The same row
does reach a Viewer as a tombstone, because for them it really is gone.

### On the client

`frontend/src/lib/sync/` holds the client half:

| Module | Role |
|---|---|
| `db.ts` / `mirror.ts` / `outbox.ts` / `ids.ts` | Dexie mirror, coalescing outbox, client UUIDv7 |
| `api.ts` | The two wire calls |
| `engine.ts` | One cycle = push, then pull until `has_more` is false. Single-flight, engine-wide 1s→60s backoff, triggered by `online`, `visibilitychange`, and every write |
| `entries.ts` | The facade every journaler screen reads and writes through — mirror-first reads, optimistic writes + a queued op |
| `session.ts` | The last server auth answer, persisted so the app boots with no network |
| `status.ts` | The save chip: `hidden \| pending \| local \| shared` |

Journaler screens never call `/api/entries` directly any more; they render from the mirror, so
offline is the same code path rather than a degraded mode. Writes are durable in the outbox
before any network call, which is why the editor has no unsaved-changes prompt: the chip reads
"Saved on this device — will be safe when online", then "Safe ✓" once the push lands — meaning
the write reached the server, not that the entry is now visible to family (that's a separate
audience decision, `publish.confirmShared`/`makeShared`). Being offline is a status, never an
error dialog.

## Search

One endpoint, for everybody:

| Method | Path | Who | Notes |
|---|---|---|---|
| `GET` | `/api/search?q=` | Any signed-in person | Everything the caller may read that matches `q`, grouped by journal |

`q` is optional and capped at 200 characters (longer is a 422). Blank, whitespace, and
punctuation-only queries return `200` with `groups: []` — an elder mid-keystroke is not a bad
request, and there is no "browse everything" mode hiding behind the search box. There is
deliberately **no `journal_id` parameter**: "every entry I'm allowed to see" crosses journals,
which is what lets a Viewer holding two grants search their whole family at once.

Two candidate passes run first — FTS5 over title+body (`bm25(entry_fts, 10.0, 1.0)`, title
weighted ten to one) and a literal pass seeded from life-fact names, since stemming is
unreliable on people's names — and both produce ids only. A single `visible_entry_filter`
query then decides which of those become results. Drafts are findable by their own writer;
**trash is withheld from everybody, the Journaler included**. Results cap at 50 with a
`truncated` flag rather than paging.

```sh
curl -s -b "evertold_session=$EVERTOLD_DEV_SESSION_TOKEN" \
  'http://localhost:8000/api/search?q=ruth'
```

```jsonc
{
  "query": "ruth",
  "source": "server",          // "device" when the client answers from its Dexie mirror
  "truncated": false,
  "groups": [
    {
      "journal_id": "…", "journal_title": "Mary's journal",
      "journaler_display_name": "Mary",
      "hits": [
        {
          "entry_id": "…", "journal_id": "…",
          "title": "The wedding", "title_marks": [],
          "snippet": { "text": "…we all went to Ruth's wedding…", "marks": [[20, 24]] },
          "matched_names": ["Ruth Ellen"],
          "status": "published",
          "occurred_precision": "year", "occurred_start": "1972-01-01",
          "occurred_end": null, "era_label": null,
          "created_at": "…"
        }
      ]
    }
  ]
}
```

Highlights are half-open `[start, end)` **integer offsets**, never HTML — the client slices
and wraps in `<mark>` itself, so a family member's own prose is never rendered through
`{@html}`. They are counted in **UTF-16 code units**, the unit `String.prototype.slice`
consumes, so a body containing an emoji highlights the same word on the device as on the
server. The `occurred_*` quartet ships raw for the same kind of reason: the fuzzy memory
date ("around 1972") is authored copy and lives in `frontend/src/lib/strings.ts`. Hits carry
no `body`; a result list is not a reading view.

Offline, the same shape comes from `frontend/src/lib/search/` — TypeScript ports of the
highlighter and ranker over the Dexie mirror, tagged `source: "device"`. `runSearch()` asks
the server first and falls back to the mirror on any failure except a 401; device results may
be stale, because revoking a grant changes no entry's `rev`, and `source` is what says so.

Both shells render the same screen. A Viewer gets a **Search** tab (`/search`); a Journaler
gets a **Search** button in the header and a "Look for a story" field on My Journal, both
landing on `/find` — the tab bar is already full, and a sixth tab would reflow the moment a
grant appears. Searching happens when the form is submitted, not while somebody is typing.
Tapping a result opens the reading view with `?q=` on the URL, which marks the same words in
the story itself and scrolls the first one into view; a query that no longer matches leaves
the page where it opened rather than jumping.

## Export

Two endpoints, for everybody — any signed-in person can download an archive of what they can
see, and nothing more:

| Method | Path | Who | Notes |
|---|---|---|---|
| `GET` | `/api/journals/{journal_id}/export` | Any signed-in person | A `.zip` of that journal, optionally narrowed |
| `GET` | `/api/entries/{entry_id}/export` | Any signed-in person | A `.zip` of one memory, same format |

The Steward's own copy of this lives at `/admin/journals/{id}/export`, plus a personal one at
`/export` (linked from Settings) for the Journaler themselves, and one Print/Save-as-file pair
on every reading screen for a single memory — see [Import API](#import) and
[the print keepsake](DEVELOPMENT.md#print-keepsake) below. **A Steward exporting a journal they hold no
`Grant` on gets zero entries**, even though the manifest's `includes_drafts`/`includes_trash`
flags read `true` for them: `visible_entry_filter` has no Steward branch on purpose (drafts and
private entries stay journaler-only), so the admin export screen's "this file includes drafts
and anything in the trash" note is only a promise about those flags, not about what is actually
in `data/entries.json`. There is currently no UI path for a Steward to grant themselves reading
access to someone else's journal.

Query parameters on the journal route (all optional; **any** of them makes the archive a
`selection` rather than a whole `journal` — there is no `scope=` parameter, since a `scope`
string that disagreed with the filters would just be a fourth way to be wrong):

| Parameter | Type | Default | Description |
|---|---|---|---|
| `entry_id` | string, repeatable | — | Export only these entries. Capped at 500 per request (`400` beyond that) |
| `occurred_from` | `YYYY-MM-DD` | — | Only entries whose memory date is on or after this |
| `occurred_to` | `YYYY-MM-DD` | — | Only entries whose memory date is on or before this. Earlier than `occurred_from` is a `400` |
| `era_label` | string ≤200 chars | — | Only entries carrying this era label |

Contents are decided by the same `visible_entry_filter` every other read path uses, so an
archive can never hold an entry its downloader could not have opened on screen — proved
against the phase-2 permission oracle in `backend/tests/test_export_visibility.py`. A
Journaler gets their own drafts and trash; a Viewer gets only what was shared with them; a
Steward can reach any journal but still cannot read drafts or private entries. A journal the
caller has no relationship with answers `404`, the same as one that does not exist.

The download name is `evertold-{journaler-slug}-{YYYY-MM-DD}.zip`, where the slug is the
journaler's display name collapsed to `[a-z0-9-]` — the scrub lives in the archive builder, so
nothing a family typed can reach the `Content-Disposition` header. The response streams from a
temp file that is deleted once the body is sent, including when the client disconnects
mid-download.

```sh
curl -s -b "evertold_session=$EVERTOLD_DEV_SESSION_TOKEN" \
  'http://localhost:8000/api/journals/YOUR_JOURNAL_ID/export' -O -J
unzip -l evertold-mary-2026-08-04.zip
# manifest.json, journal.md, then data/*.json in FK-safe load order
# (journal, people, grants, audiences, audience_members, life_facts, entries, prompts,
# entry_shares, reactions)
```

## Import

Steward-only, and always a dry-run before it writes anything:

| Method | Path | Who | Notes |
|---|---|---|---|
| `POST` | `/api/admin/import/preview` | Steward | Multipart `file` upload → a plan: per-collection new/updated/identical/conflict counts, a conflicts list (each with a plain-language reason), and one row per archive person with a suggested match/action |
| `POST` | `/api/admin/import/apply` | Steward | Multipart `file` **and** a `decisions` form field (a JSON array, not a JSON body — the request is already multipart for the file) → what actually got written |

Apply always re-reads and re-plans the uploaded bytes itself rather than trusting whatever
`/preview` returned — "the diff the Steward saw is the diff that ran" is a property of the
code, not a promise about it. For each archive person the Steward chooses **map** (this is
someone already here), **create** (add them as new, unclaimed), or **skip** (drop them and
everything only they hold) — with an optional "let them read this journal again" tick that
inserts a grant only when checked, never automatically. A person matched `by_name` (same
display name, different id — the ordinary case restoring onto a fresh instance) always starts
with that tick unticked, even if they already hold an identical grant locally: there is no
signal today that distinguishes "no grant yet" from "already has one" for a name match, only
for an exact id match. Re-submitting the same archive, or re-ticking a grant someone already
holds, is a no-op rather than an error.

A conflicting `entries`/`prompts`/`life_facts` row is never overwritten: the archive's version
is kept as a `private`, `draft` **conflict copy** beside the local one (`journals/service.py`'s
`create_conflict_copy` — the same mechanism the sync engine uses for an offline write race), so
it is reachable by the Journaler alone. This means importing over a *trashed* (not truly
absent) entry never restores it into a Viewer's feed, only into the Journaler's own `/journal`
as a new draft — a genuine fresh-instance restore, where the row is truly gone rather than
merely trashed, is the only case that reproduces the archive's original sharing untouched.
