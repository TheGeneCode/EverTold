# Architecture

System design for the v1 build. `GLOSSARY.md` terms used throughout. This document is the
reference the phase plans build against; change it deliberately, not incidentally.

## Product decisions (v1)

| Area | Decision |
|---|---|
| Form factor | Installable PWA (one web app for iPhone/iPad, Android, desktop — devices are mixed/unknown) |
| Entry input | Typed text, plus voice answers with private on-host transcription — **optional**: the Steward can switch recording and transcription off separately (both on by default), and a host that cannot run Whisper just leaves the transcriber unconfigured. Photos too: shrunk on the device before upload, with an optional caption that search finds. |
| Elder login | **Steward + claim link** — a tech-comfortable family member sets everything up; the elder taps one link/QR and their device is signed in permanently. No elder-facing passwords, ever. |
| Privacy | Standing default audience per journal + one-tap per-entry override (private / specific people) |
| Viewer interaction | Follow-up questions (attach to an entry, feed the prompt pile), plus one-tap emoji reactions — read back to the Journaler as a plain-English sentence, never a bare emoji. Free-text comments remain deferred. |
| Life facts & personalization | Structured facts about the Journaler (birth year, hometown, spouse, siblings, children) fill question templates through a pure, deterministic engine — **no LLM anywhere**. `{each sibling}` fans one template out into one question per person, previewed by name before anything is queued, and a queued question keeps its frozen text when a fact changes later. Facts are entered by the elder at `/about` or by the Steward; a Viewer may only *suggest* one. |
| Language | English only |
| Hosting | Any always-on machine with Docker Compose (a home NAS is the reference install); Cloudflare Tunnel as the documented ingress. The identical compose moves to a VPS if it ever goes public. |
| Offline | Server-authoritative sync with a client outbox + local mirror. Journaler can read + write everything offline; syncs when back online. |
| Backend | FastAPI + SQLite (WAL) + SQLAlchemy/Alembic — Python, boring, backup-friendly |
| Frontend | SvelteKit static SPA + TypeScript + Dexie (IndexedDB) + Workbox service worker |
| Data safety | Memories are sacred: soft-delete + trash only, backups + off-site copy, export always available |

Full rationale with sources: [RESEARCH.md](RESEARCH.md).

## System overview

```mermaid
flowchart LR
    subgraph Devices
        J[Journaler device\ninstalled PWA + mirror + outbox]
        V[Viewer devices\nPWA, cache + tiny outbox]
        S[Steward device\nsame app, admin screens]
    end
    subgraph NAS [Family NAS — docker-compose]
        APP[app container\nFastAPI: API + static SPA + scheduler]
        DB[(SQLite WAL\n+ FTS5)]
        BK[backup job\nLitestream/restic]
        CF[cloudflared]
    end
    J <-->|/api/sync| CF
    V <-->|/api| CF
    S <-->|/api| CF
    CF <--> APP
    APP <--> DB
    BK --> OFF[(off-site copy\nsecond volume + cloud)]
    APP -->|SMTP| MAIL[email relay\ninvites, nudges, digests]
```

One app container serves the static SPA and the JSON API; `cloudflared` provides the public
HTTPS hostname with no open ports. Everything is journal-scoped internally, so "one family
instance" is a deployment choice, not a schema constraint — multi-tenant later means adding
signup, not remodeling.

## Stack (decided — see docs/RESEARCH.md for rationale)

| Layer | Choice |
|---|---|
| Backend | Python 3.13+ (`uv`), FastAPI, Uvicorn, SQLAlchemy 2, Alembic, APScheduler |
| Database | SQLite (WAL, `synchronous=NORMAL`) + FTS5; UUIDv7 string primary keys (client-generatable offline) |
| Frontend | SvelteKit `adapter-static` SPA, TypeScript strict, Tailwind, Dexie, SvelteKit's native service worker (see "PWA shell") |
| Auth | HttpOnly cookie device sessions; argon2 for the Steward password; all link tokens stored hashed |
| Email | SMTP relay, provider-agnostic (`SMTP_*` env) |
| Deploy | docker-compose: `app` + `cloudflared` (+ backup sidecar), NAS-first, VPS-portable |
| Tests | pytest (+`-n auto` when suite grows), Vitest, Playwright (offline + mobile-viewport projects) |

The engine runs `synchronous=NORMAL`, which is Litestream's documented recommendation for
WAL deployments. WAL + NORMAL is always consistent — the database file cannot be corrupted
by it. The exposure is that a power loss or kernel panic may roll back the last few
committed transactions; an application crash cannot, since the OS still owns and flushes
those pages. That window is already bounded by Litestream's replication interval, and the
daily restic snapshot owns off-site recovery (`docs/ops/BACKUPS.md`). This does **not**
weaken the "memories are sacred" invariant: that invariant is about never *destructively
overwriting* an entry, which is enforced by soft-delete and conflict copies, not by fsync
frequency.

## Data model (v1)

