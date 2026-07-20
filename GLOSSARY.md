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

## Journal objects

- **Journal** — one Journaler's collection of entries, prompts, life facts, and audiences.
- **Entry** — a single journal item: text body, optional title, a *memory date*, and an
  audience. Draft or published.
- **Memory date** — when the remembered event happened (distinct from when the entry was
  written). Deliberately fuzzy: exact date, a year, a year range, or an era ("childhood").
- **Trash** — soft-deleted entries, restorable for 30 days. There is no hard delete in v1.
- **Conflict copy** — when sync detects the same entry edited in two places, the losing
  version is preserved as a flagged copy instead of being overwritten.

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
  to that car?"). It enters the pile linked to the entry, and the asker is notified when
  it's answered.
- **Fan-out** — one template prompt expanding into several concrete prompts using life
  facts ("a memory of each sibling" → one prompt per sibling).
- **Personalization** — filling template variables from life facts: `{age_in(1972)}`,
  `{sibling.name}`, `{hometown}`.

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
- **Grant** — a person's access to a journal (viewer or steward level). A **grant payload**
  is the role + journal pair an invite link carries, applied at the moment the link is
  claimed rather than when it is issued.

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

- **Life facts** — structured basics about the Journaler: birth date, people (siblings,
  children, spouse…, each with names/years), places lived (with year ranges), key events.
  Powers personalization, fan-out, and future timeline views.
