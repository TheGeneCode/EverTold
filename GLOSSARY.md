# Glossary

Terms used throughout docs, plans, code, and UI copy. UI copy may soften these
(e.g. "your family" instead of "audience") but code and docs use them exactly.

## People & roles

- **Journaler** — the person (usually elderly) writing the journal. One person can journal
  and view others' journals; roles are per-journal.
- **Viewer** — a person invited to read some or all of a Journaler's entries, and to
  contribute prompts and follow-up questions.
- **Steward** — the tech-comfortable family member who runs the instance: creates accounts,
  sends claim/invite links, manages devices, fixes problems. Admin role. A Steward is
  usually also a Viewer.
- **Removed** — a person a Steward took out of the family: cannot sign in, receives no mail,
  named on no list, every grant and group membership preserved so Restore is a true undo;
  `person.removed_at`.

## Journal objects

- **Journal** — one Journaler's collection of entries, prompts, life facts, and audiences.
- **Entry** — a single journal item: text body, optional title, a *memory date*, and an
  audience. Draft or published.
- **Memory date** — when the remembered event happened (distinct from when the entry was
  written). Deliberately fuzzy: exact date, a year, a year range, or an era ("childhood").
- **Trash** — soft-deleted entries, restorable for 30 days. There is no hard delete in v1.
- **Conflict copy** — when sync detects the same entry edited in two places, the losing
  version is preserved as a flagged copy instead of being overwritten.
- **Reaction** — An emoji one family member left on one entry. A Journaler is always shown it
  as a sentence ("Jill sent a heart ❤️"), never as a bare emoji. Not a comment — this app has
  none.
- **Attachment** — a photo or voice recording on an Entry. The row is metadata only; the
  bytes are a content-addressed **Blob**. Trashing an attachment tombstones its row
  (`attachment.deleted_at`) and leaves the blob untouched — its own 30-day trash, restorable
  by the Journaler, independent of the entry's.
- **Recording** — an audio Attachment a Journaler made in the app or uploaded.
- **Photo** — an image Attachment, re-encoded on the device (≤3200 px JPEG, metadata
  dropped) before upload.
- **Caption** — the Journaler's words about one Attachment, shown under a Photo and
  searchable.
- **Transcript** — the words written down from a Recording, by the Transcriber or fixed by the
  Journaler; never written into the Entry body by the server.
- **Transcriber** — the pull worker that turns Recordings into Transcripts. It runs on the
  server or on a home PC (`docs/ops/TRANSCRIPTION.md`).
- **Feature switch** — a Steward-controlled on/off for an optional capability.
- **Blob** — the file itself: named by the sha256 of its own contents, sharded two levels deep
  under `data/attachments/`, deduplicated across rows that share the same bytes, and never
  deleted (`attachments/blobs.py`). See `docs/ARCHITECTURE.md`'s `## Attachments` section.
- **Retired** — a journal whose writer was removed: no cadence, absent from every Viewer's
  listing and feed, entries/shares/export untouched; `journal.retired_at`.

## Prompts

- **Prompt** — a question posed to the Journaler. Sources: the Reservoir, custom (written
  by a Viewer, the Journaler, or the Steward), or a Follow-up.
- **Reservoir** — the built-in library of curated prompts, categorized and era-tagged,
  used whenever the pile has no custom prompts waiting.
- **Pile** (a.k.a. queue) — the Journaler's pending prompts. Custom prompts float above
  reservoir ones.
- **Cadence** — how often a prompt is automatically offered (daily / every N days / weekly /
  on-demand only). Set per journal.
- **Follow-up question** — a Viewer's question attached to a specific entry ("What happened
  to that car?"). It enters the pile linked to the entry (`source=followup`, `about_entry_id`
  set), and the asker is notified when it's answered — provided the answer is one they may
  read.
- **Ask** — any question a Viewer authored, whether a Follow-up or free-standing
  (`source=custom` with no `about_entry_id`). "Ask" is the asker's word for it and names their
  screen and their list ("Questions you have asked"); "Prompt" is the Journaler's word for the
  same row once it reaches their pile. In code: `askQuestion`, `myAsks`, `listAsks`.
- **Withdrawn question** — an Ask its author took back before it was answered: soft-deleted
  (30-day trash), restorable by that author with Undo while still unanswered. An Ask is
  **locked** once answered: neither its wording nor its withdrawal can change. In code:
  prompt sync verbs update and withdraw, prompts/authoring.py.
- **Public question** — a question visible to everyone who holds a grant on the journal, not
  just its asker and the Journaler (`PromptVisibility.public`). Set once at asking and never
  edited afterward. Stops the family asking the same thing twice: rendered on the story it
  hangs off (or free-standing, on the Ask screen) for everyone but the person who asked it.
- **Private question** — a question visible only to its asker and the Journaler
  (`PromptVisibility.private`), the default and today's only behaviour before this feature. An
  answer to one starts shared with that asker alone, rather than the journal's usual audience.