```
person            id, display_name, is_steward, email?, email_verified_at?, created_at
device_session    id, person_id, token_hash, device_key_hash?, label ("Mary's iPad"), created_at, last_seen_at, revoked_at?, revoked_reason?
link_token        id, person_id, token_hash, purpose (claim|invite), grant_payload JSON,
                  expires_at, used_at?, created_by
journal           id, journaler_person_id, title, default_audience_id?, cadence
                  (off|daily|every_n_days|weekly), cadence_n?, timezone, created_at
grant             journal_id, person_id, role (viewer|steward)      -- journal-level access
audience          id, journal_id, name
audience_member   audience_id, person_id
entry             id, journal_id, title?, body TEXT (plain text, paragraphs),
                  status (draft|published), visibility (standing|private|custom),
                  occurred_precision (exact|year|range|era|unknown),
                  occurred_start?, occurred_end?, era_label?,
                  answered_prompt_id?, conflict_of_entry_id?, telling_group_id?,
                  created_at, updated_at, deleted_at?, rev
entry_share       entry_id, audience_id? XOR person_id?             -- rows only when visibility=custom
prompt            id, journal_id, author_person_id?, source (reservoir|custom|followup),
                  template_text, rendered_text, category?, parent_prompt_id? (fan-out),
                  source_fact_id? (which life_fact this fan-out child is about),
                  render_context JSON (the facts the render actually consumed),
                  about_entry_id? (follow-ups), telling_group_id? (shared questions),
                  state (template|pile|offered|answered|skipped|snoozed),
                  snooze_until?, offered_at?, position, created_at, updated_at, deleted_at?, rev
reservoir_prompt  id, text (with variables), category, era_min_age?, era_max_age?,
                  requires_facts JSON ("needs: siblings")            -- global seed data
life_fact         id, journal_id, kind (person|place|event|freeform),
                  role? (self|hometown)                              -- one live holder per journal
                  relation? (sibling|child|spouse|parent|friend|pet|other),
                  name, birth_year?, death_year?, start_year?, end_year?,
                  details JSON, status (confirmed|suggested),
                  suggested_by_person_id?                            -- set only by a Viewer's suggestion
                  created_at, updated_at, deleted_at?, rev
notification      id, person_id, kind, payload JSON, created_at, read_at?
                  -- kind="answered": payload {entry_id, prompt_id, journal_id}
email_job         id, person_id, kind, payload JSON, due_at, sent_at?, error?
sync_op           id (client op uuid), device_session_id, applied_at   -- idempotency ledger
entry_fts         FTS5 virtual table over entry title+body (+ triggers)
```

Conventions: every syncable table carries `rev` (server-incremented per write) and
`deleted_at` (soft delete → tombstone). `body` is plain text in v1 (deliberate: simplest
editor for elders, clean FTS/export; a `body_format` column can arrive with rich text later).

### Visibility resolution

A published entry is visible to person P iff P has a journal grant AND:
`visibility=standing` → P ∈ default audience; `private` → P is the Journaler (Steward does
**not** see private entries); `custom` → P ∈ any `entry_share` row (audience membership or
direct person share). Search, feeds, the sync pull, the asker's "questions I asked"
resolution, and notifications all filter through this one predicate — implement it once, test
it hard.

**Share targets are writer-only.** `EntryOut.audience_ids` / `person_ids` carry an entry's
`entry_share` rows only when the caller writes the entry's journal (`api/entry_out.py`). Every
other reader, including every Viewer on sync pull, gets `null`. A share row naming a person
whose grant was revoked is inert (this predicate requires a live grant). `set_visibility` keeps
such a row on re-save rather than rejecting it, so a re-grant restores the writer's original
choice.

**Export is the one deliberate exception**, not an omission: a Journaler or Steward's archive
carries the whole journal — private entries, drafts, and trash included — per §Export/Import
below, even though neither can read those entries through any other path this predicate
governs. That split is intentional and lives entirely in `export/scope.py::resolve`; it must
never leak into `visible_entry_filter` itself, which stays the single source of truth for
every *read* path.

**Notifications are records, never permissions.** A `notification` row is written eagerly when
an entry answers somebody's question, without checking whether they can read it; **every read
re-resolves the referenced entry through `visible_entry_filter`** and simply stops returning
rows that no longer pass. That is why there is no cleanup pass and no cache to invalidate: an
answer published privately is never announced, one whose grant is revoked stops being
announced, and one that becomes readable later starts. Anything that reads these rows
(email delivery included) must compose the predicate the same way.

**Email composition re-applies the predicate at send time.** A queued `email_job` carries ids,
never prose: `mail/context.py` re-reads the referenced rows when the worker picks the job up
and composes `visible_entry_filter` again, so an entry made private, trashed, or un-shared
between enqueue and send is silently not mailed (the job is marked sent, not dead).

**The weekly digest (`mail/digest.py`) is assembled through the same predicate, twice.** Once
by the sweep (`jobs/digest.py::run_digest_tick`) to decide whether there is anything to queue,
and again by `mail/context.py` at send time — so an entry that goes private between Sunday's
sweep and Sunday's send drops out of the mail rather than leaking. It is never sent empty, and
fires at most once per person per ISO week (a UNIQUE `dedupe_key`, not a `last_digest_at`
column) on one instance-wide clock, since `Person` has no timezone of its own.

### Question visibility

A `Prompt` carries its own `visibility` (`PromptVisibility.public` / `.private`), set once at
creation and **write-once** thereafter — see the note on `_prompt_visible_to`
(`sync/pull.py`) for why: the pull sweep relies on a public prompt staying public so it keeps
being swept and can still be withdrawn later, and an editable visibility would let a question
narrowed to private sit in other people's mirrors forever.

`sync/pull.py::_prompt_visible_to` resolves who may read a prompt, three ways and only
three: they write the journal it belongs to; they asked it themselves; or it is `public`, they
hold a grant on the journal, and — when it hangs off an entry — that entry is one they may
currently read right now (composing `visible_entry_filter` rather than restating it, so a public
follow-up never outlives the entry it names).

An answer's own visibility is a separate decision, resolved by
`journals/answer_audience.py::audience_for_answer`: an answer to a **private** question asked by
somebody other than the journal's own Journaler starts shared with that one asker alone
(`custom`, one `entry_share` row) rather than the journal's usual standing audience — everything
else (a public question, a reservoir draw, no question at all) starts `standing`, unchanged from
today. That starting audience is never locked: `SaveBar.svelte` states it in plain words on the
composer before the elder ever taps Save, with one obvious control to widen it, because the
person who wrote the memory is the one entitled to decide who keeps it (§3, §13).

### Shared questions

- One question sent to several Journalers is one prompt per journal, all sharing a
  `telling_group_id`. Each Journaler answers in their own journal.
- The answer copies the prompt's `telling_group_id` at creation and it is never patched
  afterwards, so a later edit can never move another person's entry `rev`.
