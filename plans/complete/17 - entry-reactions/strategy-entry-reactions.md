# Strategy: Reactions on entries

## Overview

`docs/FUTURE-IDEAS.md` Tier 1 item 6, **reactions half only**. Comments are deliberately left in
`FUTURE-IDEAS.md` and demoted to low priority: this app is a place where a Journaler tells and a
family reads and asks, not a place for conversation back and forth. A reaction says "I read this
and it moved me" without inviting a thread, which is exactly the validation an elder gets
nothing of today — an entry is published, family read it, and as far as the writer can tell
nothing happened.

Eight phases. Phase 1 puts the record in the database. Phase 2 gives it a REST surface. Phases
3 and 4 put reactions on the sync protocol — server half then client half — so the Journaler
sees them on an offline boot and a Viewer can react in airplane mode. Phase 5 is the Viewer's
reaction bar. Phase 6 is what the Journaler actually sees, which is the point of the whole
feature. Phase 7 puts reactions in the archive. Phase 8 was added after the phase-6 manual run:
it gives the reaction bar a visible pressed state (a tap that shows nothing gets tapped again) and
puts the same sentences on the Viewer's read page, so a family member can see what everyone else
already sent and what they themselves sent.

Model tiering convention: see `plans/V2-TIER-1.md` — **Sonnet is the default implementer.**
Every step carries a `**Model:**` line and `/implement-plan` switches on it.

## The two decisions that shape everything else

**A Journaler is never shown a bare emoji.** The obvious build shows `❤️❤️🚲 · 3` on the entry
and lets the elder wonder what a bicycle means. Instead the Journaler's view of a reaction is
always a *sentence* — "Jill sent a heart ❤️ and a hug 🫂", "Jack sent a bicycle 🚲" — with the
emoji as decoration beside a name and a plain-English word, never as the message itself. That
removes the "what does this mean?" problem instead of solving it with a second screen, and it
costs the elder no navigation, which a legend page would (§7, §12). Viewers, who chose the
emoji, still get the compact strip.

**The English word is server-derived and travels on the wire.** `Reaction.label` is a property
(`describe(emoji)`), not a column — the same shape as `Entry.answered_prompt_text` and
`Prompt.author_display_name`, both of which are properties surfaced on the wire precisely so a
client that cannot recompute them can still render a sentence. Five curated names cover the
defaults (`unicodedata.name("❤")` is `HEAVY BLACK HEART`, which is correct and useless read
aloud); everything else falls back to a cleaned-up `unicodedata.name`, and an unnameable ZWJ
sequence degrades to "something" rather than to a blank.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Target | `Entry` only, real FK | Comments stay deferred, and a reaction on a *question* would need a polymorphic target (the `EntryShare` XOR-CHECK pattern) plus a second visibility rule, for a loop nobody has asked for. |
| How many per person | **Many**, one row per `(entry, person, emoji)` | A UNIQUE index over the triple, capped at `MAX_PER_PERSON = 12` live rows so one enthusiastic grandchild cannot fill an elder's screen. Tapping the same emoji again clears it. |
| Un-reacting | Soft delete, and re-reacting **restores the same row** | No hard deletes in v1, and the UNIQUE index spans tombstones — a second row for a triple that already has one is impossible, so `set_reaction` must undelete rather than insert. Restore goes through `sync.revision.restore`, whose `is not None` guard is what stops a no-op from burning a rev. |
| Who may react | Any grant-holder who can see the entry; **never the journal's own writer** | Reaching the entry is `visible_entry_filter`'s job, unchanged. The writer is refused explicitly: "Mary sent a heart" under Mary's own memory is self-congratulation, and forbidding it makes drafts and private entries unreactable by construction (nobody else can see them). |
| Free emoji, no free text | Server-side `is_emoji()` gate, ≤8 codepoints | "Any emoji you like" is the ask; an unvalidated string field is a comment box with extra steps, which is the one thing this feature is defined against. The client mirrors the rule with `\p{Extended_Pictographic}` for instant feedback; the server's check is the gate. |
| Sync shape | A fourth synced entity on the existing rev cursor | Everything else in this app that a client reads offline rides `pull`; a reaction the elder can only see with a signal is evidence of being read that disappears exactly when they most want it. |
| Outbox verb | **One action, `set`, carrying `{entry_id, emoji, on}`** | `enqueue` coalesces on `[entity+entity_id+action]` and its stated contract is "the newest payload wins — it is a complete field set, not a delta". Two verbs (`set`/`clear`) would queue *two* coalescing rows, and a tap-untap-tap would settle in the wrong order. One verb with a desired-state payload makes the coalescer correct by construction. |
| Notifications & email | **Neither** | A reaction is ambient warmth, not a queue to clear. Instead the Journaler's Home grows a "Your family has been reading" section, mirror-derived exactly like the Questions badge — right on an offline boot, self-maintaining, nothing to mark read. Emailing every heart is how a family turns email off. |
| Export | `data/reactions.json` + sentences in `journal.md` | "A family must be able to walk away with a complete archive" (CLAUDE.md). Who was moved by which memory is part of the record. |