- **Template prompt** — a prompt whose `template_text` still holds variables. A fan-out's
  parent is stored in the `template` state: it is never offered to anyone, and exists so its
  children have something to point back at.
- **Shared question** — one question sent to several Journalers at once; each answers in
  their own journal.
- **Telling** — one Journaler's answer to a shared question; the answers are linked as
  tellings of the same memory.
- **Fan-out** — one template prompt expanding into several concrete prompts using life
  facts (`{each sibling}` → one prompt per sibling). Each child freezes its own
  `rendered_text` and records the `source_fact_id` it is about, so a sibling added later
  appears in later fan-outs and never rewrites one already queued.
- **Personalization** — filling template variables from life facts: `{age_in(1972)}`,
  `{each sibling}`, `{hometown}`.
- **Enrichment clause** — a `[[ … ]]` section of a template that is emitted only when every
  variable inside it resolves, and dropped whole otherwise. It is what lets a prompt read
  correctly for a journal that knows nothing about the writer: no blanks, no placeholders,
  no dangling commas.

## Sharing

- **Audience** — a named group of Viewers within a journal ("Whole family", "My kids").
  **The UI never says "audience": it says "group".** Code, docs, and this glossary keep
  `Audience`; the Steward's screens use plain language (UX-PRINCIPLES §9). Both names refer
  to exactly the same thing — do not introduce a third.
- **Standing audience** (a.k.a. *standing default audience*) — the journal's default
  audience, stored as `journal.default_audience_id`; every published entry goes there unless
  overridden. It may be null, and a null default means **no one but the Journaler sees
  standing entries** — a real state the Groups screen warns about rather than forbids.
  Audiences are never deleted in v1: `entry_share` rows and this pointer refer to them.
- **Override** — per-entry visibility change: private, or a custom set of audiences and/or
  individual Viewers.

## Accounts & access

- **Claim link** — one-time URL/QR the Steward sends to sign a Journaler's (or Viewer's)
  device into their account. Opening it once establishes a durable device session.
- **Invite link** — a claim link that also carries a role + journal grant for a new Viewer.
- **Device session** — a long-lived, per-device login (cookie). Listed and revocable by
  the Steward. Elder devices never see a login screen again.
- **Device key** — the random value in a browser's persistent `evertold_device` cookie,
  stored server-side only as a hash. It identifies a *browser*, so one browser keeps one
  **device session** row across sign-outs. Not a credential: it proves nothing on its own.
- **Grant** — a person's access to a journal (viewer or steward level). A **grant payload**
  is the role + journal pair an invite link carries, applied at the moment the link is
  claimed rather than when it is issued.

## Notifications

- **Nudge** — the email sent when the cadence tick surfaces a fresh question for a Journaler
  to answer. One per question, ever. Opt-out per person.
- **Digest** — the weekly email summarizing new stories a Viewer may read, sent once per
  person per ISO week (never empty — if nothing new is visible to them that week, nothing
  sends). Opt-out per person.
- **Answered notice** — the email telling a Viewer that a question they asked now has a
  readable answer. Only sent if the answering entry is still visible to them at send time.
- **Asked notice** — the email telling a Journaler that a family member has asked them a
  question ("Ruth has a question for you"). One per question, ever. Only sent while the
  question is still waiting — answering, skipping, or retiring it before send time suppresses
  it; a snooze does not. Its own toggle (`notify_asked`), separate from Nudge: turning off the
  cadence robot must not silently mute a family member's question.

Note: Elder-facing copy — on screen and in every email — says "question", never "prompt"
(cross-reference **Ask** and **Prompt** in [## Prompts](#prompts) for the on-screen rule;
this confirms it holds for email too).

## Sync & offline

- **Mirror** — the local (IndexedDB) copy of everything a device's user may see; for a
  Journaler, their whole journal. Disposable cache — the server is the source of truth.
- **Outbox** — locally queued writes made while offline, replayed idempotently on reconnect.
- **Tombstone** — a sync record that tells other devices something was (soft-)deleted.
- **Cursor** — the per-device high-water mark for incremental sync pulls.
- **Rev** — a per-row revision number drawn from one server-wide counter and stamped on
  every write to a syncable row. Strictly increasing, so a device asks for "everything
  above my cursor". Not a version count: a single save consumes one rev per row it touches.

## Life facts

- **Life fact** — one structured basic about the Journaler: a person (sibling, child,
  spouse…), a place, an event, each with optional years. Stored as a `life_fact` row and
  addressed by either a **role** (`self`, `hometown` — one live holder per journal) or a
  **relation** (a collection). Powers personalization, fan-out, and future timeline views.
- **Suggestion** — a life fact proposed by a Viewer rather than recorded by the Journaler or
  Steward. It syncs and soft-deletes like any other fact but carries `status='suggested'`,
  which keeps it out of every `FactContext` until a Steward confirms it — declining is a soft
  delete into the 30-day trash, never a removal.