- Readers find the other tellings only in their own mirror, so `visible_entry_filter` governs
  them with no new predicate: a telling that is private, trashed or out of reach is simply
  absent after the next pull.
- `also_asked_names` (who else was asked) is writer-only: it is filled in by
  `api/prompt_out.py` for the journal's own Journaler and never sent to anyone else.
- `prompts/tellings.py::require_joinable_group` admits a client-minted group id only for its own
  asker, and only once per journal.
- The Steward's path creates every prompt of the group in one transaction.
- A Journaler sees the linked tellings on their own entry only after publishing it, so they write
  their own telling without reading the others first. The question card names who else was
  asked but never links their answer.
- Linking an existing entry to a new telling is not supported, because joining a group must
  never move another person's entry `rev`.

## Attachments

Content-addressed storage under `data/attachments/`: blobs are named by the sha256 of their
own contents and sharded two levels deep. Never-delete: a row may be soft-deleted or trashed,
but the underlying file is never unlinked — a restored trashed attachment must get its file
back rather than a broken image, and `jobs/purge.py` may one day delete rows while their files
stay behind, becoming harmless orphans.

Attachments have no pull arm of their own; they ride the parent Entry's `rev` — touching the
entry is what makes an attachment change reach clients — and the offline mirror (Dexie) stores
only metadata, never the blob itself. Three body ceilings bound one memory's files:
`EVERTOLD_MAX_ATTACHMENT_BYTES` (per-file upload size), `MAX_ATTACHMENTS_PER_ENTRY` (24 files
per entry), and `EVERTOLD_ATTACHMENT_UPLOADS_PER_HOUR` (a disk-fill rate limit).

Reading an attachment's bytes composes `visible_entry_filter` — the same entry-visibility
predicate everything else uses — with one additional clause: a trashed attachment is visible
only to the Journaler who owns it, never to a shared Viewer, even while its parent entry is
still visible to them.

### Photos

A photo is re-encoded **on the device** before upload: longest side ≤3200 px, JPEG quality 0.9,
EXIF orientation applied, all metadata (including GPS) dropped — so the server stays free of
any image library and never stores a location. `width`/`height` are display-only client
metadata (they reserve layout space; the server does not verify them). The EXIF capture date is
read before re-encoding and only ever *suggested*: when the memory is undated and the photo is
more than 60 days old, the editor offers it, never applies it automatically. A caption is the
Journaler's own words about one photo; it is indexed with transcripts in
`attachment_fts(transcript, caption)`, so a caption hit counts as a body hit in both the server
search and the offline mirror search (`search/service.py::_attachment_text_pass`,
`lib/search/local.ts`).

Attachment media ship inside the export zip. For backups, restic covers the attachment files
and Litestream does not — it replicates only the database — see `docs/ops/BACKUPS.md`'s own
Attachments section for the fuller treatment.

### Transcription

Voice recordings are turned into words by a separate **pull worker**, never by the app process
(which never loads a Whisper model). The worker claims one recording under a time-limited
lease, downloads it, transcribes locally, and posts the words back; an expired lease returns the
job to the queue. The Journaler wins: the server only stores the transcript beside the
attachment and never writes `Entry.body`. Optional at three levels (Steward switches, token,
compose profile) — see [`docs/ops/TRANSCRIPTION.md`](ops/TRANSCRIPTION.md).

The same worker also runs on a Windows PC with an NVIDIA card, as a polite guest. A small windowless
parent process does the polling; the model lives in a child process that exists only while there is
work, because ending a process is the one way to give all the graphics memory back, even mid-job.
The parent checks that the PC is free (mains power, no full-screen program, a quiet card with room)
**before** it claims, because a claim spends one of the recording's attempts.

The server remembers when a worker last called (`attachments/transcriber_presence.py`, in
`app_setting`). When recordings wait and none has called for 36 hours, the Steward's voice screen
says so, one warning is logged, and Journalers stop being told the words are on their way. This
only reports: the recordings stay `pending`.

### Feature switches

Optional capabilities are gated by Steward-controlled switches in the `app_setting` key/value
table, read through `evertold.features`. All default **on**. Off hides the recorder (or stops new
work) and nothing more: a switch never hides, blocks or deletes what already exists. A future
optional feature reuses the pattern by adding a key, not a mechanism.

## Auth flows

```mermaid
sequenceDiagram
    participant St as Steward
    participant Sys as Server
    participant El as Elder's device
    St->>Sys: create person "Mary" + journal
    Sys-->>St: claim link (URL + QR, single-use, 14-day)
    St->>El: sends link via text/WhatsApp, or shows QR
    El->>Sys: opens link once
    Sys-->>El: durable device-session cookie, token marked used
    Note over El: "Hi Mary — this is your journal now."<br/>Never sees a login screen again.
```

- **Steward bootstrap:** first-run wizard on a fresh instance creates the Steward
  (password + argon2). Steward screens: people, links, devices, audiences, backups.
- **Device sessions:** long-lived sliding cookie (~13 months, renewed on use), one row per
  device, labeled, listed and revocable by the Steward. Logout exists but is buried (elder
  devices shouldn't find it accidentally). A revoked device can no longer be renamed (`rename_device`
  raises `DeviceRevokedError`).
- **One row per browser, not per sign-in:** a second cookie carries a random *device key*,
  stored only as `hash_token(...)` in `device_session.device_key_hash` and never cleared by
  logout. On a successful sign-in `auth/sessions.py::adopt_or_create_session` rotates the row
  that key already names — new token, revocation cleared, label kept — instead of minting a
  fresh one, which is what stops the Steward's device list growing by one per sign-in.
  Reuse is scoped to the same person (the shared-tablet rule) and to
  rows the *person* revoked; a Steward's deliberate "Sign this device out"
  (`revoked_reason = steward`) is never resurrected. The device key is **not** a credential:
  `auth/deps.py::resolve_current_person` never reads it, and it only names which row a login
  that has already proved a password should reuse.
