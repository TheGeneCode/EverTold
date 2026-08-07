# Notes for future plans

Decisions and constraints established while implementing earlier phases. Terse by design:
one bullet per rule, with the reason. Later plans must respect these.

## From email-notifications phase 7 (elder-facing UI, boot-gate change, e2e — feature complete)

- **`decideBootRoute`'s `PUBLIC_PATHS` allowlist deliberately excludes `/setup`.** The plan
  draft that introduced it listed `/setup` alongside `/join`/`/unsubscribe`/`/needs-link`/
  `/login`, but that would let a signed-out stranger re-render the setup wizard on a
  post-bootstrap instance — exactly what `auth.spec.ts`'s "the setup screen is gone once the
  instance is set up" pins against ("never a second chance to claim the instance"). `/setup`
  is already fully owned by the earlier `!status.setup_complete` branch; by the time code
  reaches the allowlist check, setup is always already complete, so including it there is
  always wrong. **Any future edit to `PUBLIC_PATHS` should not add `/setup` back.**
- **Every signed-out arrival outside that allowlist now redirects to `/needs-link`, not
  `/login`.** `/login` stays reachable only directly or via `/needs-link`'s own "Are you the
  helper? Sign in" link — there is no client-side way to tell a Steward who forgot to sign in
  apart from an elder whose session died, so the design accepts one extra tap for the rare
  Steward case in exchange for never showing an elder a password screen (UX-PRINCIPLES §15).
  This is exactly the change `accounts-claim-links phase 5`'s note (above, "the revoke spec…
  the status code is an implementation detail that phase 11 may well change") predicted;
  `revoke.spec.ts` and `health.spec.ts` were updated accordingly. **A signed-out fresh `/`
  visit is indistinguishable from a dead-session deep link and gets the same `/needs-link`
  landing — do not special-case `/` back to `/login` without also solving that
  distinguishability problem.**
- **`SettingsSheet` is now mounted in the Viewer shell too** (`(viewer)/+layout.svelte`), not
  just the Journaler's. Its About-you/Trash/Export sections are gated behind `hasOwnJournal`
  (resolved from `readAuth(db).journal_id !== null`, same flag that already hides the nudge
  toggle) because those three link to `(journaler)`-only routes (`/about`, `/journal?view=
  trash`, `/export`) that would strand a pure Viewer. **Any new section added to
  `SettingsSheet` must decide explicitly whether it belongs inside or outside that gate** —
  the default (outside/always-shown) is only correct for things every signed-in person can
  use regardless of whether they write a journal.
- **The digest sweep's window boundary (`EVERTOLD_DIGEST_WEEKDAY`/`_HOUR`) cannot be a fixed
  early hour in any test or dev harness that also publishes new content the same run.**
  `run_digest_tick`'s window ends at that fixed weekday+hour; a fixed early hour (e.g.
  midnight) is reliably already past — so the sweep does not skip with "not yet" — but that
  also means the window's *end* precedes anything published later the same day, so it is
  silently excluded with no error. `playwright.config.ts` now computes
  `EVERTOLD_DIGEST_WEEKDAY` from the real UTC weekday at config-load time (paired with hour
  23). `POST /api/dev/run-jobs` also gained an optional `{"now": "<iso8601>"}` body override
  for the same underlying reason, dev-flag-gated like `/dev/mailbox`. **Any future harness
  that drives `run_digest_tick` synchronously needs one of these two fixes, not just "an
  hour that has already passed."**
- **The Viewer's own reading-view testid is `viewer-entry-read`, not `entry-read`** — the
  latter is the Journaler's `(journaler)/entries/[id]` reading view, a different route
  entirely (`(viewer)/read/[id]/+page.svelte`). Easy to confuse; cost real debugging time in
  this phase's own e2e spec.
- **`/read/[id]` is mirror-only (`getEntry` reads Dexie, a snapshot taken on mount, not
  reactive to a later pull)** — a cross-context spec that publishes an entry in one browser
  context and then reads it in another must use `viewer.ts::reloadUntil`, never a single
  `page.goto`, for the same reason every other mirror-backed screen in this app needs it.
- **A real, observed race between "the publish op's HTTP response returned" and "a separate
  connection's very next read sees `status='published'`"** showed up specifically under
  WebKit (`mobile-iphone` project) load in this phase's e2e spec — confirmed reproducible
  with `--repeat-each=3`, not a one-off. The fix was retrying the *producing* action (the
  digest sweep itself) inside the polling loop that waits for its result, not just re-polling
  the result — see `email-digest.spec.ts::waitForDigest`. **Any future spec that publishes
  something and then immediately expects a server-side side effect derived from it (a digest,
  a notification, a search index update) should poll by re-triggering the side effect's
  producer, not just by re-checking its output.**
- **Two pinned-not-fixed races surfaced by QA, left as documented boundary tests rather than
  fixed** (matching this file's own convention elsewhere): `/unsubscribe`'s "keep sending
  these" resubscribe button has no double-submit guard (contrast the page-mount POST, which
  the `started` flag does guard) — two rapid clicks fire two independent PATCHes, harmless
  but wasteful since the operation is idempotent. `SettingsSheet.toggleNotify` has no
  request-ordering guard — a stale, late-rejecting PATCH from an earlier click can overwrite
  `notifyError` after a newer click already succeeded, showing a false error for a
  superseded, already-successful action. **If either is ever worth fixing, the shape is the
  same as `createAutosave`'s "coalesce, don't cancel" pattern** (journaler-writing-experience
  phase 3, above) — not a fresh design.
- **`POST /api/dev/run-jobs`'s `now` override crashes on a naive (no-timezone) ISO datetime**
  instead of a clean 422 — `run_digest_tick` raises a bare `ValueError` for exactly this case
  and `dev.py` does not catch it, nor is it in `main.py`'s `_ERROR_MAP`. Dev-flag-gated
  (`EVERTOLD_DEV_MAILBOX_API=1`, never on in production) so left unfixed and pinned by a
  test; revisit only if this endpoint's surface ever grows beyond the e2e suite.

## From demo-seed phase 3 (one-command launcher — feature complete)

- **A non-ASCII character (em dash, curly quote, etc.) inside a double-quoted string in any
  `.ps1` file in this repo can break Windows PowerShell 5.1's syntax tokenizer.**
  `[System.Management.Automation.PSParser]::Tokenize` (the only syntax check available for
  PowerShell here — there is no linter) is fed via `Get-Content -Raw` with no `-Encoding`.
  Files this repo's tools write land as UTF-8 without a BOM, so a no-BOM `.ps1` file gets
  read back as the system codepage (cp1252); a UTF-8 em dash's three bytes decode under
  cp1252 into a sequence that includes a smart closing quote (U+201D), which PowerShell's
  tokenizer accepts as a string delimiter — flipping quote parity for the rest of the file
  and flagging the real final quote as unterminated. Caught only because
  `demo-seed-phase-03.md`'s own verification step ran the tokenizer; the bug is silent
  otherwise (the script still *runs* fine interactively — only the syntax-check step, and
  potentially a future CI lint, would catch it). **Any future PowerShell script in this repo
  should stick to plain ASCII in string literals**, or the file must be saved with a UTF-8
  BOM before anything tokenizes it.
- **`scripts/demo.ps1` (`just demo` / `just demo-stop`) is the one-command dev/demo
  environment**: wipes+seeds the local db, starts the API and Vite dev server each in their
  own detached PowerShell window (so `--reload`/HMR logs stay visible), waits on
  `/api/health` and the web root, opens the browser signed in as a chosen persona. PIDs live
  in `.demo/pids.json`; teardown uses `taskkill /PID $id /T /F` (the `/T` — kill the process
  tree — is required, or the uvicorn/node children under the host window survive and keep
  ports 8000/5173 open). Any future change to the demo seeder's manifest shape
  (`report.py::write_manifest`) that renames/removes a key `demo.ps1` reads (`base_url`,
  `steward.{display_name,password,login_url}`, `personas[].{key,display_name,role,
  claim_url}`, `counts`) must update the PowerShell too — there is no shared schema between
  them, only `backend/tests/test_demo_seed.py`'s manifest-shape tests on the Python side.

## From export-import phase 8 (UI, print keepsake, e2e — feature complete)

- **The phase-4 note above ("a Steward's archive contains no drafts and no trash") is now a
  user-visible product gap, confirmed end-to-end.** `/admin/journals/{id}/export`'s screen
  copy says "This file includes drafts and anything in the trash", which is only true of the
  manifest flags (`is_owner`), never of `data/entries.json`, for a Steward with no `Grant` of
  their own on that journal — the ordinary case. There is no UI path for a Steward to grant
  themselves reading access either. `e2e/export-import.spec.ts`'s first spec works around this
  by using the **Journaler's own** download for the entries the test actually needs, and only
  proves the admin screen's download mechanism fires. **If a future phase wants the admin
  export screen's copy to stop over-promising, the fix is either honest copy (say what the
  Steward will actually get) or a real feature to grant a Steward read access** — not a change
  to `visible_entry_filter`, which phase 4 already pinned deliberately.
- **`create_conflict_copy` (`journals/service.py`) is always `private`+`draft`, never visible
  to a Viewer.** This means a same-lineage reimport over a *trashed* (not truly absent) entry
  never restores it into anyone's feed but the Journaler's own `/journal` — it only ever adds a
  private draft beside the still-trashed original. The only way this phase could prove a true
  "wipe and restore" is the backend's own `test_roundtrip_content_is_byte_identical`
  (fresh-instance, no browser reachable). **Any future UI work that wants to promise "you can
  get everything back" needs to be precise about which of these two properties it means.**
- **`localPeopleOptions`/`decisionProblem` (`frontend/src/lib/admin/importPlan.ts`) restrict a
  `map` decision's target to local ids that appear as *some* archive person's own suggested
  match** (mirrors backend `resolve_id_map`'s `known_local_ids` exactly). Consequence: an
  `ambiguous` match (two local people share a name) has **no real candidate in its own
  dropdown** — its `local_person_id` is always `null` from `match_people`, so unless some
  *other* archive person's `by_id`/`by_name` match happens to expose one of those two local
  ids, the Steward cannot resolve it to either from this screen at all. Same gap the phase-7
  notes flagged for `suggested_restore_grant`; would need `PersonCandidate`/`match_people`
  changes (`importer/people.py`) to close, not a frontend fix. Left open on purpose.
- **`downloadArchive`'s `filenameFrom` (`frontend/src/lib/api/export.ts`) only parses a quoted
  `filename="..."` Content-Disposition param.** An unquoted filename or an RFC 5987
  `filename*=UTF-8''...` form silently falls back to the caller's default name — indistinguishable
  from a hostile header. Never triggers against this app's own backend (`archive_filename`
  always emits a quoted, `[a-z0-9-]`-scrubbed name), so left unhandled; revisit only if a export
  filename source ever changes shape.
- **A unit test that touches `document`/`URL.createObjectURL`/an anchor click must be named
  `*.svelte.test.ts`, not `*.test.ts`**, to route into this repo's `client`/jsdom Vitest project
  (`vite.config.ts`) — even when the file under test (`export.ts`) has no Svelte component and
  no runes. The `server`/node project provides neither `document` nor DOM globals. See
  `frontend/src/lib/api/export.svelte.test.ts`.
- **`vi.fn(async () => ...)` with no declared parameters types `.mock.calls[0]` as an empty
  tuple**, so indexing or destructuring a call's arguments fails `svelte-check` even though the
  mock is called correctly at runtime. Fix: `vi.fn<typeof fetch>(async () => ...)` (or whatever
  the real function type is) — declare the type explicitly rather than typing the params.