## Architecture Overview

```
backend/
  alembic/versions/<rev>_add_reaction.py                 # phase 1
  src/evertold/reactions/__init__.py                     # phase 1 (new package)
  src/evertold/reactions/emoji.py                        # phase 1: is_emoji + describe
  src/evertold/reactions/service.py                      # phase 1: set/clear/list
  src/evertold/models/reaction.py                        # phase 1 (new)
  src/evertold/models/__init__.py                        # phase 1: export Reaction
  src/evertold/api/schemas.py                            # phase 2: ReactionIn/ReactionOut
                                                         # phase 3: SyncPullOut, SyncAction,
                                                         #          SyncOpIn.entity, SyncOpResult
  src/evertold/api/reactions.py                          # phase 2 (new router)
  src/evertold/api/__init__.py                           # phase 2: register
  src/evertold/sync/service.py                           # phase 3: pull + push
  src/evertold/api/sync.py                               # phase 3: serialize
  src/evertold/export/canonical.py                       # phase 7: reaction_record
  src/evertold/export/scope.py                           # phase 7: ScopedRows.reactions
  src/evertold/export/service.py                         # phase 7: data/reactions.json
  src/evertold/export/manifest.py                        # phase 7: MEMBERS
  src/evertold/export/markdown.py                        # phase 7: sentence lines
  src/evertold/importer/plan.py, apply.py                # phase 7
backend/tests/
  test_reactions_emoji.py, test_reactions_service.py     # phase 1
  test_reactions_api.py                                  # phase 2
  test_sync_reactions.py                                 # phase 3
  test_export_reactions.py                               # phase 7

frontend/src/lib/
  api/reactions.ts                 # phase 2: the wire type
  sync/db.ts                       # phase 4: MirrorReaction, version(6), toMirrorReaction
  sync/mirror.ts                   # phase 4: applyPull, putReaction, entry queries, wipeMirror
  sync/outbox.ts                   # phase 4: entity union
  sync/engine.ts                   # phase 4: ack reconciliation
  sync/reactions.ts                # phase 4 (new): toggleReaction + mirror reads
  reactions/emoji.ts               # phase 5 (new): client-side isEmoji
  reactions/palette.ts             # phase 5 (new): the bundled "More…" grid
  components/ReactionBar.svelte    # phase 5 (new); phase 8: visible pressed state
  reactions/sentences.ts           # phase 6 (new, as journaler/reactionSentences.ts);
                                   # phase 8 moves it here and adds second-person wording
  components/ReactionSentences.svelte  # phase 6 (new); phase 8: heading + youPersonId props
  strings.ts                       # phases 5, 6, 8
frontend/src/routes/
  (viewer)/read/[id]/+page.svelte       # phases 5, 8
  (journaler)/entries/[id]/+page.svelte # phase 6
  (journaler)/home/+page.svelte         # phase 6
frontend/e2e/
  reactions.spec.ts                # phases 6, 8
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/models/base.py:72` | `SyncMixin` — id/rev/created_at/updated_at/deleted_at, and `enum_type`'s three-flag rationale |
| `backend/src/evertold/models/misc.py:96` | `EmailJob.__table_args__` — the "index names must match the migration exactly, `test_migrations.py` compares them" pattern |
| `backend/src/evertold/sync/revision.py:56` | `soft_delete` / `restore` — and why `restore`'s `is not None` guard is load-bearing |
| `backend/src/evertold/journals/visibility.py:18` | `visible_entry_filter` — the single read boundary; reactions compose it, never restate it |
| `backend/src/evertold/journals/service.py:224` | `get_entry` — the visibility-checked fetch `set_reaction` guards with |
| `backend/src/evertold/prompts/service.py::compose_question` | The `prompt_id=` client-minted-id parameter, and "one door for REST and outbox alike" |
| `backend/src/evertold/sync/service.py:74` | `pull` — the merge-then-trim cursor rule and the "re-run the predicate over just this page" idiom |
| `backend/src/evertold/sync/service.py:407` | `_apply_prompt_op` — the shape a fourth `_apply_*_op` copies |
| `backend/src/evertold/api/viewer.py` | A grant-guarded (not journaler-guarded) router with its own docstring saying why |
| `frontend/src/lib/sync/prompts.ts:140` | `askQuestion` — optimistic mirror write, then `enqueue`, then `void engine.syncNow()` |
| `frontend/src/lib/sync/outbox.ts:67` | `enqueue`'s coalescing contract — the reason for one `set` verb |
| `frontend/src/lib/sync/mirror.ts:52` | `applyPull`'s one-transaction atomicity rule |
| `frontend/src/routes/(journaler)/+layout.svelte:60` | `refreshWaiting` + `engine.subscribe` — the mirror-derived, self-clearing count pattern |
| `frontend/src/lib/components/PromptComposer.svelte` | An elder-sized input with its own failure copy |
| `backend/src/evertold/export/canonical.py:1` | "Every record function lists its fields explicitly" |
| `backend/src/evertold/importer/plan.py:141` | The four parallel registries a new archive member must be added to |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `entry-reactions-phase-01.md` | The reaction record | `Reaction` model + migration, `is_emoji`/`describe`, `reactions/service.py` | — |
| 2 | `entry-reactions-phase-02.md` | The REST surface | `ReactionIn`/`ReactionOut`, `POST`/`GET /entries/{id}/reactions`, leak tests | 1 |
| 3 | `entry-reactions-phase-03.md` | Sync — server half | `pull` carries reactions + tombstones; `push` gains the `reaction` entity and its one `set` verb | 2 |
| 4 | `entry-reactions-phase-04.md` | Sync — client half | Dexie `version(6)`, `applyPull`, outbox entity, engine ack reconciliation, `sync/reactions.ts` | 3 |
| 5 | `entry-reactions-phase-05.md` | The Viewer reacts | `ReactionBar.svelte`: five defaults, a bundled "More…" grid, free emoji entry, on `/read/[id]` | 4 |
| 6 | `entry-reactions-phase-06.md` | What the Journaler sees | `reactionSentences.ts`, sentences on the entry page, "Your family has been reading" on Home, e2e | 5 |
| 7 | `entry-reactions-phase-07.md` | Export & import | `data/reactions.json`, `journal.md` lines, importer round-trip | 1 (runnable any time after) |
| 8 | `entry-reactions-phase-08.md` | Everyone sees the reactions | Visible pressed state on the bar; the same sentences on the Viewer's read page, with the reader's own line pinned and worded "You sent…" | 6 |