- **Viewer invites:** claim link + `grant_payload` (role, journal, audiences). On first
  open: "You're in — you're viewing Mary's journal." Optional email capture afterwards,
  never required.
- **Boot-gate redirection for email links:** signed-out arrivals on any path outside a small
  public-paths allowlist (`/join`, `/unsubscribe`, `/needs-link`, `/login`, `/setup`) redirect
  to `/needs-link` rather than `/login` — a password screen is the wrong thing to show an elder
  who opened an email link on a device whose session expired. `/login` stays reachable for the
  Steward. Implemented in `frontend/src/lib/session.ts::decideBootRoute`.
- **Public-phase upgrades (not v1):** verified email, passkeys, rate-limited signup, ToS.

## Sync protocol (custom outbox — see RESEARCH §3 for why not a sync engine)

- **Pull:** `POST /api/sync/pull {cursor, limit}` → all rows (in P's visibility) with
  `rev > cursor`, including tombstones, + `new_cursor` and `has_more`. Journaler devices
  mirror their whole journal (entries, prompts, facts, audiences); Viewer devices mirror every
  entry `visible_entry_filter` lets through, plus the questions they themselves asked, and
  nothing else. (An earlier plan proposed mirroring only feed metadata with entry bodies
  fetched on open; that was dropped when the feed landed, because a second read path on open
  would re-derive the visibility predicate outside the one place it lives.) Each entity kind is
  fetched with its own `rev`-ordered, `limit`-bounded query and the results are **tagged,
  merged, and re-sorted by `rev`** before trimming to `limit` — one query per table rather
  than one query total, but still exactly one merge pass, so the cursor can never skew
  between kinds and skip a row (entries, prompts, facts and reactions all merge this way).
  Tombstone lists are **split per entity**
  (`entry_tombstones`, `prompt_tombstones`, …) rather than one tagged list — a plain
  iteration on each side of the client's mirror-apply pass, not a filter.
  A **tombstone means "drop this id from your mirror"** — i.e. it is a *hard delete on the
  client*, so it is issued only when the row has left this caller's visibility. For entries
  the partition is `visible_entry_filter` and nothing else; in particular the **Journaler's
  own trash is not tombstoned**: it arrives as an ordinary entry carrying `deleted_at`,
  because the 30-day restore window only exists if the trash reaches the device. A Viewer,
  for whom that same trashed row *is* now invisible, does get the tombstone. Prompts pull
  **Journaler-or-author**: a Journaler mirrors every prompt in journals they write, and
  anybody else mirrors exactly the questions they themselves asked — never the pile, its
  ordering, or what was skipped, and never a question somebody else asked. So their only
  tombstone case is still retirement — including the owning Journaler's, since prompts carry
  no client-visible trash view. A tombstone carries `{id, rev}` and never any content.
- **Push:** `POST /api/sync/push {ops: [{op_id, entity, action, entity_id, payload, base_rev}]}`.
  Each op is applied in its own transaction (one permanently-invalid op must not roll back its
  neighbours); `op_id` recorded in `sync_op` → replays are no-ops (safe retry forever).
  Responses per-op: `applied | duplicate | conflict | rejected`. `rejected` covers an op that
  can never succeed (entry in the trash, journal not the caller's, unreadable payload, or an
  action illegal for that entity — e.g. a `prompt` op with `publish`); without it such an op
  would sit at the head of the outbox retrying forever and block every write queued behind it.
  The client drops a `rejected` op silently — the server row is already right. `entity_id` is
  client-minted (UUIDv7) for every action including `create`, so an offline row keeps one
  identity from the first keystroke. Prompt actions (`skip`, `snooze`, `reorder`, `answer`,
  `retire`, plus the shared `create`) dispatch to `prompts.service`, same idempotency and
  rejection rules as entries. Answering a prompt is normally implicit: an entry `create` op
  may carry `answered_prompt_id`, and the server flips that prompt to `answered` in the same
  transaction as the entry (D7) — no separate op to lose. The explicit `answer` verb stays
  available for belt-and-braces replay.
- **Conflict rule:** `base_rev` mismatch on an entry-body update → server keeps the winner
  (latest applied, completely untouched), stores the loser as a **conflict copy**
  (`conflict_of_entry_id`, `private` + `draft`) for the **Journaler** to resolve. Not the
  Steward: `visible_entry_filter` has no steward branch, so a Steward can never read a private
  entry, and a half-finished conflicting draft is exactly the thing that must not leak.
  Nothing is ever destructively merged. Single-writer reality makes this rare; the rule exists
  so it's boring when it happens.
- **Offline capability matrix (v1):** Journaler — read everything, write/edit entries,
  answer/skip prompts, edit life facts: all offline. Viewer — read cached entries, compose
  follow-up questions and custom prompts: queued in outbox. Steward admin actions:
  online-only.
- **Client storage:** Dexie tables mirroring the schema + `outbox`; `navigator.storage.persist()`
  requested at install; mirror is disposable and fully rebuildable from `/sync/pull {cursor: 0}`.
- **Client engine** (`#lib/sync/engine.ts`): one cycle = drain the outbox with `/sync/push`,
  then pull pages until `has_more` is false. **Push before pull**, so a just-written entry comes
  back authoritative in the same cycle instead of being outshone by a stale pulled copy. The
  cycle is **single-flight** — a trigger arriving mid-run joins the in-flight run rather than
  starting a second one, because reconnect + tab focus + a save can all fire in one tick and
  three concurrent pushes is how one memory becomes three. Triggers are `online`,
  `visibilitychange`, and every write. Backoff is exponential 1s→60s on the **engine**, not
  per-op (a network failure means the network is down, so retrying op 2 sooner than op 1 buys
  nothing), and is cleared on any success and on `online`.
- **Reads are mirror-only** — never "mirror, then network on miss". Every journaler *and*
  viewer screen renders from the mirror through `#lib/sync/entries.ts` and writes optimistically
  to the mirror + outbox, which is what makes offline the same code path rather than a degraded
  mode. The Viewer's family feed is a consequence of this rule, not an exception to it: it is a
  Dexie query over `listAllMirrorEntries` composed by `#lib/viewer/feed.ts`, deliberately **not**
  a `/feed` endpoint, which would be a second read path re-deriving `visible_entry_filter`. Only
  the boot gate may `wipeMirror`, and only on an *awaited* signed-out/401 answer.
- **Journals are the one cached entity that does not sync.** They carry no `rev` and never
  travel through `pull`, so `#lib/sync/journals.ts` is cache-first with a background refresh from
  `GET /api/journals`: the shell names whose journal a tab points at on an offline boot, and
  corrects it when there is a connection. That refresh **replaces** the cache rather than
  merging into it — with no tombstone stream, an upsert-only cache would keep naming a journal
  whose grant a Steward has revoked until the next sign-out.
- **Viewer read state is per device and is one number.** `viewer_seen_rev` in `meta` is a
  watermark over the global `rev` counter — "everything at or below this has been seen" — so
  "what is new" needs no server round trip and no per-entry set. It deliberately survives
  `wipeMirror`, which would otherwise re-announce months of family writing as new after a
  re-pull.
- **UI truth-telling:** subtle state chip — "Saved on this device · will be safe when online" →
  "Safe ✓" — meaning the write reached the server, not that the entry is visible to family (that
  is `publish.confirmShared`/`makeShared`, a separate audience decision). Never a blocking error
  for being offline.

### Reach changes

Some changes alter what a person may read without moving any row's `rev` (a Grant revoked, an
`AudienceMember` or default-audience change).

