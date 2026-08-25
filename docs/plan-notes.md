# Notes for future plans

## From quiet-autosave-announcements (the sr-only save live region)

- **`EntryEditor.svelte.test.ts`'s mocked `$lib/sync/engine` (`syncNow` a no-op) means the
  `'shared'` chip state is never naturally reachable** — `patchEntry`'s outbox op is enqueued but
  never acked, so `isPending()` stays `true` and `chipFor` can only resolve to `'local'`. To
  exercise `'shared'` in this harness, manually `ack()` every outbox op for the entity (the first
  save always enqueues **two** — `ensureEntryId` → `createEntry`'s `create` op, then `saveFn`'s
  own `patchEntry` `update` op, even on the very first save) and then invoke the captured
  `engine.subscribe` listener yourself (`vi.mocked(engine.subscribe).mock.calls.at(-1)?.[0]`) —
  that's the effect that notices a landed sync and re-asks `chipFor`. See
  `EntryEditor.svelte.test.ts` › "announces the shared outcome once the outbox item is actually
  acknowledged". A plan asserting chip/announcement text against `'shared'` needs this, not a
  plain input+blur+waitFor.
- **A Svelte 5 `$state` that's a reducer over its own previous value (fed back via `untrack`
  inside its own `$effect`) trips `eslint-plugin-svelte`'s `svelte/prefer-writable-derived`** —
  the rule pattern-matches `$state` + a writing `$effect` and can't see it isn't representable as
  `$derived`. Use a targeted `// eslint-disable-next-line svelte/prefer-writable-derived` with a
  one-line rationale rather than restructuring the state (established here in
  `EntryEditor.svelte`'s `announcement` state; repo already had other precedent for this class of
  targeted disable before this plan).

## From public-private-questions phase 5 (rendering the family's questions)

- **Any `$effect` that re-reads mirror data on `engine.subscribe` needs a `refreshToken` guard**,
  not just a `personId`/entity-not-null check. Two async reads (the initial load and a sync tick,
  or two sync ticks back to back) can resolve out of order; without a token, whichever call
  *finishes* last wins even if it was *issued* first, silently showing stale data. Established by
  `ReactionBar.svelte`/`ReactionSentences.svelte`, now also `(viewer)/read/[id]/+page.svelte` and
  `(viewer)/ask/+page.svelte`. A plan adding a new mirror-backed, sync-refreshed section should
  use this pattern from the start rather than add it after QA finds the race.
- **The two known phase-4 sync gaps (rev-cursor staleness on a late trash/narrow, and purge
  resurrecting a withdrawn follow-up — see the top of
  `plans/public-private-questions/public-private-questions-phase-05.md`) were deliberately left
  unfixed and are now user-visible**, since phase 5 is the first thing that renders mirrored
  public questions at all. Both are pinned as tests documenting current (wrong) behavior in
  `backend/tests/test_sync_public_prompts.py`, not fixed. Any future plan touching `Prompt.rev`
  stamping, the pull sweep's withdrawal logic, or `jobs/purge.py::_detach_references` should read
  that note before assuming the current behavior is intentional.

## From viewer-becomes-journaler phase 3 (the foreground refresh)

- **Reactive holders that feed Dexie must use `$state.raw`, never plain `$state`.** A plain
  `$state` deep-proxies the object it holds, and IndexedDB cannot structured-clone a Proxy —
  so a value read back out of `$lib/boot/authState.svelte.ts` and handed to `rememberAuth`
  threw `DataCloneError` inside `refreshIdentity`'s deliberately silent catch: the refresh did
  nothing at all, forever, while boot kept working. Pinned by
  `frontend/src/lib/boot/authState.test.ts`. Any future rune-held value that can reach Dexie,
  `postMessage`, or the outbox is bound by the same rule.
- **`refreshIdentity()` is silent on every failure by design** (it matches `routeAfterClaim`'s
  precedent: a background failure must never blank a working app). That silence hid the bug
  above, and it will hide the next one. A plan adding a new failure mode to `identity()` should
  say explicitly whether it is one the refresh may swallow.