Each phase is ≤6 steps and ≤400 new lines. Phases 1–6 are strictly ordered; phase 7 only needs
phase 1 and can be run last or slotted in early; phase 8 needs phase 6 and is frontend-only, so it
and phase 7 share no file and can run in either order.

## The five defaults

`❤️` a heart · `🫂` a hug · `😊` a smile · `😮` a surprised face · `👏` applause

Five fits one row of ≥48px targets on a 375px screen without wrapping, and all five are
unambiguously warm — the ask was "very clearly positive". Anything else is one tap away behind
"More…", which opens a bundled grid plus a free-entry field; nothing is fetched from a CDN
(CLAUDE.md: no CDN assets).

## Deferred / Out of Scope

- **Comments.** Stays in `docs/FUTURE-IDEAS.md`, demoted to low priority, with the reason
  recorded there: this app is for telling, reading and asking, not for conversation.
- **Reactions on questions.** Would need a polymorphic target and a second visibility rule.
- **A reaction email or notification row.** See Stack Decisions — Home is the surface.
- **Steward moderation of a reaction.** Un-reacting is the author's own action; if a family
  ever needs a Steward to remove somebody else's, the rows are already soft-deletable and it is
  an admin route, not a rebuild.
- **Reaction counts in search or the feed.** The entry page and Home are enough evidence; a
  count on every list row is decoration that costs a mirror scan per row.

## End-to-End Verification

```powershell
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
cd frontend; npm run lint; npm run check; npm run test:unit
cd frontend; npx playwright test e2e/reactions.spec.ts e2e/viewer-family-loop.spec.ts e2e/viewer-no-leak.spec.ts e2e/offline.spec.ts
```

Manual: as a Viewer, open a shared memory, send a heart and then a bicycle from "More…";
confirm the Journaler's entry page reads "⟨name⟩ sent a heart ❤️ and a bicycle 🚲" — never a
bare emoji — and that Home says the family has been reading. Put the Journaler's device in
airplane mode and relaunch: the sentences are still there. Put the *Viewer's* device in
airplane mode, react, relaunch, reconnect: the reaction arrives exactly once. Tap the same
emoji twice offline and confirm it settles as "not reacted", not as two rows.