- Those changes stamp `person.resync_rev`. A client that opts in with `resync_ok` and whose cursor
  predates the marker gets an empty `resync: true` page and restarts from cursor 0, echoing the
  last `resync_rev` it saw as `resync_seen` so the restart sweep is not resynced again. The engine
  restarts at most once per drain (`engine.ts::drainPull`).
- Every pull carries `journal_ids` (all journals the caller can reach). The client prunes mirror
  rows from journals that left it (`#lib/sync/reach.ts::pruneUnreachable`, inside `applyPull`'s
  transaction), except rows with a pending outbox op (an unsynced draft is never lost; its push is
  refused with the usual kind copy) and the person's own asks. The server cannot tombstone those
  rows itself without leaking ids from a journal the person no longer has a relationship with.
- Entries are **not** re-stamped on an audience change: that would be a rev-storm of hundreds of
  entries per edit, and an unreachable journal plus `base_rev` conflict copies already protect the
  data.

## PWA shell

**Workbox via `vite-plugin-pwa` was dropped** in favour of SvelteKit's built-in service worker
(`frontend/src/service-worker.ts`). `$app/manifest` already supplies the exact precache
manifest (`immutable`, `assets`; base-relative paths, mapped to root-relative URLs), `$app/env`
supplies `version`, and SvelteKit registers the file automatically, so the
plugin's remaining value was manifest generation — a thirty-line JSON file we want to control
anyway. The project is also on Vite 8, ahead of where the plugin's docs sit.

- **Two caching rules, and no more.** Content-hashed build output plus the SPA shell are
  precached under a version-scoped cache name and served cache-first (staleness is impossible).
  `/api/*` is **network-first with no cache fallback**: the Dexie mirror is the offline data
  store, and a cached copy of API responses would be a second source of truth the sync protocol
  knows nothing about — it could serve a Journaler an entry the server had already tombstoned.
  A failed `/api` fetch surfaces as `ApiError(status 0)`, which the engine and the boot gate
  already read as "offline".
- **`'/'` is precached by hand.** Nothing is prerendered (SPA with `fallback: index.html`), so
  the shell appears in neither `build` nor `files`, and the offline navigation fallback needs it.
- **Updates land between sessions.** The new worker never calls `skipWaiting()` itself; the page
  (`#lib/pwa/update.ts`) tells it to activate only once the **outbox is empty** and the page is
  **hidden**. Claiming a client can reload it, and UX-PRINCIPLES §11 forbids anything that
  interrupts writing — so there is no update prompt either.
- **`navigator.storage.persist()`** is requested best-effort at boot and never surfaced. The
  mirror is disposable (it re-pulls from cursor 0); the **outbox is not**, and iOS evicting it
  would lose a memory. An installed Home-Screen app gets a far more durable storage counter,
  which is why `/admin/install` treats installation as part of onboarding.

## Prompts pipeline

```
reservoir_prompt ──(cadence job / "give me a question")──▶ personalize(life_facts)
custom prompt (Viewer/Journaler/Steward) ──▶ fan-out? ──▶ pile (custom floats above reservoir)
follow-up (Viewer, on an entry) ──────────────────────────▶ pile (linked to entry)
pile ──offered──▶ answered → Entry (answered_prompt_id) → notify asker (if entry visible to them)
     └─ skip / snooze / shuffle
```

- **Personalization** is a pure, deterministic template engine (no LLM). The grammar is frozen:

  ```
  {name}              the Journaler's own name            role='self'.name
  {birth_year}        their birth year                    role='self'.birth_year
  {hometown}          where they grew up                  role='hometown'.name
  {spouse}            their spouse's name                 relation='spouse' (first)
  {age_in(1972)}      age reached during 1972             needs birth_year
  {year_when_age(30)} the year they turned 30             needs birth_year
  {era}               "1956–1962" (en dash)               needs birth_year + era bounds
  {each sibling}      fan-out marker over a relation      one queued prompt per fact
  {each child} {each parent} {each friend} {each pet}     same, other relations
  [[ … ]]             optional clause: emitted only if every token inside resolves
  ```

  A `[[…]]` clause holding an unresolved token is dropped whole — never a blank, a
  placeholder, or a dangling comma — which is what lets era-tagged reservoir prompts opt into
  `[[ — around {era} — ]]` and still read correctly for a journal with no birth year. An
  unresolved token *outside* a clause instead marks the whole render unresolvable, and an
  unresolvable render is never queued. Only `status='confirmed'`, live facts enter a
  `FactContext`, so a Viewer's unconfirmed guess never changes what an elder is asked.
  (Note there is no `{sibling.name}`: per-instance sub-variables are deferred, and `{each
  sibling}` is the real form.)