- **The foreground refresh never navigates.** It updates `authState`; the shells derive their
  cross-links from it and `guardShell` re-runs at the next navigation. A plan that wants a
  refresh to _route_ somebody is changing this contract, not extending it — bouncing an elder
  out of the entry they are reading is the worse failure.
- **Seeding module state from Dexie must re-check after the await, not only before it.** Both
  shells' `onMount` seeds read `authState.current === null` synchronously and then await
  `readAuth(db)`; without a second check on the far side of that await, a boot `identity()`
  landing in the gap gets overwritten by the older cached row and a tab the elder can already
  see disappears again.
- **e2e: window focus fires a real `visibilitychange`.** Navigating one Playwright context's
  page while another context sits open triggers a genuine foreground refresh there, consuming
  `refreshIdentity`'s 60s throttle before a test's own synthetic dispatch. A spec that needs the
  dispatch to be the first refresh must do its setup through `page.request.*` (no navigation) —
  see `frontend/e2e/viewer-promotion.spec.ts::promoteViaApi`.
- **`frontend/build` is what Playwright serves.** The e2e webServer has no build step, so a
  source edit is invisible to e2e until `npm run build` runs. Always rebuild between editing and
  re-running a spec.

## From viewer-becomes-journaler phase 2 (claiming with a session already in hand)

- **`api/auth.py::claim`'s re-claim revocation has a known, unfixed race**: two concurrent
  claims of two _different_ links for the same person on the same browser (two tabs, a
  double-tap that fires before the first response lands) can both read the pre-race session
  as `existing` before either commits, so each mints its own new `DeviceSession` — the "one
  live session after re-claim" invariant only holds for sequential re-claims. Reproduced
  deterministically in `backend/tests/test_claim_api.py::test_concurrent_reclaim_of_two_different_links_can_mint_two_live_sessions`.
  Not fixed because the fix is a design call (serialize on person id? a unique-active-session
  constraint?) nobody has made yet. Any future plan touching this route's session handling
  should account for it rather than assume the sequential-case tests cover concurrency too.

## From nas-testing-checkpoints phase 5 (checkpoint transport to/from the NAS)

- **Any new script that runs `docker`/`docker compose` on the NAS over ssh needs `sudo -n`
  against an absolute docker path**, not just `nas-deploy.ps1`. DSM's `/var/run/docker.sock`
  is root-only and a non-login ssh shell has no Container Manager bin dir on PATH -- both
  constraints apply to every remote docker call, established by `nas-update.sh` and
  `nas-deploy.ps1` and re-confirmed here for `nas-checkpoint.ps1`. A plan that specifies a
  bare `docker compose ...` for a new NAS script is under-specified; add `-DockerBin`/
  `-NoSudo` params mirroring `nas-deploy.ps1`'s `EVERTOLD_NAS_DOCKER`/`EVERTOLD_NAS_SUDO`.
- **justfile variadic recipes must forward extra args via `"$@"`, never `{{args}}`.** A
  pinned test (`test_checkpoint_cli.py::test_justfile_variadic_recipes_preserve_argument_
quoting`) enforces this: `{{args}}` splices unquoted, so a flag value with spaces (e.g.
  `--note "two words"`) gets re-split by the shell. If the target script needs a named flag
  (not a bare positional) for the recipe's first parameter, place that flag immediately
  before `"$@"` (e.g. `-Name "$@"`) rather than trying to `shift`/slice positional args in
  POSIX `sh` -- the flag binds to the first forwarded token and the rest parses normally.
- **The repo-root `.env` is not a safe source for a local/dev-box path override.** It's the
  same file `sync-env-to-nas.ps1` ships to the NAS, so `EVERTOLD_DATA_DIR` there defaults to
  the _container's_ mount path (`/data`). Any script that parses that file for a local
  override needs to discard a POSIX-absolute value rather than resolving it into a literal
  `/data/...` Windows path (see `Get-LocalDataOverride` in `scripts/nas-checkpoint.ps1`).
