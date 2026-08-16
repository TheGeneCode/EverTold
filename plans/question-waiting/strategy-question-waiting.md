# Strategy: Telling a Journaler a new question is waiting

## Overview

`docs/FUTURE-IDEAS.md` Tier 1 item 3. A Viewer's question goes straight into the pile and
nothing announces it. `ask_question` (`backend/src/evertold/api/viewer.py:25`) queues no mail;
the only notification kind that exists is `KIND_ANSWERED`
(`backend/src/evertold/notifications/service.py:29`), which points the other way; the
`NotificationBell` is mounted in the Viewer shell only; and the Journaler's Questions tab
carries no badge. The elder finds out by opening the tab and noticing.

That is the loop the whole Ask feature depends on — a granddaughter asks, and as far as she
can tell nothing happened.

Three phases. Phase 1 records the fact server-side and makes the notification read path handle
a notification that points at a *prompt* rather than an entry. Phase 2 adds the email, as its
own kind with its own toggle. Phase 3 puts a count on the Journaler's Questions tab. Each phase
is sized to complete in one `/implement-plan` session.

This feature shares no file with `plans/journal-grants/` or `plans/multi-role-people/` and can
run before, after, or alongside them.

Model tiering convention: see `plans/V2-TIER-1.md` — Sonnet is the default implementer.

## Stack Decisions