- **The engine ships twice, on purpose.** `backend/src/evertold/prompts/{agemath,facts,
  template}.py` is the authority — it is what freezes `rendered_text` onto a queued prompt —
  and `frontend/src/lib/prompts/{agemath,facts,template}.ts` is a literal translation of it,
  so the composer's live preview works with no signal (UX-PRINCIPLES forbids an elder-facing
  screen that only half-works offline). The two are held together by one golden fixture,
  `shared/template-cases.json`, executed by **both** stacks
  (`backend/tests/test_template_conformance.py` and
  `frontend/src/lib/prompts/template.conformance.test.ts`). Neither stack owns the fixture:
  when the grammar changes, edit the fixture first, then make both suites pass. A missing
  fixture is a hard failure in both, never a skip.
- **Fan-out** expands `{each sibling}`-class templates into one pile prompt per matching
  life fact, with a preview before queueing. `POST …/prompts/preview` plans it and writes
  nothing (safe on every keystroke); `POST …/prompts/fanout` queues a hidden `template`
  parent plus one `pile` child per member, **all in one transaction** — a half-queued
  fan-out is a pile nobody could repair. Each child freezes its `rendered_text` and records
  its `source_fact_id`, which is what makes "a sibling added later appears in later fan-outs
  and nowhere else" true by construction rather than by a re-render rule.
  Both routes exist twice — Journaler (`/api/journals/…`) and Steward (`/api/admin/journals/…`)
  — and both are **online-only by design**: a fan-out expands against the collection as it
  stands now, so an outbox replay would queue against a collection nobody previewed.
  A template that turns out not to be a fan-out falls through to an ordinary single compose,
  so the composer calls one endpoint whatever was typed.
- **Cadence** (APScheduler, journal timezone): surfaces the next prompt as "Today's
  question" and **enqueues** the optional nudge email (the email worker's own tick sends it,
  and the job's `dedupe_key` is the prompt id, so one question is nudged at most once).
  On-demand "give me a question" always works.
- **Database maintenance** shares the same `BackgroundScheduler` as cadence, email, and the
  digest sweep: `jobs/maintenance.py::run_optimize_tick` runs `PRAGMA optimize` once a day
  (`EVERTOLD_DB_OPTIMIZE_TICK_HOURS`) to keep SQLite's query-planner statistics current as a
  journal grows, pairing with the `PRAGMA optimize=0x10002` that `db.py` runs on every new
  pooled connection.
- **Where each half runs.** Drawing from the reservoir is **server-only** — the rotation is a
  server decision and no client holds a reservoir — while the resulting `prompt` rows sync to
  the **Journaler** like entries do, so their pile, their composer, and answering a question
  all work offline. A Steward curating someone else's pile goes through `/api/admin/...`
  instead, because the sync push path is journaler-only.

## Search

`GET /api/search?q=` — one endpoint every signed-in person calls with the same meaning, on
its own router because it is neither Journaler-only nor Viewer-only. Two candidate passes run
first and produce **ids only**: FTS5 (porter stemming) over title+body ranked by
`bm25(entry_fts, 10.0, 1.0)`, so a title match outweighs a body mention; plus a literal
case-insensitive pass seeded from `life_fact.name`, because stemming is unreliable on exactly
the thing families search for most. Past `LITERAL_BODY_SCAN_MAX_ENTRIES` (5,000 rows in
`entry`) the literal pass still scans every title but reads only the bodies FTS already
returned. The one match it gives up is a body-only fragment from the middle of a word.
`backend/tests/test_large_journal_perf.py` measures both sides of that gate. A single `visible_entry_filter` query then decides which
of those ids become results, so a pass written later cannot leak by forgetting to check.
Drafts are kept (their writer is who is hunting for them); **trash is withheld from
everybody, the Journaler included** — offering back a memory somebody put away is the app
second-guessing them, and the trash screen is where it belongs. Results are grouped per
journal, capped at `MAX_HITS = 50` with a `truncated` flag rather than pagination, and
highlights ship as half-open `[start, end)` integer offsets — never HTML, so the client never
renders a family member's own prose through `{@html}`. Those offsets are **UTF-16 code
units**, not Python code points: the only thing that ever consumes them is a JavaScript
`slice`, and the device-side highlighter cannot count any other way, so `_build_hit` converts
before serialising (`highlight.to_utf16`). `GET /api/search` returns 200 with
empty groups for a blank or punctuation-only query: an elder mid-keystroke is not a bad
request. Client: offline search over the Journaler's own mirror (Dexie scan is fine at family
scale), returning the same shape tagged `source: "device"` so one component renders both —
`#lib/search/` holds line-for-line ports of the highlighter and ranker (the one deliberate
duplication in the codebase, so both sources agree about where a match begins) and `runSearch`
tries the server first, falling back to the mirror on any failure but a 401.

One screen serves both shells: `#lib/components/SearchScreen.svelte`, mounted by
`(viewer)/search` and `(journaler)/find`, which differ only in where a hit leads and whether a
draft may carry a badge. The two paths differ because route groups do not change the URL, and
`/search` went to the Viewer because that shell has a search *tab* — the Journaler's tab bar
already carries four tabs plus a conditional fifth, so the writer reaches search through a
header button and the field on My Journal instead. Search runs on submit, never per keystroke.
Offsets become `<mark>` in `#lib/components/Marked.svelte`, which slices text and renders the
slices as text nodes; nothing in the search path is ever parsed as HTML. A hit links to its
reading view with `?q=` appended rather than an offset, and `#lib/components/HighlightedBody.svelte`
re-finds those words in the body that is actually on screen — right even when the story was
edited between the search and the tap — then scrolls the first match into view.