- **The print keepsake's markers are `data-print="entry"/"date"/"question"/"body"`**
  (`layout.css`'s `@media print` block), present unconditionally once an entry loads —
  `memoryDateSummary` never returns empty, so the date marker always renders even for an
  undated memory. Chrome/DevTools cannot preview `@media print` computed styles without
  `page.emulateMedia({ media: 'print' })` (Playwright) or the browser's own device-toolbar
  print-preview; a plain visual check in a normal tab will not show the print styles at all.
  Any future screen added to the keepsake (if ever) reuses these four attributes, not new ones.
- **`no-print` must be added to *every* button on a keepsake-eligible screen, including the
  print/save buttons themselves** — printing the button that says "Print this memory" onto the
  actual keepsake would be absurd. Both `(journaler)/+layout.svelte` and `(viewer)/+layout.svelte`
  also need it on their header row and fixed bottom tab-bar/help-footer div; a screen nested in
  either shell inherits print-safety from the shell, but its own action buttons do not.
- **Answering a Steward-composed pile question right after `claimAsJournaler` must go through
  Home (`todays-question-text`/`todays-question-answer`), not straight to `/questions`.**
  `/questions`' `listPile()` reads the mirror as a one-time snapshot per mount and going there
  immediately after claiming races the very first sync pull; Home's own load is the proven
  settled sync point (`prompt-loop.spec.ts`'s "a Steward curates the pile" spec already relies
  on this). A bare `page.goto('/questions')` right after a fresh claim is not reliable.

## From export-import phase 4 (export API + permission proof)

- **`export.build_export(...) -> BuiltArchive(path, filename)` is the entry point for any
  caller that needs the download name.** `archive_filename` needs `ScopedRows`, which
  `build_archive` never returned, and `resolve()` is the permission query — running it twice
  per export would double every read. `build_archive(...) -> Path` survives as a thin wrapper
  so phase-3 callers and tests are unchanged; **new callers should use `build_export`.**
- **A Steward's archive contains no drafts and no trash.** `visible_entry_filter` has no
  steward branch (ARCHITECTURE.md keeps drafts and private entries journaler-only), and export
  composes that predicate like every other read path. This phase's plan claimed otherwise in
  its Tests table; the test asserts the true behaviour and says so in its docstring. **Do not
  widen the predicate to make an export "complete" for a Steward.**
- **Known manifest inaccuracy, deliberately unfixed:** `includes_drafts` / `includes_trash` are
  `rows.is_owner` (phase 3's pinned contract), so they read `true` for a Steward whose archive
  holds neither. **The importer (phases 5–7) must not treat those booleans as a promise about
  the payload** — count what is in `data/entries.json` instead. If a later phase wants them
  accurate, the honest source is `journal.journaler_person_id == person_id`.
- **The export routes live in `api/export.py`, their own module**, for the reason `api/search.py`
  documents: a route with no uniform guard must not sit among routes that all share one.
  Phase 8's Steward-facing `/admin/journals/{id}/export` is a *different* route with a
  Steward guard and belongs on the admin router, not here.
- **`export_journal` has no `scope=` parameter** — any of `entry_id` / `occurred_from` /
  `occurred_to` / `era_label` makes it a `selection`, none makes it a `journal`. Note
  `era_label=""` counts as present (the check is `is None`), so an explicit empty value is a
  selection filtering for a literal empty label; pinned by a test.
- **The route is the sole owner of the temp file** and deletes it with
  `BackgroundTask(path.unlink, missing_ok=True)`, which Starlette runs after the body *and* on
  client disconnect. Both 400 guards run before `build_export`, so a rejected request never
  creates one. Any new endpoint returning an archive must repeat this pairing.
- **`backend/tests/test_export_visibility.py` asserts *equality* against the phase-2 oracle,
  not the subset `test_search_visibility.py` settles for.** Search may withhold; an export may
  not — "a family must be able to walk away with a complete archive" makes over-hiding a bug
  too. A change to `visible_entry_filter` now fails in search and export at once.
- **`entry_ids_in(payload)` lives in `tests/test_export_api.py`** and is imported by the
  visibility proof, so both files agree on what "in the archive" means. Import test modules by
  bare name (`from test_export_api import ...`), matching `test_search_visibility.py`.

## From export-import phase 3 (scope, manifest, deterministic zip)

- **`export/scope.py::resolve()` raises `evertold.journals.service.NotFoundError` for every
  permission/existence failure** (missing journal, no access, invisible/missing entry, and —
  after a QA-found gap was closed — a malformed `entry`-kind scope with empty `entry_ids`,
  which previously raised a bare `IndexError`). Same "no oracle" copy discipline as
  `journals/service.py`. **Phase 4's router should map it through `main.py`'s existing
  `_ERROR_MAP`; it does not need a new exception type.**
- **`export.build_archive(...) -> Path` writes to `NamedTemporaryFile(delete=False)` — the
  caller owns deleting the returned path.** Phase 4's streaming endpoint must delete it after
  the response finishes (`finally` / `BackgroundTask`), or temp files accumulate on the NAS.
- **`export.archive_filename(rows, scope, generated_at)` takes `scope` but ignores it**
  (`del scope` documents this) — the filename does not vary by scope kind today. If a future
  phase wants scope-specific filenames, that is the function to extend; don't add a second
  filename builder.
- **A Steward exporting a journal they hold no explicit `Grant` on is a real, tested path:**
  `is_owner` is `True` (drafts/trash included) but `rows.people` will not include the Steward
  themselves unless independently referenced (grant/audience/share/prompt-author/
  fact-suggester) — the archive describes the journal's people, not the exporter. Deliberate;
  do not "fix" it into symmetry.
- **Archive member order is FK-safe insert order** (`export/manifest.py::ALL_MEMBERS` /
  `DATA_MEMBERS`) and is load-bearing for the importer (phases 5–7): journal, people, grants,
  audiences, audience_members, life_facts, entries, prompts, entry_shares. Do not reorder
  without updating both the writer and every importer assumption.

## From viewer-experience phase 3 (Notifications)

- **`notifications.record_answer` writes eagerly; `list_for` gates at read time — and only
  `list_for` gates.** Rows are created at the two doors an entry becomes readable
  (`publish_entry`, `set_visibility`); `create_entry` is deliberately un-hooked (entries are born
  drafts). `list_for` joins the entry via `json_extract(payload,'$.entry_id')` and applies
  `visible_entry_filter(person_id)`, so a since-privatised / trashed / revoked-grant answer stops
  being served with no cleanup pass. **Phase 11's email digest reads these same rows** — that is
  why they are stored and why `read_at` lives on the row; a digest job must re-apply the same
  read-time visibility check, never trust a bare row.
- **`list_for` resolves `Journal` in a *second* query, never joined into the main `select`.**
  `visible_entry_filter`'s subqueries reference `Journal` internally, and adding it to the outer
  FROM makes SQLAlchemy auto-correlate those references to the outer copy — the audience-membership
  subquery then raises `InvalidRequestError: returned no FROM clauses`. This bit during the build;
  `prompts.service.list_asks` composes the predicate the same way (bare `select(Entry)` + separate
  journal lookup). **Any new read path that pairs the predicate with a Journal join must alias or
  split it.**
- **`record_answer` idempotency is check-then-insert with no lock and no unique constraint**
  (key: `person_id, kind, json_extract(payload,'$.entry_id')`). Two concurrent `publish_entry`
  calls off one un-published answer can both pass the existence check and write two rows —
  the 4th occurrence of the codebase's documented TOCTOU shape (`_next_custom_position`,
  `_journal_offer_lock`). Confirmed by a real-thread test, flagged not fixed. **If a bell ever
  double-counts, this is why; the fix is a partial unique index on the JSON-extracted entry id,
  which SQLite supports.**
- **`record_answer` does not re-check `prompt.journal_id == entry.journal_id`.** `create_entry`
  enforces it at write time, but `answered_prompt_id` carries no FK (same gap flagged in phases
  1/2), so a forged value writes a misattributed row. Not a memory leak — `list_for` still gates
  the recipient on `visible_entry_filter`, so they only ever see an entry they may already read;
  it is a cosmetic mislinking. Documented by a test.
- **`mark_read` is person-scoped in the WHERE clause and always 204** — an unknown id and
  someone else's id are the same non-answer (no 403/404 oracle). **`mark_all_read` goes through
  `list_for`, not a bulk UPDATE**, so it can only ever mark *visible* rows read: marking a row
  read asserts the person saw it, and they cannot have seen one the visibility rule withholds.
- **`GET /api/notifications` is online-only by design** (`frontend/src/lib/api/notifications.ts`).
  A notification is a claim that something is readable *right now*, re-checked server-side every
  call; caching the list would cache a permission decision. Phase 6's bell must not mirror it into
  Dexie — unlike asks/entries, which do sync.

## From viewer-experience phase 2 (Viewer asks API)

- **`compose_question` is the single door for a *self*-composed question** (the caller is the
  author) and both REST and phase-4 sync push must call it — never `compose_custom` directly.
  `compose_custom` stays the **Steward** path (author ≠ caller, journaler-guarded). `compose_question`
  delegates to `compose_viewer_prompt`, whose guard (`_require_reader`) admits journaler *and*
  grant-holder, so one rule covers Journaler and Viewer asks. Phase 4's `create` op has one call
  site here and must not re-derive `source`.
- **`source` is derived server-side, never trusted from the client:** `about_entry_id` present →
  `followup`, absent → `custom`. A follow-up's entry is re-resolved through
  `journals.service.get_entry` (the visibility predicate) *and* checked `entry.journal_id ==
  journal_id`; a private/draft/trashed/foreign/nonexistent entry is the same **404**. Phase 4's
  sync push must go through the service so it inherits this — do not validate in the router.
- **`_require_reader(session, person_id, journal_id)` is the read-side twin of `_require_journaler`**
  (journaler or grant-holder → pass, everyone else → **404 not 403**, no existence oracle; grant
  *role* deliberately unchecked, matching `visible_entry_filter`). **Phase 3's notification-serving
  guard should reuse it**, not roll a second predicate.
- **`list_asks` resolves the answer through `visible_entry_filter` AND a same-journal
  `journal_id` match**, never by id alone. A private/draft answer, or one whose grant was since
  revoked, reports `answered: false` with the entry id/title absent from the payload entirely.
  The `journal_id` leg guards a forged/corrupted `answered_prompt_id` (no FK — same gap class as
  the phase-1 `Entry.answered_prompt` note) from mislabelling a cross-journal entry as the answer.
  **Phase 3 notifications must re-check visibility at read time the same way** — eager rows,
  read-time predicate.
- **`PromptOut` now carries `author_person_id` + `author_display_name`, and it is in the sync
  pull payload.** So once phase 4 widens `pull()` to a Viewer's own-authored prompts, those rows
  already carry attribution — no extra field work. `author_display_name` is `None` for a reservoir
  prompt (no author); the frontend `Prompt` interface mirrors both as `string | null`.
- **The frontend `composePrompt` optimistic literal sets both author fields to `null`** (the
  server sets the author to the composing Journaler and fills the display name on the next pull).
  Any new mirror-writing path must set them, and the shared `makePrompt` test factory now includes
  them — build fixtures through it, not fresh literals.
- **`_next_custom_position` is still unlocked** — two concurrent asks/composes off one snapshot can
  land on the same position (pre-existing pattern, shared with `compose_custom`/`compose_fanout`;
  QA-documented, not fixed). Phase 4's offline replay must tolerate duplicate positions;
  `movePrompt` already renumbers 0..n-1 rather than swapping, so this stays cosmetic.

## From life-facts-personalization phase 8 (facts UI, e2e, docs — feature complete)

- **`CachedAuth` gained `display_name`.** The `self` life fact is written under the Journaler's
  display name, and `/about` must work offline where `/auth/me` cannot answer — so the boot gate
  (`+layout.svelte::identity`) persists the name alongside the person and journal ids, and
  `ownJournalId`'s new sibling `ownDisplayName()` reads it cache-first. A session remembered
  before the field existed reads back `null` and falls through to the network. **Any new
  elder-facing screen that needs an identity fact should extend `CachedAuth` the same way rather
  than calling `fetchMe()` on the render path** (same rule as the phase-7 Home note).
- **Editing a collection member is `PATCH /admin/facts/{id}`, not a POST.** `saveJournalFact`
  (POST) only upserts a *singleton role*; carrying a `relation` it mints a second sibling. That
  is why `patchJournalFact` exists in `$lib/api/facts.ts`. The phase-8 plan said otherwise and
  was wrong.
- **`compareFacts` is exported from `$lib/prompts/facts.ts`** so the guided form, the Steward's
  panel, and the fan-out queue order a collection identically. Three private copies would drift,
  and the drift would show up as "the preview listed them in a different order than the pile".
- **The elder's facts form never deletes.** Clearing a field writes nothing; removing a person
  from a journal is the Steward's action, with a two-tap confirm. An elder retyping over their
  own answer must not be one keystroke away from a tombstone.
- **`FactForm`'s `touched[slot]` is set on first input and never cleared.** The screen adopts a
  fresh mirror read only for untouched slots, so a background sync can never take words out of
  a box someone is typing in. Cost: after the first edit that slot ignores server changes until
  the component remounts. **Any future autosaving multi-field elder screen needs this same
  guard** — `engine.subscribe` + a naive reseed is a data-loss bug wearing a refresh's clothes.
- **Fact saves are serialised through one promise chain.** Blur-then-Next is the ordinary way to
  leave a card, and two unserialised saves both see `factId === null` and create two rows.
- **A year field bound with `bind:value` on `<input type="number">` is `number | null`, never a
  string.** A `string`-typed `$state` behind one throws `value.trim is not a function` at submit
  and surfaces as the generic "something went wrong" — the same coercion trap the phase-3 memory
  date picker avoided by not binding at all. `FactForm` keeps year state as a string and reads
  `event.currentTarget.value`; the admin panel binds and types the state `number | null`.
  Both also reject a non-integer year: range alone lets "1942.5" through to `age_in`.
- **`_validate_fact` now bounds all four year fields, not just `birth_year`.** The REST schemas
  bound them, but the **sync push path reaches the service without a schema** — it coerces a
  year to an int and stops — so this is the only guard against a queued op storing
  `death_year = 99999`. QA-found.
- **The `client` Vitest project now loads `fake-indexeddb/auto`.** Elder-facing components mount
  straight onto the Dexie mirror, and jsdom ships no IndexedDB. Component specs therefore assert
  against the *real* mirror and outbox rather than a mocked facade — "it called saveFact" is not
  the promise this app makes.
- **A spec that mounts a route component lives in `src/lib/`, not beside the route.** A `+`
  prefix is reserved for SvelteKit route files and `*.svelte.test.ts` is not one; the admin
  facts route additionally sits under a `[id]` directory. See
  `src/lib/journaler/aboutPage.svelte.test.ts` and `src/lib/admin/factsPage.svelte.test.ts`.
- **Playwright serves `frontend/build`, so a frontend change is invisible to e2e until
  `npm run build` runs.** Two rounds of phase-8 e2e failures were nothing but a stale bundle.
- **`warmShell` now lives in `e2e/journaler.ts`** (moved out of `offline.spec.ts`); every spec
  that goes offline needs it before `setOffline(true)`.
- **Landing on Home draws the first pile question, so it leaves the `/questions` list.** A
  fan-out of four therefore shows one on Home and three on the list — `fanout.spec.ts` asserts
  both halves. Do not write "all N are on the list" in a spec that visits Home first.
- **The bottom tab bar is still four items.** `/about` is reached from the settings sheet
  (`settings-about-link`), which is now the entry point for two things; the phase-7 note about a
  fifth tab being a deliberate change to `a11y.spec.ts` still stands.
- **`uv run pytest -n auto` still fails** (pytest-xdist is not installed) even though several
  plan Verification blocks say it. Use `uv run pytest -q` or `just test-api`.

## From life-facts-personalization phase 5 (personalized, era-aware draws)

- **`rendered_text` and `render_context` are frozen at queue time and never rewritten.**
  `draw_reservoir` and `compose_custom` render once against the journal's `FactContext` and
  store the concrete sentence plus provenance (`{fact_ids, missing, era, engine:1}`). A life
  fact edited later changes *future* draws and nothing already asked — the "memories are
  sacred" invariant applied to personalization. **Phase 6 fan-out children must freeze the
  same way**; do not re-render a queued prompt on fact change.
- **Draw eligibility is `prompts.service._drawable`, three gates:** every `requires_facts`
  token present, a `{era}` token's band computable, and a trial `render()` returns `resolved`.
  Fan-out templates are refused outright (a draw offers one question, not four). The
  `requires_facts` vocabulary is mapped by `_REQUIRED_FACT_FIELDS` / `_REQUIRED_FACT_COLLECTIONS`
  — **keep these in sync with the seed lint's `_KNOWN_REQUIRES_FACTS`** (`test_reservoir_seed.py`);
  an unmapped token silently excludes the prompt.
- **An `{era}` row is *excluded* when the birth year is absent, not clause-dropped.** Even
  though `[[ — around {era} —]]` would degrade gracefully, a birth-year-less journal keeps the
  whole era row out of the draw (`_drawable` gate 2). Deliberate and pinned by
  `test_draw_skips_era_clause_row_without_birth_year`.
- **`PromptState.template` is a fan-out parent: hidden from `list_all_prompts` and `list_pile`,
  never offered, and refused by `_require_prompt`** (so no journaler action lands on one). It
  *does* sync (it is the Journaler's row and carries provenance); the frontend `pilePrompts`
  filter already hides it. **Phase 6 creates these parents + their children** (`source_fact_id`
  FK to `life_fact`, `parent_prompt_id` to the parent) via an online-only REST path.
- **Migration `f3a9c1d84b27` downgrade RAISES if any `state='template'` row exists** — retire
  the fan-out parents first; a silent mutation to fit the restored five-value CHECK would trash
  a Journaler's questions. The `prompt.state` CHECK is named `promptstate` (the `enum_type()`
  generated name); recreating it with that same name keeps migration↔metadata parity.
- **A migration round-trip test must anchor to an explicit revision, never a relative `-1`.**
  Phase 5 becoming head silently retargeted `test_life_fact_role_status_round_trips`'s `-1`
  (it then reversed phase 5 instead of phase 3); it now downgrades to `819bec268b5c` by name.
- **`compose_custom` rejects fan-out templates** (`ConflictStateError`, "use the preview to
  add them") — phase 6's preview/queue endpoint is the path for `{each X}`. When a non-fan-out
  render is unresolved it stores the **degraded** text and records `missing`, never refusing
  (typed words must not be lost). **Open product question (QA-flagged, not fixed):** a bare
  `"{hometown}"` with no hometown fact renders `""` — `rendered_text` is NOT NULL so `""` is
  legal and `template_text` still holds the words, but a Steward would see a blank pile
  question. Decide whether to fall back to `template_text` when a render degrades to empty.
- **Latent, currently unreachable:** `_fact_present("birth_year", …)` and the `{birth_year}`
  scalar token do not re-apply `is_plausible_birth_year` the way `{era}` does. Safe today —
  `facts/service.py::_validate_fact` enforces plausibility on every write path and no seed row
  uses `{birth_year}` directly — but re-check if a future seed row or the composer adds it.
- **Seed changes:** `res-love_and_marriage-0001` fixed `{name}`→`{spouse}` (its
  `requires_facts` is `spouse_name`; `{name}` would have rendered the Journaler's own name once
  the draw was enabled). Exactly **12** rows opted into `[[ — around {era} —]]` — 4 childhood,
  3 historical_moments, 5 love_and_marriage. Not 4/4/4: **only 3 `historical_moments` rows have
  both era bounds set**, so the total is held at 12 by taking a 5th `love_and_marriage` row
  rather than inventing an era band on an untagged row.

## From prompt-system phase 7 (pile management: Journaler + Steward, full-loop e2e)

- **A Steward writes into someone else's journal by satisfying the journaler guard, never by
  bypassing it.** Every journaler action in `prompts/service.py` guards on
  `_require_journaler(session, person_id, journal_id)`, and a Steward is not the journaler. The
  admin routes therefore resolve the journal (`prompts.service.journal_for_prompt`) and pass
  **`journal.journaler_person_id`** as `person_id` while passing the **Steward's** id as
  `author_person_id`. The guard still runs unchanged; only authorship differs. **Do not add a
  Steward branch inside the domain service** — the whole point is that sync and REST inherit
  one rule.
- **The composer is split by transport on purpose, and the split is not negotiable.** The
  Journaler's composer goes through `sync/prompts.ts composePrompt` (mirror + outbox, works
  offline); the Steward's goes through `api/adminPrompts.ts` REST. The outbox pushes as
  whoever is signed in and the sync push path is journaler-only, so routing the Steward through
  the outbox would produce silent `rejected` ops. Any future Steward-side write into a journal
  belongs on `/api/admin/...`.
- **`GET /admin/journals/{id}` exists because a Steward is a member of no journal.**
  `GET /journals` is scoped to journals the caller writes or is granted, so it returns nothing
  for a Steward — any future admin screen needing a journal's own columns uses the admin route.
- **`list_all_prompts` vs `list_pile` is a product distinction, not a convenience.** `list_pile`
  answers "what is this elder still waiting to be asked" (pile + snoozed only) and is what the
  Journaler's screens use; `list_all_prompts` is the Steward's every-state view. Both hide
  trashed rows. Do not widen `list_pile`.
- **`movePrompt` (`lib/admin/prompts.ts`) renumbers the reorderable subset to 0..n-1 rather
  than swapping two positions.** `compose_custom` assigns `max+1`, so retiring leaves gaps, and
  two devices composing offline off one mirror snapshot can produce duplicate positions — where
  a bare swap is a silent no-op that reads as a broken button. It emits only the rows whose
  position actually changed and never a negative one (`PromptReorderIn` is `ge=0`).
- **`PromptComposeIn` strips *after* `min_length` runs** (Pydantic v2 `mode="after"` default),
  so `""` is caught by `min_length` and `"   "` by the validator — same ordering trap as
  `MePatch.phone` below. **Known gap, documented by a test rather than fixed:** `str.strip()`
  does not remove zero-width characters, so a question of only U+200B is accepted. Cosmetic,
  Steward-only input; see `test_compose_accepts_a_zero_width_space_as_visible_text`.
- **`PromptComposer.svelte` clears its field only after `onsubmit` resolves.** Blanking on
  failure would throw away words that were just typed, which is the one thing this app must
  never do. Any future composer inherits that contract.
- **Home no longer gates the whole screen on `fetchMe()`.** It used to, which meant offline
  Home rendered `home-error` and the question card never mounted — an elder in airplane mode
  saw an error page instead of their app. It now gates on `ownJournalId()` (cache-first) and
  drops only the greeting when `fetchMe` fails. `home-error` now means "no journal id at all"
  (a Viewer). **A screen that must work offline may not depend on a network-only call for its
  render gate.**
- **Any mirror-backed list screen must subscribe to `engine`.** `/questions` read `listPile`
  once on mount and never corrected itself, so a Steward's newly added question — or simply the
  first pull after a claim landing a beat late — left the list permanently empty. `TodaysQuestion`
  already did this; treat it as the pattern, not a special case.
- **`e2e/steward.ts` waits for `admin-people` before touching the create disclosures**
  (`expectAdminReady`). `toHaveURL(/\/admin$/)` is satisfied the instant the redirect lands, and
  a click on the `<details><summary>` before the first client render can be reverted by that
  render — leaving the form shut and the next `fill()` timing out 30s later. It surfaced as a
  *different* innocent spec failing roughly once per full `fullyParallel` run. **A new helper
  that clicks an admin control needs the same readiness wait.**
- **`e2e/journaler.ts::claimAsJournaler`** was split out of `signInAsNewJournaler` for specs
  that must do Steward work *between* creating a person and claiming their link (setting up a
  pile, then watching the elder arrive to it). `signInAsNewJournaler` now delegates to it.
- **The bottom tab bar is four items now** (Home, Write, Questions, My Journal).
  `a11y.spec.ts` asserts the count on the iPhone viewport, so a fifth tab is a deliberate
  change to that assertion *and* to the ≥48px budget on a 390px-wide screen.
- **Answering is proven against `/api/sync/pull`, not against the screen.**
  `answered_prompt_id` is never rendered anywhere, and the prompt flips to `answered` in the
  same transaction as the entry create — so `prompt-loop.spec.ts` reads the server through the
  page's own cookie jar (`page.request.post('/api/sync/pull', {cursor: 0})`). Reuse that helper
  shape for any future "did it really land" assertion; asserting on the mirror proves nothing.

## From journaler-writing-experience phase 5 (e2e + axe sweep)

- **The boot gate's answer goes stale the moment someone claims a link.** `+layout.svelte`
  ran `decideLandingRoute` only inside the once-per-load boot effect, and `/join` runs while
  the claimer is still *signed out* — so a freshly claimed Journaler tapping "Start writing"
  (`goto('/')`) was stranded on the root health placeholder, the first screen they ever saw.
  A second effect now re-checks `fetchAuthStatus()` on every arrival at `/`. **Any future
  flow that ends by navigating to `/` relies on this**; do not fold it back into the boot
  effect. Caught only because a spec followed the claim through to the app — the phase-4 note
  about specs that create and never revisit, again.
- **When phase 8 gives Viewers a screen, `routeFromRoot` needs a staleness check.** It awaits
  `fetchMe()` + `listJournals()` before deciding, and does not re-check that the pathname is
  still `/` when they resolve. A Viewer legitimately *stays* on `/` today, so nothing can
  navigate away mid-flight and the race is unreachable — the moment there is somewhere for
  them to go, a late response could yank them back. `e2e/viewer-landing.spec.ts` pins the
  branch as it stands (QA-found: it was the one landing branch no spec exercised).
- **Every route page sets its own `<title>` from `strings.titles`.** The app had none at all,
  which axe reports as a *serious* `document-title` violation on every screen (WCAG 2.4.2) —
  a screen-reader user hears the title before anything else. There is deliberately **no
  fallback `<title>` in `app.html`**: it would sit alongside the page's own and win by
  document order, so every screen would announce itself as "Evertold". A new route needs a
  new `titles` entry.
- **`playwright.config.ts` must raise `EVERTOLD_CLAIM_ATTEMPTS_PER_HOUR` as well as the login
  one.** Claim redemption has its own bucket (also 10/hour, also keyed on
  `request.client.host`, which both projects share). Past ten claims per run the eleventh got
  a 429 — and the claim page renders *any* `ApiError` as its ordinary "this link has already
  been used" copy, so the failure looked exactly like a broken claim flow. **A new spec that
  claims a link spends from that bucket**; a suite that suddenly shows "already used" on
  links that were never opened has outgrown the number.
- **`e2e/journaler.ts::signInAsNewJournaler` is how a spec becomes a Journaler** — Steward
  creates them, then a **fresh `browser.newContext()`** claims the link, for the same reason
  `claim.spec.ts` does it: one cookie jar cannot hold two identities. Each call makes its own
  `uniqueName` Journaler, which is what keeps `fullyParallel` safe.
- **Never `page.reload()` while the request under test is in flight** — a reload aborts every
  pending fetch (`net::ERR_ABORTED`), so a poll-and-reload loop around a fire-and-forget save
  kills the save it is waiting for and reports a phantom data-loss bug. Wait on
  `page.waitForResponse` first, *then* reload.
- **The `beforeNavigate` flush does reach the server**, and the spec now pins that. Note the
  body arrives on the lazy `POST` (`createEntry` sends it), so even a `PATCH` lost to a hard
  reload leaves the text safe; title and memory date would not be.
- **`entry-body-read` is asserted with `textContent()`, not `toHaveText`.** Playwright
  normalises whitespace for `toHaveText`, which would pass happily on a body whose paragraph
  breaks had been collapsed — the exact regression `white-space: pre-wrap` exists to prevent.
- **The axe sweep filters to `serious` and `critical` impact.** Asserting zero violations at
  every level makes the gate noisy enough that people switch it off; this is the band where an
  elder genuinely cannot use the screen. Do not widen it without a reason.
- **The settings sheet closes on navigation** (`afterNavigate` in `(journaler)/+layout.svelte`).
  Its own trash link navigates, `showModal()` makes everything behind a dialog inert, and the
  layout survives navigation within the group — so left open it rendered the trash and then
  refused every tap on it. Any future modal in a persistent layout needs the same.
- **`/` is a page for no one, so `health.spec.ts` no longer asserts the health *screen*.** A
  signed-in person is routed off it and a signed-out one never reaches it; the report is
  asserted against `GET /api/health` instead, where it actually lives.

## From journaler-writing-experience phase 4 (publish, visibility override, My Journal)

- **"Picking individuals" is a UI state, not a visibility value** — `customMode` in
  `VisibilityOverride.svelte`. Driving the checkbox list off `entry.visibility === 'custom'`
  instead was a real bug (QA-found): tapping "Only the people I pick" ran the empty-selection
  fallback, flipped the entry back to `private`, and thereby hid the very list it had just
  opened, so custom sharing was unreachable in-product. **The fallback must never also close
  the picking state.**
- **`decideVisibility` (`journaler/visibilityChoice.ts`) owns every radio tap and checkbox
  toggle**, and the component only applies its verdict. It is pure because a bug here shares a
  memory with the wrong people in silence, and there is still no component test harness — do
  not inline this logic back into the `.svelte` file to "simplify" it.
- **`custom` with zero targets is never saved.** It would publish to nobody while the badge
  claimed it was shared, so the decision falls back to `private` with
  `strings.publish.emptyCustomFallback`. The fallback is **skipped when the entry is already
  private** — a no-op PUT burns a rev and pushes a phantom change to every synced client (same
  rule as the phase-5 idempotency tests).
- **`custom → custom` always saves, `standing → standing` never does.** `set_visibility` is
  replace-all, so a changed target set must reach the server even though the visibility value
  did not change.
- **The picker cannot pre-tick an entry's existing share targets** — the entry API returns no
  share list, so selection starts empty and a fresh pick replaces the old set wholesale. If
  pre-ticking is ever wanted, `EntryOut` needs the targets first; do not infer them client-side.
- **The Journaler cannot use the Steward's audience listing.** `GET /journals/{id}/audiences`
  and `/readers` (`api/journals.py`) are the read-only journaler-scoped counterparts, guarded by
  the same `_require_journaler` as every entry write, so a foreign or unknown journal is **404,
  not 403**. `list_journal_readers` returns **only `GrantRole.viewer` people** — a Steward's
  grant confers no reads, and offering them as a share target would imply a permission that does
  not exist.
- **`SaveBar` flushes autosave *before* `publishEntry`**, so the text on screen is the text that
  gets published. That ordering is load-bearing; see the phase-3 autosave rules below.
- **The save confirmation never auto-hides** (§13) and trash appears on **no** editor surface
  (§12) — it lives on the read view, visually separated from the edit action, and in the
  settings trash view. There is no confirmation dialog before trashing, because the trash *is*
  the undo.
- **`entryBadge` ranks draft above visibility, and an ordinary standing entry gets no badge** —
  badging the normal case would make it look like an exception. Pinned by tests.
- **`pytest-xdist` is not installed**, so `pytest -n auto` (as several plan Verification blocks
  say) fails outright. Use `just test-api`; the justfile is the entry point for every command.

## From journaler-writing-experience phase 3 (editor: autosave + memory date)

- **`createAutosave` has exactly two safety rules, and both are pinned by tests.** (1) `flush()`
  *coalesces*, never cancels — a change landing during an in-flight save is queued and saved
  after it settles, so the last keystroke always reaches the server. (2) A rejected `saveFn`
  leaves the value **dirty** (re-queued) and sets `failed`; it is never marked saved. Phase 5
  swaps `saveFn` for the Dexie outbox — **swap the callback, not the engine**, and do not
  "simplify" either rule away.
- **`dispose()` cancels the debounce timer only.** It does not flush and does not abort an
  in-flight save, and the instance stays usable afterwards. Any caller that needs the value on
  the server must `await flush()` itself — `EntryEditor` does this on blur, `beforeNavigate`,
  and `visibilitychange`.
- **`beforeNavigate` flushes fire-and-forget and must stay that way.** It cannot delay a
  navigation, and UX-PRINCIPLES §11 forbids a `beforeunload` prompt outright. The localStorage
  mirror is written *before* the network call precisely so a save that loses that race is still
  recoverable on the next load. **Never add an unsaved-changes dialog to recover this case.**
- **`visibilitychange → hidden` is the iOS app-switch signal.** Neither `unload` nor `pagehide`
  fires dependably there. Any future screen holding unsaved state needs the same listener.
- **All device-local storage goes through `safeStorage()` in `journaler/storage.ts`** — lifted
  out of `prefs.ts` this phase, which now imports it. `draftCache` reads are *total*: a missing
  key, malformed JSON, wrong-shape JSON, or a throwing `localStorage` all return `null`.
  `isCachedDraft` shape-checks after `JSON.parse` because a partial object that merely parses
  would put `undefined` into the editor's body.
- **The server draft is created on the first change, never on mount**, and `ensureEntryId`
  holds a single in-flight `creating` promise so two fast keystrokes cannot create two rows.
  The cache key is captured *before* the create, so the `new` slot is the one cleared on the
  first successful save.
- **`parseYear` (`journaler/fields.ts`) accepts only `/^\d{4}$/` after trim** — a half-typed
  "19" must never be saved as the year 19. `yearStart`/`yearEnd` expand a year to its full span
  because `occurred_start` is a date column the timeline sorts on. **`yearStart(-5)` produces a
  malformed string**; the regex makes it unreachable through the picker, and that boundary is
  documented by a test rather than guarded. Add a guard if a non-UI caller ever appears.
- **The memory date picker never blocks saving.** Switching mode emits immediately (a
  precision with no value yet is legitimate); a *typed* value emits only once it parses; a
  `range` with from > to is **swapped silently** rather than rejected (§12). `era_label` is
  rebuilt on every emit, so any non-`era` mode clears it.
- **Number inputs in the picker deliberately avoid `bind:value`** — Svelte coerces a bound
  number input to `number | null`, which destroys the raw text and with it the "still being
  typed" state. Props are snapshotted once with `untrack()`; that is also what keeps
  `svelte-check` at zero `state_referenced_locally` warnings, which the lint gate requires.
- **`autocorrect` is spread in as an object** (`{...AUTOCORRECT}`) because it is a real iOS
  Safari attribute absent from Svelte's HTML typings. Do not drop it to satisfy the type
  checker — someone is typing a long memory on a phone keyboard.
- **The `/write` placeholder seam is retired.** `(journaler)/+layout.svelte` and Home now use
  `resolve('/write')`; the `eslint-disable svelte/no-navigation-without-resolve` blocks are
  gone. `/journal` still carries its seam — **phase 4 must delete it the same way.**
- **There is still no component test harness** (Vitest runs in the `node` environment). Every
  new pure module gets a unit test; `.svelte` behaviour is phase 5's Playwright job. Stub
  `localStorage`/`document` with `vi.stubGlobal` — see `prefs.test.ts` / `draftCache.test.ts`.

## From journaler-writing-experience phase 2 (Journaler shell + Home)

- **The `(journaler)` tab bar links `/write` and `/journal` with a raw `href` + an
  `eslint-disable svelte/no-navigation-without-resolve` block**, because `resolve()` is typed
  against routes that exist and neither exists yet. Phase 3 creates `/write`, phase 4 creates
  `/journal`/`?view=trash`; **when each route lands, delete its disable block and switch the
  link to `resolve()`** (same rule as the phase-3-auth and phase-4-admin placeholder-route
  notes). Home's primary action and the Settings trash link carry the same temporary seam.
- **`decideLandingRoute(person, journals)` is pure, beside `decideBootRoute`** — Steward →
  `/admin` (even when they also own a journal), a person who owns a journal → `/home`,
  everyone else → `/` (Viewer screens are phase 8). `+layout.svelte` fetches `fetchMe()` +
  `listJournals()` only when signed-in on `/`, still guarded by the one-shot `checked` flag; a
  failure sets `failed` like every other boot error. Do not route a Viewer anywhere that does
  not exist yet.
- **XL text is one attribute, `data-text-size="xl"` on `<html>`, driving `font-size:125%`**
  (`prefs.ts` + `layout.css`). `normal` *removes* the attribute rather than setting a value, so
  the default path carries no override. Storage is fully guarded (`safeStorage()`); a throwing
  or absent `localStorage` degrades to `normal` and never throws. Reuse that guarded shape for
  any new device-local preference — never a bare `localStorage` access.
- **The help footer renders nothing on fetch failure** (UX-PRINCIPLES §14) — a missing footer
  must never block writing, so `fetchHelpContact()` failures stay silent, not an error state.
- **`SettingsSheet` is a native `<dialog>` via `showModal()`** — that gives focus trapping,
  focus restore to the trigger, and Escape-to-close for free. Text-size radios autosave on
  change (no Save button). Any future elder-facing modal should follow the same `<dialog>`
  shape rather than a hand-rolled overlay.
- **`frontend/.prettierignore` now excludes `graphify-out/`** — the generated graph is
  git-ignored, but Prettier 3 does not read `.gitignore`, so without this the lint gate fails
  on the graph artifacts. Keep it ignored; never format that directory.

## From journaler-writing-experience phase 1 (help contact + list ordering)

- **`Person.phone` is free text, never parsed** — the "Need help? Call ⟨Steward⟩" footer
  number (UX-PRINCIPLES §14). "555-0134", "+44 7700 900123", or "Sam's mobile" are all
  valid; no screen may validate or reformat it.
- **`patch_me` applies `email` and `phone` with identical set-only semantics** keyed on
  `payload.model_fields_set`: omitted = leave alone, explicit null = clear. Any new
  self-service field on `MePatch` must follow that same three-way (omit / null / value)
  shape, not a truthiness check.
- **`GET /auth/help-contact` is signed-in but deliberately NOT Steward-only.** The
  Journaler whose screens carry the footer has no admin scope, and a footer that 403s is
  worse than no footer. It returns the **first Steward by `created_at` asc** (stable when a
  family later adds a co-Steward), falling back to `_steward_name(db)` with `phone=None`
  when no Steward exists.
- **`MePatch.phone` enforces `max_length=64` against the RAW value**, before the
  blank-to-None `field_validator` (Pydantic v2 defaults `mode="after"`). So 64 spaces pass
  the length check and only then collapse to null. Any future "blank means None" +
  `max_length` field inherits this ordering — pinned by a test.
- **`list_entries` default order is unchanged** (`occurred`: dated newest-first, undated
  last). The new `order="written"` (`created_at desc, id desc`) is My Journal's sort only —
  a just-written entry has `occurred_precision=unknown` and would otherwise sink below every
  dated one. The `id.desc()` tiebreak is stable because `new_id()` is **UUIDv7 (time-ordered)**,
  so same-second writes still return in creation order. `order` composes with all existing
  filters and does not touch `visible_entry_filter` — sort and visibility stay decoupled.

## From walking-skeleton phase 1 (backend skeleton)

- **Never build a SQLAlchemy engine outside `evertold.db.build_engine()`.** WAL, `foreign_keys=ON`,
  and `busy_timeout` are enforced only by the `connect` event listener that `build_engine()`
  attaches. A hand-rolled `create_engine` silently falls back to `journal_mode=delete`.
- **`alembic/env.py` calls `build_engine()`, not `engine_from_config`** (a deliberate deviation
  from the phase-1 plan text). Migrations therefore get the same pragmas and auto-create the
  data dir. `sqlalchemy.url` in `alembic.ini` is intentionally blank; env.py sets it from
  `get_settings().database_url` for offline mode.
- **Pragma order matters:** `busy_timeout` must be set *before* `journal_mode=WAL`. Converting a
  cold database to WAL takes a brief exclusive lock, and a connection with no busy handler yet
  raises `database is locked` instead of waiting. Found by concurrency tests, not review.
- **`get_engine()` is double-checked-locked** and `build_engine()` opens a throwaway warm-up
  connection so the WAL conversion happens exactly once. Do not "simplify" either away.
- **Tests that change `EVERTOLD_*` env must call `get_settings.cache_clear()` and
  `db.reset_engine()`** — `get_settings` is `lru_cache`d, so stale settings reuse the previous
  temp dir's engine and pass for the wrong reason. Reuse the `client` fixture in
  `backend/tests/conftest.py` rather than re-rolling it.
- **Dev dependency is `httpx2`, not `httpx`.** Starlette 1.3.1 emits a deprecation warning with
  httpx, and the project requires a 0-warning test run.
- **`EVERTOLD_DATA_DIR` is relative by default** (`data/`), resolving against the working
  directory — `backend/data` under `just dev-api`, `/data` in the container.
- **`tests/test_health.py::test_unknown_api_path_is_404` and
  `test_root_path_is_404_before_spa_fallback_exists` are phase-3 guards.** When the SPA catch-all
  route lands, `/api/*` misses must still return JSON 404s; only the root-path test should change.
- **`justfile` is append-only across phases.** Phases 2–4 add frontend/docker recipes and extend
  the `check` recipe; keep it as the single entry point for every command in the README.
- Health failures are currently loud (a bad `EVERTOLD_DATA_DIR` raises rather than degrading to
  `status: "degraded"`). If graceful degradation is ever wanted, that is a deliberate change to
  `api/health.py`, and the two error-path tests encode today's behaviour.

## From accounts-claim-links phase 5 (groups, standing default, e2e)

- **The UI word is "group"; the code word is `Audience`.** `frontend/src/lib/strings.ts`
  under `audiences` is the only place the plain-language mapping lives. Do not rename the
  domain type to match the copy, and do not leak "audience" into a screen.
- **Audiences cannot be deleted, so the Groups screen offers rename and membership only.**
  `entry_share` rows and `journal.default_audience_id` point at them (phase-2 note above).
  A future "remove a group" feature is a soft-delete design problem, not a DELETE route.
- **A null standing default is a legitimate state, and the screen warns rather than blocks.**
  `missingDefaultWarning` fires for a journal with no default *and* for one with no groups
  at all — the latter is the worst case, not an exempt one. The "No one yet" radio maps to
  `setDefaultAudience(journalId, null)` and must stay reachable: forcing a default would
  silently publish memories.
- **`memberSummary` skips a member id with no matching person** instead of rendering a blank
  or throwing. A membership row can in principle outlive a person, and an admin screen that
  crashes on stale data is worse than one that under-reports.
- **`eligibleMembers` excludes the Journaler and the Steward.** The Journaler always sees
  their own journal, and a Steward's grant confers no reads (phase-6 note above) — listing
  either as a group member would imply a permission that does not exist.
- **Membership autosaves on toggle; the group *name* does not.** A checkbox is one
  reversible tap; a half-typed name committed by a stray blur on a touch screen is not
  (UX-PRINCIPLES §11–12). Any new admin control needs that same distinction made
  deliberately.
- **`frontend/e2e/global-setup.ts` bootstraps the Steward once, before any spec runs**, and
  every spec then signs in via `steward.ts::signInAsSteward`. Both Playwright projects share
  one uvicorn server and one SQLite file with `fullyParallel` on, and **bootstrap can only
  ever succeed once** — letting specs race for it left whoever lost stranded on `/setup`
  holding a 409. `test.describe.configure({ mode: 'serial' })` does **not** fix this: it
  orders tests within a file, not across files. Never inline a bootstrap in a new spec, and
  use `uniqueName()` for any person a spec creates so the two projects cannot collide.
- **`playwright.config.ts` must set `EVERTOLD_PUBLIC_BASE_URL` to the same origin Playwright
  navigates to.** Claim links are built from that setting, so the default (`localhost:8000`)
  minted links pointing at a port nothing was listening on — the failure surfaced as
  `ERR_CONNECTION_REFUSED` inside the claim journey, not as a config error.
- **The e2e server runs with `EVERTOLD_COOKIE_SECURE=0`.** The suite is plain http; Chromium
  treats `127.0.0.1` as a secure context and keeps a `Secure` cookie anyway, but **WebKit
  (the `mobile-iphone` project) does not**, so the session cookie vanished and every
  signed-in assertion on mobile failed for a reason unrelated to the product. The `Secure`
  attribute itself stays pinned in `backend/tests`.
- **Never fabricate a record just to reuse a label helper.** The people list built a fake
  `AdminLink` with `expires_at: ''` to feed `linkStatusLabel`, which formats that field with
  `Intl.DateTimeFormat` — and that **throws `RangeError` on an invalid date**, by design
  (pinned in `people.test.ts`). The throw happened mid-render for *any person with an active
  unclaimed link* — the ordinary state right after creating someone — aborting Svelte's flush
  and freezing the whole page on "Loading…" with nothing shown. `AdminPersonOut` carries only
  the coarse `latest_link_state`, so `personLinkSummary(state)` maps that enum straight to
  copy instead. **A partial object that satisfies a type is not a valid value** — QA-found,
  and invisible to `svelte-check`.
- **An e2e test that only ever creates and never revisits will miss render crashes.** The bug
  above survived because no spec returned to `/admin` after adding a person. New admin specs
  should reload the list they just wrote to.
- **The e2e server raises `EVERTOLD_LOGIN_ATTEMPTS_PER_HOUR`.** The rate limiter buckets by
  `request.client.host`, which is correct in production (one family, one address) but means
  both Playwright projects share a single bucket; the production default of 10/hour is sized
  for a family, not ~25 specs signing in. Raised for that webServer only. **Any new spec that
  signs in spends from that shared bucket** — a suite that suddenly 429s has outgrown the
  number, it has not found a product bug.
- **Assert against `strings.*`, not a bare substring, when copy contains a name.** Matching
  `'Sam'` on the unusable-link page hit both the explanation and the "Need help? Ask Sam."
  footer — a strict-mode violation, and matching either one would have let the actual
  explanation go missing unnoticed.
- **The claiming device always gets `browser.newContext()`.** Reusing the Steward's context
  would let their session mask a completely broken claim flow — the empty cookie jar *is*
  the test.
- **The revoke spec asserts on reaching `/login` with the sign-in form visible**, never on a
  401 body. What a locked-out person actually sees is the product requirement; the status
  code is an implementation detail that phase 11 may well change.
- **`/` is behind the boot gate**, so `health.spec.ts` had to start signing in. Any future
  spec touching an app route needs the same first line.
- **The e2e suite passes against both a cold and a warm `frontend/test-results/e2e-data`**
  (global setup treats a 409 as success). Delete that directory when a change touches
  bootstrap or migrations and you want the cold path exercised.

## From accounts-claim-links phase 4 (Steward admin: people, links, devices)

- **The raw claim URL is handed between screens in memory only**
  (`frontend/src/lib/admin/issued.svelte.ts`, read-and-clear and scoped to one person id).
  It must never reach localStorage, sessionStorage, the address bar, or a `console.log` —
  the server returns it exactly once. "Make the link survive a refresh" is not a feature to
  add; re-issuing is the answer, and the copy says so.
- **`issued.svelte.ts` must keep the `.svelte.ts` extension** — runes only compile in
  `.svelte` and `.svelte.ts` files, so renaming it to `.ts` breaks the build.
- **`qrUrl` hand-rolls its fetch** (the response is SVG, not JSON) **but still throws
  `ApiError`**, because "every failure arrives as an ApiError" is the phase-3 rule and a
  caller branching on `instanceof ApiError` must not silently miss a QR failure. It returns
  a `data:` URI, never `URL.createObjectURL` — an object URL needs manual revocation and
  leaks on re-render.
- **Date labels compare calendar fields, never elapsed milliseconds.** 23:30 yesterday seen
  at 00:30 today is "yesterday" to a human, and the field comparison is also inherently
  DST-safe. A test crossing the US spring-forward boundary guards against a "helpful"
  refactor to epoch arithmetic.
- **`formatDate` (`Intl.DateTimeFormat`) throws `RangeError` on an unparseable date** rather
  than degrading, reached from `linkStatusLabel` and `lastSeenLabel`. Left as a documented
  deferral, matching `health.ts`'s precedent — these values come from our own backend. **Any
  new date-rendering helper inherits this**; decide deliberately rather than by accident.
- **`linkStatusLabel` prefers "used" over "expired"** and treats `expires_at === now` as
  expired, matching the backend's exclusive boundary.
- **The re-issue warning is always visible, before the tap** — the action is irreversible, so
  a confirm dialog after the fact would be the wrong shape (UX-PRINCIPLES §12).
- **Create flows use `<details>` disclosures, never modals** — modals are hostile to keyboard
  operability and to the iPhone viewport the e2e suite tests.
- **`resolve()` is typed against routes that exist**, so a nav link to a not-yet-built screen
  needs a placeholder route to land in the *earlier* phase. That is why `/admin` shipped in
  phase 3 and `/admin/audiences` ships here; phase 5 replaces the audiences stub's contents
  but must keep the route.
- **`localeCompare` collates by locale, not code point** (`Ánge` sorts before `Zoe`). Verify
  ordering assumptions in the actual Node/ICU build rather than reasoning from UTF-16.

## From accounts-claim-links phase 3 (SPA auth shell, claim pages)

- **`decideBootRoute` (`frontend/src/lib/session.ts`) is the single boot decision** and is
  pure so it can be unit-tested with no DOM. `+layout.svelte` navigates; it decides. Its
  first rule — **`/join` is never redirected away from, in any auth state** — is load-bearing:
  a claim link must work on a fresh instance, a set-up one, and for someone already signed in.
- **The boot gate runs once per load**, guarded by a plain `let checked = false` (deliberately
  not `$state`). A redirect changes `page.url`, and without the guard the `$effect` re-enters
  and re-queries the server on every navigation.
- **`/join` wipes the token via `history.replaceState` before anything else**, including
  before the network call — a screenshot or a Back press must not resurrect a live
  credential. Any future token-bearing route needs the same first line.
- **Every claim failure renders one page.** Used, expired, and unknown arrive as a single
  400, so there is no retry button (nothing to retry) and no blame-flavoured styling.
  `steward_name` is lifted off `ApiError.body`, which is why `ApiError` keeps the whole body.
- **`request()` in `lib/api/client.ts` is the only place a fetch happens**, and every failure
  — HTTP or network — arrives as an `ApiError`. Offline is `status: 0` with kind copy, so a
  page renders it as a state and never as a dialog.
- **`goto()` targets must be wrapped in `resolve()`** (`svelte/no-navigation-without-resolve`
  is an ESLint error here), and `resolve()` is typed against routes that actually exist —
  which is why a placeholder `/admin/+page.svelte` landed in this phase rather than phase 4.
  Phase 4 replaces its contents; the route itself must keep existing.
- **`PATCH /api/auth/me` distinguishes "omitted" from "explicitly null"** through
  `model_fields_set`: omitting leaves the email alone, null clears it. `normalize_optional_email`
  in `api/schemas.py` is shared by `BootstrapIn` and `MePatch` — extend that one function
  rather than adding a second email rule.
- **`decideBootRoute` matches `/join` with `startsWith`**, so a hypothetical `/joinsomething`
  route would also be let through, and `/setup/` (trailing slash) costs one extra redirect.
  Neither is reachable while SvelteKit's `trailingSlash` stays `'never'` and no such route
  exists; both are pinned by tests. Revisit if either assumption changes.

## From accounts-claim-links phase 2 (claim links, Steward admin API)

- **`redeem_link` consumes a token with one conditional `UPDATE ... WHERE used_at IS NULL
  AND expires_at > now`, checked by `rowcount`** — a read-then-write let two overlapping
  requests both redeem one single-use link and mint two sessions off it (QA-found). This is
  the **one sanctioned Core-`update()` exception** to the "every write goes through the unit
  of work" rule; `link_token` carries no `rev`, and atomicity wins here. Everything else in
  `auth/links.py`, including `_invalidate_unused`, still goes through the ORM.
- **`redeem_link` flushes but does not commit.** The caller mints the device session in the
  same transaction, so a failure after redemption rolls the `used_at` stamp back rather than
  burning a person's only link. Any future consumer of a single-use token must keep that
  shape.
- **Unknown / used / expired is one outcome** (`LinkUnusableError`, `400` carrying only
  `steward_name`). `link_state()` exists for the Steward's admin list *only*; putting it in
  a claim response would rebuild the oracle the single error exists to remove.
- **The raw token leaves the server exactly once**, in `IssuedLinkOut.url` at issue time.
  `LinkOut` deliberately has no `url`. A Steward who loses it re-issues, and **re-issuing
  invalidates every prior unused link for that person and purpose** — scoped to that person
  and that purpose, never wider.
- **The token rides in the URL fragment** (`/join#<token>`), so it never reaches an access
  log or a `Referer`. For the same reason the QR endpoint takes the URL in a **POST body**,
  not a path or query parameter, and answers with `Cache-Control: no-store`.
- **Every audience lookup re-asserts journal ownership** (`people/service._require_audiences_of`).
  `journal.default_audience_id` is FK-less and `audience.journal_id` says nothing about the
  journal a caller *meant*, so this is the only guard against a cross-journal share. Any new
  code that resolves an audience id needs the same check.
- **Audience membership requires an existing grant** on that journal (or being the
  journaler). **Audiences cannot be deleted in v1** — `entry_share` rows point at them, and a
  cascading delete would silently unshare memories.
- **A route that can fail must run before one that cannot, when both commit.** `PATCH
  /audiences/{id}` applied a rename and a membership replacement in separate commits, so a
  rejected membership left the rename stuck (QA-found). Membership now runs first.
- **`get_current_steward` is declared on the admin router, not per route**, so a new endpoint
  cannot forget it. A signed-in non-Steward gets **403** there — the opposite of the entry
  rules, because being signed in is already established and there is nothing to hide.
- **`alembic/env.py` must keep `fileConfig(..., disable_existing_loggers=False)`.** The
  default (`True`) switches off every `evertold.*` logger that already exists whenever a
  migration runs in-process, which silently emptied the test suite's log capture. Production
  never noticed because the entrypoint migrates in its own process.
- **`QrIn.url` bounds characters but segno's capacity is bytes**, so a long multi-byte URL
  can still overflow; the endpoint catches `DataOverflowError` and answers 422 rather than
  500. Any future size cap over user text needs the same byte-vs-character thought.

## From accounts-claim-links phase 1 (sessions, bootstrap, login)

- **Session expiry is computed, never stored:** live while `last_seen_at + window > now`,
  where `window` is `Settings.session_window(is_steward=...)` — 30 days for a Steward, 396 for
  everyone else. There is deliberately no `expires_at` column; do not add one "for clarity".
- **`get_current_person` now writes, but only past the touch interval.** `should_touch()` gates
  the `last_seen_at` write (default: older than 60 min), and the refreshed `Set-Cookie` rides
  that same touch. **No new token is minted on renewal** — the session token is stable for the
  life of the session, so anything comparing cookies across requests can rely on that. The
  phase-2 note that renewal "does not belong here" is now superseded.
- **`resolve_current_person()` is the lookup half of the dependency and returns `None`
  instead of raising.** `GET /api/auth/status` must answer 200 to a signed-out visitor, so it
  cannot use `get_current_person`. New pre-auth endpoints use `resolve_current_person`; every
  authenticated route keeps using `CurrentPersonDep` so the uniform 401 stays in one place.
- **The uniform 401 now also covers "expired".** Missing / unknown / revoked / dangling /
  expired are all `"Not signed in"`. Login failures are likewise one message
  (`"That name and password don't match."`) for wrong-password *and* unknown-name.
- **`verify_password(None, raw)` still runs a full argon2 verification** against a module-level
  dummy hash before returning False. Short-circuiting on a null hash would turn login response
  time into an account-existence oracle. Do not "optimise" that branch away.
- **argon2 (`auth/passwords.py`) for the Steward password, sha256 (`auth/tokens.py`) for
  session/claim/invite tokens.** Neither may be routed through the other.
- **Bootstrap and login hold separate rate-limit buckets** (`"bootstrap"` vs `"login"`). QA
  found that sharing one let anything hammering an already-set-up instance with 409s exhaust
  the budget and lock the real Steward out of a correct-password login. Any new limited
  endpoint gets its own prefix.
- **`RateLimiter` is an in-process fixed-window singleton** (`auth/ratelimit.limiter`) whose
  counters reset on restart — accepted, documented. `conftest` resets it autouse between tests;
  a new test that exercises limits must not assume a fresh process.
- **Migration downgrades must not `batch_alter_table` a table other tables point at.** The
  batch strategy recreates the table, and the DROP fails against incoming FKs (`person` is
  referenced by `device_session`, `link_token`, `grant`, `audience_member`). SQLite 3.35+
  supports plain `ALTER TABLE DROP COLUMN` and Python 3.13 bundles 3.49 — use `op.drop_column`.
- **`conftest` builds its `TestClient` with `base_url="https://testserver"`.** The session
  cookie is `Secure`, and an http-origin client silently drops it, so every authenticated test
  would 401 for the wrong reason. Tests asserting on absolute URLs must stay scheme-agnostic.
- **`login_as()` now sets `last_seen_at` explicitly** so a freshly built test session is never
  born outside its window. Tests that want an expired session age it themselves.

## From data-model-api-core phase 1 (ORM models)

- **Never write `sa.Enum(...)` directly — use `enum_type()` from `evertold.models.base`.**
  SQLAlchemy 2.x defaults `create_constraint=False`, so `sa.Enum(X, native_enum=False,
  validate_strings=True)` emits a plain TEXT column with **no CHECK constraint**: only ORM
  writes are guarded and raw SQL can insert anything. Caught by QA, not review. The helper
  binds all three flags together so no future column can drift.
- **`journal.default_audience_id` and `entry.answered_prompt_id` are plain `String(36)`, not
  FKs** — both close a reference cycle that breaks `metadata.create_all`'s table sort, and
  SQLite cannot `ALTER TABLE ADD CONSTRAINT` after the fact. Referential integrity for these
  two is the service layer's job (phase 5); do not "restore" the FKs.
- **`UTCDateTime` raises `ValueError` on naive datetimes.** Passing `datetime.now()` anywhere
  now fails at flush with a `StatementError`. Always use `utcnow()` from `models.base`.
  Non-UTC aware values are accepted and normalised.
- **`SyncMixin.rev` defaults to 0 = "not yet stamped."** The real value comes from the phase-2
  flush listener. Any code reading `rev` must treat 0 as "unstamped", not as a valid revision.
- **`SyncOp.id` deliberately has no default** — it is the client-generated op uuid used as the
  idempotency key. Tests that construct a `SyncOp` without an id trip an SAWarning; that path
  is scope-suppressed in `test_models.py`, not globally.
- **`tests/test_models.py` builds its own in-memory engine**, the one sanctioned exception to
  the `build_engine()` rule above (schema-shape only, no app behaviour). Note it does **not**
  set `PRAGMA foreign_keys=ON`, so FK violations do not raise there — CHECK constraints do.
- **Alembic's `target_metadata` is still `None`**; phase 3 owns the v1 migration. The models
  exist but no migration reflects them yet, so `create_all` and `alembic upgrade head` produce
  different schemas until then.

## From data-model-api-core phase 6 (hardening, purge stub)

- **`jobs/purge.py::purge_expired_trash` is the only hard-delete path for entries** and is
  disabled by default (`EVERTOLD_PURGE_ENABLED=0`). Nothing schedules it in v1 — wiring it to
  APScheduler is a later, deliberate ops decision. The flag check lives *inside* the function
  so a future scheduler can call it unconditionally. The cutoff comparison is strictly `<`,
  so an entry trashed exactly at the retention edge is kept.
- **The purge commits per entry, not per batch.** QA found that a single incoming reference
  (`Prompt.about_entry_id` — reachable whenever a family answers a follow-up prompt about a
  memory that later ages out) raised `IntegrityError` and rolled back the *entire* run, so a
  scheduled job would have silently stopped purging forever. Each entry now gets its own
  transaction, its referencing pointers are cleared first (`_detach_references`), and an
  unexpected failure logs and skips that one row. **Any new FK pointing at `entry.id` must be
  added to `_detach_references`.**
- **`purge_retention_days` is bounded `1..36500`.** 0 or negative made the cutoff land on or
  after "now" — trash deleted the instant the job ran, voiding the 30-day promise on a typo —
  and an unbounded value overflowed `timedelta`. Bound any future duration setting the same way.
- **`tests/test_visibility_property.py` holds a second, independent implementation of the
  visibility rule**, written from the ARCHITECTURE prose rather than from `visibility.py`. If
  you change the predicate, change the oracle from the doc too — never by copying the SQL, or
  the two can agree while both being wrong. It asserts set *equality*, so it catches
  over-hiding as well as leaks.
- **A Steward's grant confers no reads.** Being in the default audience is what makes an entry
  visible, so most entries answer 404 (not 403) to a Steward — the 403/404 split turns on
  visibility, not on role. Corrected against the phase-6 plan's own table, which assumed 403.

## From data-model-api-core phase 5 (entry service + REST API)

- **All entry writes go through `journals/service.py`** — the MVP phase-5 sync push path
  reuses these functions, so a rule added in a router would not apply to sync. The service
  raises domain exceptions (`NotFoundError`/`ForbiddenError`/`ConflictStateError`/
  `InvalidShareTargetError`); `main._register_error_handlers` maps them to 404/403/409/400.
  Keep HTTP out of the service.
- **404 vs 403 is a security rule, not cosmetics.** Cannot *see* it → 404, everywhere,
  including on write paths. Can see but cannot *write* → 403. QA found `create_entry`
  leaking journal existence by answering 403 to a stranger; `_require_journaler` now checks
  for a grant before it will admit a journal exists. **Any new write endpoint must do the
  same** — 403 on a real id plus 404 on a fake one is an enumeration oracle.
- **Trashed entries are invisible to viewers, visible to the Journaler.** The `deleted_at`
  check lives in the *viewer branch* of `visible_entry_filter` (revised from phase 4, where
  the predicate ignored trash entirely and a viewer could still GET a trashed entry that had
  correctly vanished from the list). Callers still apply their own trash filter to choose the
  Journaler's normal-vs-trash view.
- **A nullable PATCH field over a NOT NULL column is a 500 waiting to happen.** `EntryPatch`
  must type fields optional to express "omitted", so `body` and `occurred_precision` are
  guarded by a model validator that rejects explicit nulls (422). Any future patch schema
  needs the same treatment for its NOT NULL columns.
- **`set_visibility` is replace-all and hard-deletes `EntryShare` rows.** Safe only because
  `entry_share` carries no `rev` and is not synced — this is not licence to hard-delete
  anything else. Share targets are validated: audiences must belong to the entry's journal
  (same rule as the phase-4 predicate fix), people must hold a grant.
- **Idempotent operations must not burn a rev** (double publish, double trash, no-op PATCH);
  a spurious rev pushes a phantom change to every synced client. Pinned by tests.
- **`list_entries.status` is a lifecycle selector**, not a column filter: `None` = everything
  but the trash, `draft`/`published` = that status and not trashed, `trashed` = only trash.
  Date bounds filter `occurred_start` (when the memory happened, not when it was typed) and
  drop undated entries once a bound is given.
- **`login_as()` is re-entrant** — tests that switch between people call it repeatedly, so it
  reuses an existing device session rather than colliding on the unique token hash.

## From data-model-api-core phase 4 (auth core + visibility)

- **Every read path composes `visible_entry_filter(person_id)` — never re-derive visibility.**
  Search, feeds, export, sync, and notifications all funnel through it (ARCHITECTURE §Visibility
  resolution: "implement it once, test it hard"). `tests/test_visibility.py` is the truth table;
  a change to the predicate that does not change that table is almost certainly wrong.
- **Audience joins must assert journal ownership.** QA found two cross-journal leaks in the
  predicate as originally planned: `journal.default_audience_id` (FK-less by design) and
  `entry_share.audience_id` (FK'd to `audience.id`, but not scoped to a journal) could both
  name an audience belonging to a *different* journal, exposing entries to that journal's
  members. Both subqueries now join `Audience` and require `Audience.journal_id` to match.
  **Any future query that resolves an audience id must carry the same check** — the schema
  cannot enforce it.
- **`visible_entry_filter` deliberately says nothing about `deleted_at`.** It answers WHO may
  see an entry; trash filtering is the caller's job, because a Journaler listing their own
  trash still needs visibility applied.
- **A Steward has no read privileges** — no branch in the predicate, so no private entries and
  no drafts, and standing entries only via ordinary default-audience membership. Grant *role*
  does not affect reads at all. This is a product invariant, not an oversight.
- **401s are uniform** (`"Not signed in"` for missing / unknown / revoked / dangling), so there
  is no oracle. Phase 5's rule is different: an invisible entry is **404**, a visible-but-not-
  yours write is **403**.
- **`get_current_person` is lookup-only** and must not write `last_seen_at`; sliding renewal is
  MVP phase 3. Pinned by a test.
- **`tests/factories.py` is the shared graph builder** for phases 5–6 — extend it rather than
  hand-rolling setup in each test module. `login_as()` is the only place a test learns a raw
  token, since only the hash is stored.

## From data-model-api-core phase 3 (migration, FTS5, dev seed)

- **Tests build their schema with `alembic upgrade head`, not `create_all`** (`run_migrations()`
  in `conftest.py`). That is the same path `scripts/entrypoint.sh` boots through, so drift
  between models and migration fails the suite — `test_migration_matches_metadata` is the gate.
  Env vars must be set and `get_settings.cache_clear()` called **before** `run_migrations()`,
  since `alembic/env.py` reads `get_settings()`.
- **`tests/test_models.py` is the one exception** and keeps its private in-memory `create_all`
  engine: it tests model shape, not the app path.
- **A bad database path now fails at boot, not on first request.** Migrations run before the app
  is built, so `test_boot_surfaces_error_when_*` in `test_health.py` assert against boot rather
  than a request. This matches prod, where the entrypoint restart-loops rather than serving on
  an unmigrated database.
- **The FTS5 index is external-content over `entry`** and maintained by three triggers
  (`entry_fts_ai/_ad/_au`). `_au` fires only `AFTER UPDATE OF title, body`, so touching other
  columns costs nothing. **Trashed entries stay indexed on purpose** — phase 9's search query
  filters `deleted_at`/visibility at read time. `create_all` cannot build any of this, which is
  the other reason tests migrate.
- **Any future migration must keep `downgrade()` real** — drop triggers, then `entry_fts`, then
  tables in reverse order. Reversibility is the standing safety invariant until phase 12's
  pre-migration backup lands.
- **`hash_token()` (`auth/tokens.py`) is sha256, deliberately not a password KDF** — these are
  high-entropy random secrets, so there is no dictionary attack to slow down. Argon2 is reserved
  for the Steward password. Phase 4's auth dependency reuses this function; do not re-roll it.
- **`EVERTOLD_DEV_SEED` gates a live credential** and defaults off. Its idempotency is keyed on
  `token_hash`, so changing `EVERTOLD_DEV_SESSION_TOKEN` between boots seeds a *second* Steward
  rather than replacing the first (pinned by test, documented in the README).
- **`create_app()` now has a lifespan handler.** Any future startup work belongs in `_lifespan`
  in `main.py`; note it runs on every `TestClient` context entry.

## From data-model-api-core phase 2 (sync conventions)

- **Every syncable write must go through the ORM unit of work.** `stamp_sync_columns` is a
  `before_flush` listener and only sees `session.new`/`session.dirty`, so Core `update()`,
  `delete()`, or raw `text()` DML silently writes rows with a stale `rev` — invisible to every
  client that syncs. Pinned by `test_bulk_update_statement_bypasses_stamping`. If a bulk path
  is ever genuinely needed, it must bump revs by hand.
- **The listener is registered on the sessionmaker in `db.get_engine()`, not on individual
  sessions.** `reset_engine()` builds a fresh factory, so listeners never stack; do not move
  the registration to `Session` or a request dependency.
- **`sync/revision.py` must never import `evertold.db`** — it takes sessions as arguments,
  which is what keeps `db -> sync.revision` acyclic. `db.py` imports it at module top.
- **Each object draws its own rev**, so one flush of N syncable objects consumes N revs and the
  sequence is global across tables (not per-table). Rev gaps after a rollback are expected and
  harmless; the invariant is that committed revs strictly increase.
- **Assigning a value equal to the current one does not burn a rev** (the listener's
  `session.is_modified` guard) — *except* over a column still sitting at its Python-side
  default, which SQLAlchemy does not treat as a committed baseline. That bit `restore()`, which
  now guards on `deleted_at is not None` itself. **Any future helper that "clears" a
  default-valued column needs the same guard**; the listener cannot catch this case.
- **`next_rev()` uses `scalar_one()`** so a missing `rev_counter` row raises instead of
  stamping None. Phase 3's migration must insert `RevCounter(id=1, value=0)`; until then
  `conftest._seed_rev_counter` does it for tests.
- **`db.session_scope()`** (new) is the way to get a session outside the request cycle — jobs,
  scripts, tests. It shares the factory, so the flush listener applies there too.

## From walking-skeleton phase 2 (frontend skeleton)

- **There is no `svelte.config.js`.** The current `sv` scaffold (CLI 0.16.3, SvelteKit 2.63)
  configures the adapter inside the `sveltekit()` plugin in `frontend/vite.config.ts`. Plans
  written against the older layout must be adapted, not followed literally.
- **The Tailwind entry file is `src/routes/layout.css`**, imported by `+layout.svelte` — not
  `src/app.css`. UX tokens live there as `@theme` variables; Tailwind v4 has no config file.
- **`ssr = false` and `prerender = false` in `src/routes/+layout.ts` are load-bearing.** With
  prerendering fully off, adapter-static's `index.html` fallback owns every route, which is what
  keeps the phase-3 FastAPI catch-all trivial. Re-enabling either breaks that assumption.
- **Runes mode is forced project-wide** in `vite.config.ts`. Use `$state`/`$effect`/`$props`;
  legacy stores and `$:` reactive statements will not compile outside `node_modules`.
- **All user-facing copy goes in `src/lib/strings.ts`.** Tests assert against `strings.*`, so a
  hardcoded string in a component is both a project-rule violation and a test failure waiting.
- **Keep display logic pure and separate from I/O** — `describeHealth()` (pure) vs
  `fetchHealth()` (I/O with an injectable `fetchFn`). That split is why the units need no DOM.
  There is no jsdom/`@testing-library/svelte` yet, so `.svelte` components are untested until
  Playwright arrives in phase 3; component behaviour must be verified there.
- **Deliberate deferral:** `fetchHealth()` does no response-shape validation, so a malformed
  payload throws a `TypeError` inside `describeHealth`. The page's `.catch()` turns that into the
  kind error copy, so the UX invariant holds. Add runtime validation (e.g. a schema check) when
  real endpoints land — not before, and do not "fix" it by weakening the error state.
- **The `justfile` gate is now two-stack:** `check: lint-api test-api lint-web test-web`.
  Phase 3 appends e2e to it. Never hand-fix Prettier/ESLint formatting — run `just fix-web`.

## From walking-skeleton phase 3 (production serving + e2e)

- **`_spa_response()` in `backend/src/evertold/main.py` is a security boundary.** The traversal
  guard is `candidate.resolve().is_relative_to(static_dir.resolve())` plus `is_file()`. Never
  serve a path that skips it, and never swap in `StaticFiles(html=True)` (it 404s deep links
  instead of falling back, which breaks client-side routing).
- **Blank env vars are not unset.** pydantic-settings turns `EVERTOLD_STATIC_DIR=""` into
  `Path(".")`, which silently mounted the backend's own working directory — the source tree
  became servable over HTTP. `Settings` now has a `field_validator` mapping blank/whitespace to
  `None`. Apply the same treatment to any future optional `Path` setting.
- **A misconfigured static dir degrades, it does not crash.** `create_app()` refuses to mount a
  `static_dir` that is not a directory, and `_spa_response` 404s when `index.html` is missing —
  `FileResponse` only validates paths at send time, so an unchecked path raises from inside
  Starlette. The API stays up either way.
- **API paths are matched case-insensitively and after stripping leading slashes**
  (`_is_api_path`), so `/API/health` and `//api/nope` cannot fall through to the SPA shell.
- **The SPA catch-all only exists when `static_dir` is set.** `just dev-api` stays API-only and
  404s unknown paths; tests pin both modes. Anything added to `create_app()` must keep that split.
- **E2E runs against uvicorn serving the built SPA, never `vite dev`** — the point is exercising
  the production code path. `just test-e2e` depends on `build-web`, so a stale build cannot pass.
- **A deep link to an undefined route correctly renders SvelteKit's own 404**, because the server
  returns the shell (200) and the client router decides. Do not "fix" that by making the server
  404 — assert HTTP 200 + shell booted instead, as `e2e/health.spec.ts` does.
- **Playwright config uses absolute paths** derived from `import.meta.url` for
  `EVERTOLD_STATIC_DIR`/`EVERTOLD_DATA_DIR`, so the webServer works regardless of launch dir.
- **Playwright artifacts must stay out of lint**: `test-results/` and `playwright-report/` are in
  `frontend/.gitignore` (ESLint reads it) and `frontend/.prettierignore`.
- One symlink-escape test is skipped on Windows (needs symlink privilege); it should run on the
  Linux NAS and in CI.

## From walking-skeleton phase 4 (containerization)

- **`EVERTOLD_DATA_DIR` and the compose volume must change together.** `.env` sets the path,
  `docker-compose.yml` mounts `./data:/data`. Any other value writes the journal into the
  container's ephemeral layer — it works until the container is recreated, then every entry is
  gone. Both files carry a warning comment; keep them in sync.
- **Migrations run at boot** via `scripts/entrypoint.sh` (`alembic upgrade head`, then uvicorn).
  Safe only while migrations are empty/reversible. **Phase 12 must add the pre-migration SQLite
  backup before any non-empty migration ships** — that is the standing safety invariant.
- **`set -e` in the entrypoint means a failed migration stops the boot** and, with
  `restart: unless-stopped`, the container restart-loops. That is intended: never serve on an
  unmigrated database. Do not "fix" it by ignoring the migration exit code.
- **The entrypoint uses `uv run --no-sync`** — the image is synced at build time and the runtime
  container must never touch the network or mutate its venv.
- **`.dockerignore` must keep excluding `**/data` and `*.db*`.** Without it a developer's local
  `backend/data/evertold.db` gets baked into the image.
- **The Dockerfile's two-step `uv sync`** (`--no-install-project` on the lockfile-only layer,
  then a full sync after `COPY backend/ ./`) is the dependency-cache pattern; reordering those
  COPYs silently destroys layer caching.
- **Docker was never executed during phases 1–4** (not installed on the dev machine).
  `bash scripts/compose-smoke.sh` on the NAS is the first real validation of the image —
  run it before trusting the deploy path.
- The container currently runs as **root** and has no `USER` directive. Phase 12's backup
  sidecar will need matching access to root-owned files under `./data`; decide on a non-root
  user then, not piecemeal.

## Notes from offline-pwa-sync phase 5 (conflict UX) — deferred hardening

- **Conflict resolution `keepOne` now validates its `keeping` id** — it throws (caught by the
  resolution screen's `act()`, shown as the generic error) rather than silently falling into the
  "keep the copy" branch on an unrecognized id. Keep that guard; it protects the one code path
  where a wrong id would rewrite/trash the wrong memory.
- **Deferred (multi-device TOCTOU):** if `pair.kept` is trashed by another device's sync between
  `pendingConflicts()` listing and the writer tapping "keep the other one," `keepOne(other)`
  promotes the copy's text onto the now-trashed original, so the writer's kept choice lands in
  the 30-day trash silently. It is **non-destructive and recoverable** (soft-trash only), which
  is why it was not fixed under the unattended queue run — proper recovery is a design decision
  (restore the original, or re-route to keep-both), not a one-line guard. A characterization test
  documents the current behaviour (`conflicts.test.ts` → "promotes text onto an original trashed
  in between (TOCTOU)"). Fix it when conflict UX gets a deliberate revisit; conflicts are rare by
  design (single-writer reality) so this is low-priority but real.

## From viewer-experience phase 7 (End-to-end simulation)

- **KNOWN DEFECT — a device can conflict with itself, and the newer text loses.** Found by
  `viewer-family-loop.spec.ts` on `mobile-iphone`, reproduced with push-level tracing. When a
  second edit to one entry is enqueued while the first is still in flight, `enqueue` cannot
  coalesce (the queued row is `claimed`, and mutating a claimed row would let `ack` delete a
  payload the server never saw), so it queues a fresh op — and that op takes its `base_rev` from
  the mirror, which the in-flight op has already moved the server past. The server's rule is
  `entry.rev != op.base_rev → conflict copy`, so the **later** text becomes a `private` + `draft`
  conflict copy and the **earlier** text stays live. Publish then ships the earlier version.
  Observed shape: two rows, same title, one `body: ""` published and one carrying the real body
  as a draft. Reachable by an elder, not just by a test — type a title, tab to the body (blur
  flushes and pushes), type the body: on a slow connection the second op is queued while the
  first is in flight. `enqueue`'s own docstring names this hazard ("let the device conflict with
  *itself*") and relies on coalescing to prevent it; coalescing is exactly what is skipped here.
  Nothing is lost (the text is in the conflict copy, and the conflict notice fires) but the
  family reads an empty story, and a one-person single-box edit should never produce a
  "two versions" screen. **Fix belongs in `ack`**: when a push settles `applied`, refresh the
  `base_rev` of any still-queued unclaimed ops for that entity to the rev the server just
  returned — that is literally "the rev this device last saw from the server", and it keeps the
  cross-device check intact (a `conflict` response must *not* refresh). Out of scope for phase 7,
  which is an e2e/docs phase; it needs its own plan and sync test matrix.
- **e2e helpers must not provoke it.** `e2e/viewer.ts::writeStory` writes the body first, waits
  for "Shared ✓", then the title, waiting "Saving…" → "Shared ✓". The second wait is not
  belt-and-braces: the chip belongs to the whole entry, so after the body settles it already
  reads "Shared ✓" and a single assertion would pass against the previous save.
- **Cross-context hand-offs wait on a fresh load, never a timeout.** `e2e/viewer.ts::reloadUntil`
  is the rule: the mirror-backed screens (`/feed`, `/journals/[id]`, `/read/[id]`, `/ask`) read
  once per mount, so a pull landing after first render never reaches the DOM on its own.
- **Revocation has no dedicated control and produces no tombstone.** The only way a Steward can
  take a Viewer's access away is removing them from the journal's standing audience on
  `/admin/audiences`; that changes no entry's `rev`, so an incremental pull revisits nothing and
  an open tab keeps stale mirror rows. Server-checked surfaces (the bell, the answered-ask link)
  go quiet immediately; the mirror only empties on a cursor-0 re-mirror. Both halves are asserted
  in `viewer-no-leak.spec.ts`.
- **A Viewer cannot be given a second journal through any surface** (`create_viewer` makes the
  grant with the person, link reissue copies the payload it already had, no add-grant endpoint).
  The journal switcher and the `/ask` journal picker are therefore unreachable in e2e, which is
  why `a11y.spec.ts` does not scan them.
- **KNOWN DEFECT — a failed *refresh* after a successful send reads as a failed send.** Found by
  the phase-7 QA pass. `(viewer)/ask/+page.svelte::send` and `(journaler)/questions/+page.svelte::compose`
  both do `await askQuestion(...)` / `await composePrompt(...)` and then `await refresh(...)`
  inside the one call `PromptComposer::submit` wraps in a single `try`. The composer cannot tell
  the two apart, so a throwing refresh (a Dexie read) shows `composeFailed` and keeps the typed
  words — correct when the send failed, wrong here: the question was already written, and a user
  who believes the error and retries composes a duplicate. On `/ask` it is worse, because `sent`
  has already flipped: the page renders "Sent" and "Something went wrong" at the same time. The
  fix is to make the refresh non-fatal in both callers, the way `refreshAsked`'s own secondary
  read already is (`listAsks().catch(() => [])`) — one shared shape, so fix it once. Characterized
  (not asserted correct) by `askPage.svelte.test.ts` → "a refresh failure right after a successful
  send is not the same as the send failing" and `questionsPage.svelte.test.ts` → "a refresh failure
  right after composing successfully reads as the compose having failed".