| Concern | Choice | Why |
|---|---|---|
| Notification target | A new `KIND_ASKED` whose payload names a **prompt**, not an entry | Every existing row points at an `Entry` and `list_for` hard-joins on `json_extract(payload, '$.entry_id')`. A question has no entry — that is the point of it. |
| Read-time visibility for the new kind | Re-resolve the prompt on every read: still live, still in a waiting state, and the recipient still writes that journal | The exact rule `notifications/service.py`'s module docstring already states — "rows are written eagerly, but every read re-resolves". A question that has since been answered, skipped or retired simply stops matching, with nothing to clean up. |
| The badge's source | The **client mirror**, not the notification list | `/notifications` is online-only by design ("a cached bell would be a cached permission decision"). The Questions tab must be honest with no signal, and the pile is already mirrored with `author_person_id`. The count is derived, so it clears itself the moment the elder answers or skips — no read-state, nothing to mark. |
| Badge, not a second bell | A count on the existing `tab-questions` | The Journaler header already carries Search + Settings and both it and the tab bar wrap at 200% font scale (`docs/UX-AUDIT.md` findings #2 and #4). The badge's destination *is* the pile, so the badge and the tab teach the same thing (§8, §19). |
| Email | A fourth kind, `asked`, with its own `person.notify_asked` toggle | Widening `nudge` would mean unsubscribing from the cadence robot silently mutes a granddaughter. The two messages are not the same promise. |
| Who is notified | Only the journal's own writer, and never for their own question or a fan-out child | Mirrors `record_answer`'s guards exactly. A fan-out of six questions writing six notifications is noise the elder cannot act on six ways. |

## Architecture Overview

```
backend/
  alembic/versions/<rev>_add_person_notify_asked.py    # phase 2
  src/evertold/models/people.py                        # + notify_asked
  src/evertold/notifications/service.py                # + KIND_ASKED, record_question;
                                                       #   list_for becomes kind-aware
  src/evertold/prompts/service.py                      # compose_viewer_prompt / compose_custom
                                                       #   call record_question
  src/evertold/api/schemas.py                          # NotificationOut gains prompt fields;
                                                       #   `asked` on the four prefs schemas
  src/evertold/api/unsubscribe.py                      # + "asked" in the kind Literal
  src/evertold/mail/prefs.py                           # TOGGLE_BY_KIND["asked"]
  src/evertold/mail/render.py                          # KIND_ASKED + its three registries
  src/evertold/mail/copy.py                            # asked_subject, ASKED_BODY, ASKED_ACTION
  src/evertold/mail/links.py                           # answer_url (nudge_url delegates to it)
  src/evertold/mail/producers.py                       # enqueue_asked
  src/evertold/mail/context.py                         # _asked_context
  src/evertold/mail/templates/asked.{html,txt}.j2      # new pair
backend/tests/
  test_notifications_asked.py                          # new
  test_mail_asked.py                                   # new

frontend/src/lib/
  api/notifications.ts        # entry fields become nullable; + prompt fields
  api/prefs.ts                # + asked
  api/admin.ts                # AdminPerson.asked
  components/NotificationBell.svelte   # renders an asked row
  components/SettingsSheet.svelte      # + the asked toggle
  journaler/questionsBadge.ts          # new: the pure count
  strings.ts                           # badge + bell + toggle copy
frontend/src/routes/
  (journaler)/+layout.svelte           # the badge on tab-questions
  admin/people/[id]/+page.svelte       # + the asked checkbox
frontend/e2e/
  question-waiting.spec.ts             # new
```

## Infrastructure to Reuse

| Source | What to reuse |
|---|---|
| `backend/src/evertold/notifications/service.py:43` | `record_answer` — the guard list, the dedupe `select`, the "commits, matching every other service" contract |
| `backend/src/evertold/notifications/service.py:104` | `list_for` — the second-query-for-`Journal` idiom and why it exists |
| `backend/src/evertold/prompts/service.py:617` | `compose_viewer_prompt` — the one door for REST and sync push alike |
| `backend/src/evertold/mail/producers.py:26` | `enqueue_nudge` — `dedupe_key`, the `may_send` "optimisation, not the gate" comment |
| `backend/src/evertold/mail/context.py:67` | `_nudge_context` — the "only while the question is still on offer" suppression, which `_asked_context` copies |
| `backend/src/evertold/mail/templates/nudge.{html,txt}.j2` | The template pair to model `asked` on |
| `backend/alembic/versions/b8e2f5a71c04_add_person_notify_prefs.py` | The additive boolean-with-server-default migration |
| `frontend/src/lib/sync/prompts.ts`, `frontend/src/lib/sync/mirror.ts` | `pilePrompts`, `offeredPrompt` — the mirror reads the badge counts over |
| `frontend/src/routes/(journaler)/questions/+page.svelte` | The `ownJournalId()` + `engine.subscribe()` refresh pattern the layout copies |
| `frontend/src/lib/shell/bottomBar.ts` | Why the tab bar measures itself, and why a sixth tab is not an option |

## Phase Breakdown

| Phase | Plan file | Name | Deliverable | Depends on |
|---|---|---|---|---|
| 1 | `question-waiting-phase-01.md` | The `asked` notification | `KIND_ASKED`, `record_question`, kind-aware `list_for`, `NotificationOut` reshape, the bell renders an asked row | — |
| 2 | `question-waiting-phase-02.md` | The `asked` email | `person.notify_asked` migration, `TOGGLE_BY_KIND`, producer, templates, copy, context builder, every prefs surface | Phase 1 |
| 3 | `question-waiting-phase-03.md` | The Questions badge | Mirror-derived count on `tab-questions`, offline-correct, self-clearing | Phase 1 |

Each phase is ≤7 steps and ≤400 new lines.

## Deferred / Out of Scope

- **Web push.** `FUTURE-IDEAS.md` item 8; this feature is the notification kind push would
  later carry.
- **A `NotificationBell` in the Journaler shell.** Considered and rejected — see Stack
  Decisions. If the family later wants the detail, the rows already exist and the bell is a
  mount, not a rebuild.
- **Notifying a Journaler about a fan-out.** A fan-out is the *Steward's* deliberate act
  against a collection; six rows for one action is noise.
- **Telling the Viewer their question landed.** They already see it in `/asks`
  (`AskOut`), which is the honest surface for "asked, not yet answered".

## End-to-End Verification

```powershell
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
cd frontend; npm run lint; npm run check; npm run test:unit
cd frontend; npx playwright test e2e/question-waiting.spec.ts e2e/viewer-family-loop.spec.ts e2e/email-digest.spec.ts e2e/offline.spec.ts
```

Manual: with `EVERTOLD_DEV_MAILBOX=1`, ask a question as a Viewer, confirm a message appears in
`data/dev-mail/` addressed to the Journaler, confirm the Journaler's Questions tab shows a
count, answer the question, and confirm the count clears without any further request — then
put the device in airplane mode and confirm the count is still right on relaunch.
