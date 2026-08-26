# v2 Tier 1 — plan set (items 1–3)

The first three Tier-1 entries in `docs/FUTURE-IDEAS.md`, planned as three independent
feature folders. Each folder is a strategy index plus session-sized phase plans, and each is
shippable on its own.

## Order

| # | Folder | Feature (FUTURE-IDEAS item) | Phases | Depends on |
|---|---|---|---|---|
| 1 | `plans/journal-grants/` | **Item 2** — granting an existing person access to another journal | 2 | — |
| 2 | `plans/multi-role-people/` | **Item 1** — one person, more than one role | 4 | Item 2 (phase 1 reuses its grant listing) |
| 3 | `plans/question-waiting/` | **Item 3** — telling a Journaler a new question is waiting | 3 | — (independent; can run in parallel or first) |

`FUTURE-IDEAS.md` item 2 says item 2 is "worth doing first — it is the multi-role scenario
families hit soonest", and item 1's admin surface reads the grant list item 2 introduces. That
is the only cross-feature dependency. Item 3 touches notifications, mail and the Journaler
shell and shares no file with the other two.

Run each folder with `/implement-queue plans/<folder>`, or each phase plan with
`/implement-plan`.

## Scope decisions taken at planning time

- **Landing override is persisted on `Person`** (`person.default_surface`), not a device
  preference. A Steward has to be able to set it *for* an elder, and it must survive a new
  device — which is exactly the person who cannot fix it themselves.
- **Item 1's third scenario — "Viewer promoted to Journaler" — is out of scope.** The
  `POST /admin/people/{person_id}/journal` route that `multi-role-people` phase 3 builds is
  the mechanism that scenario needs, so it becomes a one-line follow-up rather than a
  rewrite. It stays in `FUTURE-IDEAS.md`.
- **A new `asked` email kind**, not a widening of `nudge`. Unsubscribing from the cadence
  robot must not silently mute a granddaughter.
- **A badge on the Questions tab**, not a second `NotificationBell`. The Journaler header
  already carries Search + Settings and both it and the tab bar wrap at 200% font scale
  (`docs/UX-AUDIT.md` findings #2 and #4).

## Model tiering convention (read this before implementing)

These plans are written for **Sonnet as the default implementer**. Every implementation step
carries a `**Model:**` line, and it means:

- `haiku` — purely mechanical and fully specified, with a named verifier: copy added to
  `strings.ts` / `mail/copy.py`, Jinja template pairs modelled on an existing pair,
  test bodies transcribed from the plan's own Tests table, `.env.example` / README edits.
- `sonnet` — **the default.** A well-specified single-file change or a new file modelled on a
  named existing pattern, with a test backstop.
- `opus` — judgment, or a known silent-failure surface in this codebase. In practice that
  means: anything composing `visible_entry_filter`, Alembic migrations (SQLite cannot
  `ADD COLUMN NOT NULL` without a server default, and `test_migrations.py` compares index
  names), the notification read path, the landing/shell routing rule, and any change to the
  sync mirror or outbox.

When a step is not obviously in the `haiku` or `opus` bucket, it is `sonnet`.

## End-to-end verification once all three land

```powershell
cd backend; uv run pytest -n auto
cd backend; uv run ruff check src tests
cd frontend; npm run lint; npm run check; npm run test:unit
cd frontend; npx playwright test
```

Then the manual pass that no test covers: on a phone at 200% OS font scale, sign in as a
Steward who also writes a journal, confirm the landing surface honours the picker, add a
second journal grant to an existing Viewer, ask a question as that Viewer, and confirm the
Journaler's Questions tab carries a count and the email lands in `data/dev-mail/`.