**Spoken words.** A second external-content FTS5 table, `attachment_fts(transcript)`, indexes
Recording transcripts with the same tokenizer and trigger shape. `_transcript_pass` returns
candidate entry ids only (trashed recordings excluded) and feeds the same single
`visible_entry_filter` query, so it cannot leak an unreadable entry. Transcript hits rank as body
hits; the snippet falls back to the transcript when the body has no match. Search ignores the
Steward switches: words that exist stay findable. The device search matches mirrored
`attachments[].transcript` the same way.

**Maintenance:** `evertold.search.maintenance` (`check_integrity`, `rebuild_index`) re-derives
`entry_fts` and `attachment_fts` from their content tables via FTS5's own `rebuild` command, for the moments the triggers cannot
have run — a restore from backup, or a future migration that rewrites `entry` directly. Run it
with `just rebuild-index`; the phase-12 restore drill runs it as a matter of course.

## REST list pagination

Every REST list that grows over the life of a journal is bounded: an entry list, a journal's
prompt pile, a person's asks, a person's notifications (`evertold/paging.py`). Each router
accepts `limit` (default `DEFAULT_PAGE_SIZE = 100`, capped at `MAX_PAGE_SIZE = 500`, rejected
with a 422 above the cap — FastAPI's own `Query(le=...)` validation, the same shape as
`api/search.py::MAX_QUERY_LEN`) and `offset` (`ge=0`). The envelope is
`{items, has_more, next_offset}`; `has_more` comes from a `limit + 1` fetch (`paginate()`),
never from whether the page happened to come back full — a journal holding exactly one page and
one holding forty look identical under that guess. `next_offset` is the `offset` that fetches
the next page, or `null` on the last page.

Pagination is applied **after** `visible_entry_filter` (and each list's equivalent visibility
predicate), never instead of it — no `limit`/`offset` combination can surface a row the
predicate would otherwise exclude.

