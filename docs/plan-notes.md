# Notes for future plans

## From `entry-reactions-phase-08.md` (everyone sees the reactions, done — entry-reactions is now complete, phase 8 of 8)

- **`frontend/e2e/*.spec.ts` runs against a prebuilt static bundle, not the vite dev server.**
  `playwright.config.ts`'s `webServer` serves `frontend/build` (via `EVERTOLD_STATIC_DIR`) through
  uvicorn — the production shape. Editing a `.svelte`/`.ts` source file does **not** get picked up
  by a subsequent `npx playwright test` run unless `npm run build` runs first. A stale build fails
  silently: the page loads fine and unrelated assertions (`aria-pressed`, existing markup) still
  pass, so it looks like a real product bug in the *new* behaviour rather than a stale artifact.
  Cost a long debugging detour this phase (chased a phantom "own reaction never appears, even
  after reload" bug that vanished the moment the build was refreshed). Always rebuild before
  trusting an e2e failure that only touches something just-edited.
- **A component mounted ungated, above a `{#if someAsyncField]}` gate on the same page, can render
  one tick before that field resolves.** `(viewer)/read/[id]/+page.svelte` sets `entry` and
  `personId` inside the same `.then()` callback but in sequence — `entry` first — so
  `<ReactionSentences youPersonId={personId}>` (deliberately ungated, unlike `<ReactionBar>` which
  stays behind `{#if canAsk && personId}`) briefly mounts with `personId` still `null`. It
  self-corrects via normal prop reactivity once `personId` resolves, but any future phase adding
  another ungated-but-identity-dependent component to this page should test the real route
  end-to-end (see `viewerShell.svelte.test.ts`'s two new phase-8 cases), not just the isolated
  component with the prop pre-supplied — the isolated-component tests alone would not have caught
  a regression in that resolution window.
- `reactionSentences()` (moved to `frontend/src/lib/reactions/sentences.ts`) trusts its caller to
  have already filtered `is_deleted`; it does not check the flag itself. Anyone reusing this
  function outside `entryReactions()`/`listEntryReactions()`'s existing call sites must keep
  filtering tombstoned rows before calling it, or a dead reaction can silently be worded as "You"
  and pinned first.

## From `question-waiting-phase-03.md` (Questions tab badge, done — question-waiting is now complete)

- `refreshWaiting()` in `(journaler)/+layout.svelte` (and the pre-existing, structurally
  identical `refresh()` in `questions/+page.svelte`) fires un-awaited from both `onMount` and
  every `engine.subscribe` tick, with no in-flight guard. Two overlapping calls can resolve
  out of order and let a slower, stale read clobber a newer one — confirmed by a QA
  characterization test (`journalerShell.svelte.test.ts`), left as a known, pre-existing
  pattern rather than silently patched. Any future phase that adds a third mirror-derived,
  sync-tick-refreshed UI value should either accept this same race or introduce a shared
  in-flight guard once, rather than one-off fixing only the newest call site.
- A component mocking `engine.subscribe` in a unit test must capture **every** listener, not
  just the last one: `ConflictNotice.svelte` also subscribes to `engine` from inside
  `(journaler)/+layout.svelte`, so a test that stores `onSync = listener` from a single
  `mockImplementation` callback silently captures whichever component subscribed *last* and
  the test passes without ever exercising the one under test. Fan a sync tick out to a
  collected array of listeners instead.
- `docs/UX-AUDIT.md` finding 2 (tab bar reachability at 200% font scale) was re-verified with
  the badge present and still holds — no constant needed updating, because the badge's markup
  lives inside the existing tab's own flex column and the bar's `ResizeObserver`
  (`lib/shell/bottomBar.ts`) already republishes `--bottom-bar` on any height change.

## From `multi-role-people-phase-04.md` (frontend migrated to `roles`/`journals`, multi-role-people is now complete)

- `AdminPerson.journal_id` and `.role` are **not** gone — they're the historical primary
  relationship, still read by `roleRank`'s fallback (`person.roles?.[0] ?? person.role`) and by
  `admin/people/[id]/+page.svelte`'s link-purpose check (`person.role === 'viewer' ? 'invite' :
  'claim'`). Any future phase that actually removes them needs to migrate that link-purpose
  check too — it was deliberately left alone this phase since it's orthogonal to labelling.
- `writtenJournalId(person)` / `readJournals(person)` (`frontend/src/lib/admin/people.ts`) are
  now the only correct way to ask "which journal does this person write/read" — reading
  `person.journal_id` directly is exactly the bug this phase closed (`grantableJournals` used
  to filter on it and silently dropped a Steward-who-writes' journal from every grant picker).
  New admin-surface code should call these helpers, never the primary fields, for that question.
- Four `person()` test fixtures (`people.test.ts`, `grants.test.ts`, `personPage.svelte.test.ts`,
  `audiences.test.ts`) now derive `roles: [role]` from the (possibly overridden) `role` field,
  and `grants.test.ts`/`personPage.svelte.test.ts` additionally derive `journals` from
  `role === 'journaler' && journal_id`. A fixture override that sets `role`/`journal_id` to a
  *multi*-role shape (e.g. a Steward who also writes) must pass `roles`/`journals` explicitly —
  the derivation only reconstructs the single-role case a real backend response would produce.
- `docs/FUTURE-IDEAS.md` Tier 1 items 1 and 2 are struck (both scenarios shipped). The remaining
  "Viewer promoted to Journaler" scenario is now its own smaller entry naming
  `POST /admin/people/{person_id}/journal` as the mechanism already in place.

## From `journal-grants-phase-02.md` (Steward UI for grant/revoke, done — journal-grants is now complete)

- Grant and revoke do not bump `Entry.rev` (by design, same as audience membership changes).
  A client whose sync cursor has already advanced past a newly-granted journal's entries will
  only pick them up because those entries were previously excluded from the pull query
  entirely (wrong journal, not just filtered for visibility) rather than seen-and-skipped — so
  the cursor never passed them. Don't assume a grant retroactively surfaces old content on an
  already-synced device without re-verifying this reasoning if the pull query in
  `backend/src/evertold/sync/service.py::pull` ever changes shape.
- `/feed` and `/journals/[id]` take one IndexedDB snapshot per page mount — no live-query
  reactivity. A background sync pull that lands after that snapshot never reaches the DOM on
  its own. Any e2e spec asserting mirror-backed content after a state change (grant, revoke,
  a new entry) must poll via a fresh `page.goto` (`e2e/viewer.ts::reloadUntil`), never a single
  navigation + `toBeVisible()` — the journal-switcher settling is not proof the entries pull
  has too, since they're independent async operations kicked off from the same layout mount.
- Handlers that fire a mutating request from a button/form (`addGrant`, `removeGrant`) need an
  in-handler re-entry guard (`if (granting) return;`), not just a `disabled={...}` binding on
  the markup — `disabled` only blocks a second *browser-dispatched* click/submit through that
  same element, not a second programmatic dispatch of the event, and a fast double-tap can
  still land two requests. Applies to any future per-row action button in this admin UI.

## From `journal-grants-phase-01.md` (backend grant/revoke API, done)

- `POST /admin/people/{id}/grants` returns the **full** updated `PersonGrantOut[]` (201),
  and `DELETE /admin/people/{id}/grants/{journal_id}` returns the remaining list (200, not
  204) — phase 2's frontend can re-render straight from either response, no follow-up GET.
- Omitting `audience_ids` in the POST body (`None`) defaults to the journal's standing
  audience; passing an explicit `[]` adds no membership at all. These are different wire
  states — phase 2's client helper must send `undefined`/omit the key, not `[]`, when it
  wants the standing-audience default.
- A self-grant attempt returns 409 ("They already write this journal.") — but if the
  caller also passes a foreign `audience_ids`, that 400 wins first (audience ownership is
  checked before the self-grant guard inside `grant_viewer`). Phase 2's UI shouldn't need
  to special-case this since it will only ever offer the journal's own audiences, but worth
  knowing if a generic error-toast test probes ordering.
- Repeated grants are additive/top-up, not replace: granting again with a *different*
  `audience_ids` adds to existing membership rather than swapping it. Changing which
  audiences an existing grant belongs to is explicitly out of scope for this feature —
  `/admin/audiences` is the intended path, per the strategy doc.