`offset`, not a keyset cursor: the entry list's `order="occurred"` sort leads with a `CASE`
expression over precision, which a cursor cannot walk cleanly. `sync/pull` remains
cursor-based on `rev` and is unaffected — it is a different mechanism serving a different
contract (a device's outstanding changes, not a bounded screen).

The lists deliberately left unbounded, and why: admin people (family size — dozens, not
thousands), reactions (per entry — a handful of family members react at most once each), and a
journal's audiences and life facts (hand-created by a Steward, never machine-generated).

The frontend clients speak this envelope through one shared `Page<T>` type
(`frontend/src/lib/api/page.ts`); see that file's callers for how each screen uses `.items` and
`.has_more`.

The mirror-backed story lists (My Journal and its trash, a Viewer's journal, the family feed)
read the Dexie mirror, not these endpoints, and bound themselves the same way: a
`MirrorWindow<T>` of `{items, has_more}` from a `limit + 1` read (`frontend/src/lib/sync/mirror.ts`),
walked newest-first off a `[..., created_at, id]` compound index so the order matches the
server's. A screen widens its window ("Show older stories") and re-reads from the top rather than
following a cursor, so an entry that syncs in mid-read lands in its place.

Entry storage itself leans on the composite index `ix_entry_journal_created`
(`journal_id, created_at, id`, migration `a4f21c7b9e03`) so a paginated fetch does not scan the
whole journal. `backend/tests/test_large_journal_perf.py` is the guard on that claim.

## Export / import

- **Archive format v1** (`export/manifest.py` `ALL_MEMBERS`): `manifest.json`, `journal.md`,
  then ten `data/*.json` collections in FK-safe insert order — `journal`, `people`,
  `grants`, `audiences`, `audience_members`, `life_facts`, `entries`, `prompts`,
  `entry_shares`, `reactions`. `PRAGMA foreign_keys=ON` (`db.py:25`) makes this order
  load-bearing on import, so the writer and the reader share one list rather than two that can
  drift. `reactions.json` carries a derived `label` alongside `emoji` — the one deliberate
  exception to "no derived state in a canonical record" (`export/canonical.py::reaction_record`),
  because an archive with no software to run `describe(emoji)` must still let a family read
  "a heart ❤️" instead of a bare symbol; the importer ignores it and recomputes it on the way
  back in.
- `prompt.deleted_by_person_id` is trash metadata and is not exported.
- **One file per collection, not per record.** `data/entries.json` is a JSON array of every
  entry in scope; only `data/journal.json` is a single object, since a journal is exactly
  one row. Deterministic ordering is expressible once this way, an unpacked archive stays
  `git diff`-readable, and a family-scale journal is one small file rather than hundreds of
  tiny ones — a deliberate narrowing of this section's earlier "one canonical JSON per
  entry" wording.
- **Scope, decided in one place.** `export/scope.py::resolve()` composes the same predicates
  every other read path uses for prompts and facts — the sync pull's journaler-or-author rule
  for prompts, its journaler-only rule for facts — rather than inventing export-only
  permission logic there. A Viewer's archive is exactly what a Viewer's sync pull would
  mirror, with no second rule to keep in sync. Scopes: whole journal / date-or-era /
  entry-id selection / single entry.
- **A Viewer's archive is exactly what that Viewer can already read.** For `not is_owner`,
  `resolve()` keeps only live attachments and reactions (tombstones are owner-only, as in
  `attachments/service.py::readable_attachment`), the caller's own grant and audience
  memberships, the audiences they belong to, and entry shares naming them or one of their
  audiences. `data/people.json` keeps every key but nulls `email`, `email_verified_at` and
  `phone` (`canonical.py::person_public_record`); importers ignore those fields. An owner's
  archive is the whole sharing graph and contact details — the family's walk-away copy.
- **Entries are the one place export *does* invent its own rule, on purpose.** A Journaler
  or Steward (`rows.is_owner`) gets every entry in the journal unfiltered — private, draft,
  and trashed included — rather than the `visible_entry_filter` result `list_entries`/search/
  sync would return for that same person. The archive is the walk-away guarantee ("a family
  must be able to walk away with a complete archive"); a Steward who administers the account
  but cannot read an elder's private writing anywhere in the UI must still be able to carry it
  out for them. `manifest.json`'s `includes_drafts`/`includes_trash` are derived from what
  `resolve()` actually returned, not from `is_owner`, so a selection-scoped or empty export
  never claims content it doesn't contain.
- **Deterministic bytes.** `canonical.dump_json` sorts keys and fixes the indent so two runs
  over equal data produce equal bytes; `archive.py::write_archive` gives every zip member an
  explicit `ZipInfo` (fixed 1980-01-01 timestamp, fixed mode, fixed member order, no archive
  comment) because `ZipFile.writestr(name, data)` alone stamps the current clock into each
  local header. Two exports of unchanged data are byte-identical.
- **Import:** same zip into a fresh or existing instance; ids preserved, collisions
  resolved by `rev`/timestamp with a dry-run report first. This doubles as
  disaster-recovery and the "leave the platform" guarantee. Three rules harden it against a
  hand-edited archive: **journal binding** — `importer/binding.py` refuses the
  whole archive if any record, parent reference, or same-id local row belongs to another
  journal; **membership consent** — audience memberships are reading access, so they land only
  for people whose "restore access" box is ticked (same set as grants); **overwrite snapshot** —
  an update that changes an entry's content first stores the local version as a private draft
  conflict copy (`ImportResult.preserved_copy_ids`).
- See `plans/10 - export-import/strategy-export-import.md` for the full phase breakdown and
  the format's stack decisions.
- Print-friendly single-entry view (browser print CSS) ships early; typeset book export is
  a future feature.

## Deployment & ops

- **Deploy branch.** Installs that build from git follow `stable` (released versions,
  promoted by hand after running on `main`), and `main` is opt-in. The scheduled updater
  follows whatever branch the clone has checked out, refuses a branch that no longer exists
  upstream or whose tree predates `scripts/prod-compose-args.sh`, and stops on a detached
  HEAD.
- **Compose layering.** `docker-compose.yml` (base) → `docker-compose.prod.yml` (shared
  production overlay: hardening, litestream, backup; forces `EVERTOLD_TRUSTED_PROXY=off`) → one
  ingress overlay chosen by `EVERTOLD_INGRESS` in `.env`: `docker-compose.cloudflare.yml`
  (default), `docker-compose.tailscale.yml` or `docker-compose.proxy.yml`.
  `scripts/prod-compose-args.sh` resolves the choice into the `-f` list; `just prod-*` and the
  deploy scripts call it. These are overlays, not compose profiles, because each ingress forces
  its own trust mode and has its own required-secret guard, and a profile cannot override an
  `environment:` value or fail the config when a secret is missing. The resolver only
  *prints* arguments, never runs docker: the NAS sudoers grant elevates the docker binary
  alone, so a script from a git clone must never run under `sudo`. The restore drill and
  checkpoints deliberately use the ingress-free base + prod shape.
- Services: `app` (uvicorn, serves SPA + API, runs
  scheduler), one way in (`cloudflared` tunnel, `tailscale` Funnel sidecar, or none when your own
  proxy fronts the loopback-only app port), `litestream` (continuous replication to a
  second NAS volume), `backup` sidecar (daily restic snapshot to an off-site repository +
  the uptime dead-man's-switch ping). The app process runs as uid 10001, not root
  (`docs/ops/HARDENING.md` § The app runs unprivileged). `data/` volume holds SQLite + attachment blobs
  (`data/attachments/`, covered by restic, not Litestream — see `docs/ops/BACKUPS.md`).
- **One container serves everything.** FastAPI serves the built SPA from
  `EVERTOLD_STATIC_DIR` with an `index.html` fallback for client-side routes; `/api/*`
  always wins, so unknown API paths stay JSON 404s. The multi-stage `Dockerfile` builds
  the SPA on Node and the backend venv in a builder stage (the only stage with `git`, for
  git-sourced dependencies), then copies both into a `uv`-managed Python image. The
  entrypoint runs the gated migration, then uvicorn. Release tags (`v*`) publish this image for
  amd64 and arm64 to `ghcr.io/thegenecode/evertold` (`.github/workflows/release-image.yml`).
  Compose runs it when `EVERTOLD_IMAGE` names a version, and builds from the checkout when that
  is blank. The default image name is the local build's, so a host that builds from git can
  never be swapped onto a release by a stray pull.
- Optional `transcriber` service (compose profile `transcribe`, no ports, no data volume): the
  voice-transcription worker, `docs/ops/TRANSCRIPTION.md`.
- Default route: domain on Cloudflare DNS (~$10/yr) → tunnel hostname → app. No Cloudflare Access on
  family-facing paths: a second login on an elder's rarely touched device breaks the
  no-session-expiry rule (`docs/UX-PRINCIPLES.md` §15). Access on `/admin` only stays an
  option, because the Steward already types a password there.
- Health endpoint + uptime ping (`ops/backup/uptime-ping.sh`, an external monitor pages if it
  goes quiet); `scripts/restore-drill.sh` proves backups actually restore, run quarterly and
  after every litestream image bump — see `docs/ops/RESTORE-DRILL.md` for the drill log.
- **VPS migration runbook** (same compose + restored volume + tunnel re-point) documented,
  not improvised, for the go-public day — `docs/ops/VPS-MIGRATION.md`.

## Milestones

- **v1 is feature-complete.** The MVP loop shipped, and so did phases 9–13 (search,
  export/import, email, ops/backups, elder-UX audit). Since then: photos, voice capture and
  transcription, reactions, multi-role people, removing people, public/private questions and
  Steward password reset.
- The family loop is proven end to end by `frontend/e2e/viewer-family-loop.spec.ts`, with the
  two negative cases (an answer the asker may not see, and revoked access) in
  `frontend/e2e/viewer-no-leak.spec.ts`. Build history: [plans/complete/](../plans/complete/).
