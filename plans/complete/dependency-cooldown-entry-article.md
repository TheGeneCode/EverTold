# Plan: Close ENGINEERING-IMPROVEMENTS #20 (dependency cooldown) and #21 (shared entry article)

## Context
`docs/ENGINEERING-IMPROVEMENTS.md` has two open items. #20: nothing delays a freshly published
npm/PyPI release before it can land in the bundle or image, so a hijacked release is pulled the
same day. #21: the Journaler reading page and the Viewer reading page copy the same load effect,
article header/body markup and `saveAsFile` export, and the copies have already drifted. This plan
closes both and leaves `ENGINEERING-IMPROVEMENTS.md` with no open items.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| npm project config | `frontend/.npmrc` (only `engine-strict=true` today) |
| Dependabot entries (5: github-actions, uv, npm, docker, docker-compose) | `.github/dependabot.yml` |
| uv config (only `[tool.uv.sources]` today, line ~117) | `backend/pyproject.toml` |
| Mirror lookup | `getEntry(entryId: string): Promise<MirrorEntry \| undefined>` in `#lib/sync/entries.ts` |
| Heading/date/badge display | `entryHeading`, `memoryDateSummary`, `entryBadge` in `#lib/journaler/entryDisplay.ts` |
| Highlighted body | `#lib/components/HighlightedBody.svelte` (props `text`, `query`, `testId`) |
| Single-entry export | `downloadArchive`, `entryExportUrl` in `#lib/api/export.ts` |
| Page-wiring test pattern (fake-indexeddb mirror + `$app/*` mocks) | `frontend/src/lib/viewer/readPage.svelte.test.ts` |
| Test factories | `makeEntry`, `makeJournal` in `#lib/sync/test-helpers.ts`; `putEntry` in `#lib/sync/mirror.ts` |
| Journaler page | `frontend/src/routes/(journaler)/entries/[id]/+page.svelte` (150 lines) |
| Viewer page | `frontend/src/routes/(viewer)/read/[id]/+page.svelte` (269 lines) |
| Archive for closed items | `docs/archive/ENGINEERING-IMPROVEMENTS-2026.md` |

## Approach
**#20** is three config edits. Verified on this machine before writing the plan: local npm 11.12.1
lists `--min-release-age <days>` under `npm install --help`. A trial `uv lock` (uv 0.13.8) with
`exclude-newer = "7 days"` writes `exclude-newer-span = "P7D"` under `[options]` in `uv.lock`, and
`uv lock --check` passes right afterwards. Because the span is stored rather than a fixed date,
`uv sync --locked` in CI does not go stale as days pass. The trial relock **downgraded two
packages** released in the last 7 days (`filelock 4.3.2 → 4.3.1`, `hypothesis 6.170.23 → 6.170.17`).
That is expected and correct: commit the relocked `uv.lock`. `npm ci` (CI, Dockerfile) and
`uv sync --frozen` (Dockerfile) never re-resolve, so the cooldown only affects `npm install`,
`uv lock` and Dependabot, which are exactly the places a new release comes in. Override for an
urgent security fix: `npm install --min-release-age=0 <pkg>` and
`uv lock --upgrade-package <pkg> --exclude-newer-package <pkg>=false`. Both go in comments next to
the settings. The same gap in sibling repos is out of scope for this plan.

**#21** pulls out the shared parts. The two pages do **not** put things in the same order: the
Journaler page goes body → reactions → Edit → print/save → trash, and the Viewer page goes
body → print/save → reactions → family questions → Ask. One component with fixed slots would
force one page's order on the other, which would be a UX change. So the plan creates two
components and one helper:
- `EntryArticle.svelte`: the `<article>` wrapper with the sparked-by line, heading (optional
  badge), date and body, plus a `children` snippet for each page's own content.
- `EntryKeepsakeActions.svelte`: the print and save-as-file buttons. It owns `saveAsFile` and
  `exportError`.
- `loadEntryForPage()`: one async helper for the "no id / miss / failure → null" lookup.

Every existing `data-testid` keeps its exact value, because e2e specs depend on them: `entry-read`,
`entry-body-read`, `viewer-entry-read`, `viewer-entry-sparked`, `viewer-entry-occurred`,
`viewer-entry-body`, `entry-print`, `entry-export`, badge testids, and the loading/error testids.
They are passed in as props, not derived from a prefix, because the existing names do not follow
one pattern (`entry-body-read` vs `viewer-entry-body`). Renaming them would mean editing ~14 e2e
files for no user benefit. The one deliberate markup change: the heading row is always the
Journaler's flex wrapper with `mt-1`, so the Journaler heading moves down 4px and the two pages
stop drifting.

Rejected:
- A `.svelte.ts` rune class for loading, as the item suggested. The Viewer page chains journal,
  auth and family-question loads off the result, so a plain promise-returning helper composes
  better than reactive state.
- Fixing the stale-response race when `page.params.id` changes while a lookup is in flight. This
  bug is already in both pages, so changing it here would be a behaviour change; leave it as is
  (see Out of scope).

## Implementation Steps
**Model profile:** 0 opus · 7 sonnet · 0 haiku

### Step 1 — npm and Dependabot cooldown
**Model:** sonnet — small config edits with exact text given.

`c:\Users\localuser\dev\evertold\frontend\.npmrc`: keep `engine-strict=true`. Add these lines (npmrc
comments use `#` or `;` on their own line, never inline):
```
# Supply-chain cooldown: `npm install` / `npm update` will not pick a version published < 7 days
# ago, so a hijacked release is usually yanked before it can land. `npm ci` never re-resolves.
# Needs npm >= 11.10. Urgent security fix: `npm install --min-release-age=0 <pkg>`.
min-release-age=7
```

`c:\Users\localuser\dev\evertold\.github\dependabot.yml`: add to **each** of the five `updates:`
entries, directly after `schedule:`:
```yaml
    cooldown:
      default-days: 7
```
Put one comment above the first entry (after `updates:`):
`# cooldown: version-update PRs wait 7 days after a release (security updates are exempt).
# Mirrors frontend/.npmrc min-release-age and backend/pyproject.toml [tool.uv] exclude-newer.`

### Step 2 — uv exclude-newer and relock
**Model:** sonnet — config edit plus a lock regeneration that has to be checked.

`c:\Users\localuser\dev\evertold\backend\pyproject.toml`: add a `[tool.uv]` table **directly above** the
existing `[tool.uv.sources]` table:
```toml
[tool.uv]
# Supply-chain cooldown: `uv lock` ignores distributions uploaded < 7 days ago. Stored in uv.lock
# as `exclude-newer-span`, so `uv sync --locked` does not go stale over time. Git sources
# (genekit) are not affected. Urgent security fix:
# `uv lock --upgrade-package <pkg> --exclude-newer-package <pkg>=false`.
exclude-newer = "7 days"
```
Then run `cd backend && uv lock` and confirm:
- `uv.lock` `[options]` contains `exclude-newer-span = "P7D"`.
- `uv lock --check` passes.

Expect a few packages released in the last 7 days to go back a version (filelock and hypothesis
did on 2026-12-03). Commit that. Run `uv sync` so the local venv matches.

### Step 3 — `loadEntryForPage` helper
**Model:** sonnet — tiny pure-async function, unit-tested.

Create `c:\Users\localuser\dev\evertold\frontend\src\lib\journaler\entryPage.ts`. It goes next to
`entryDisplay.ts`, which both roles already import.
```ts
import type { MirrorEntry } from '#lib/sync/db.ts';
import { getEntry } from '#lib/sync/entries.ts';

/**
 * The reading pages' lookup. A miss means "not in this device's mirror", which covers gone,
 * never-visible and not-pulled-yet alike. A missing id or a failed read is folded into the same
 * `null`: each page shows its own kind copy and never crashes, because following an old link
 * is not a mistake.
 */
export async function loadEntryForPage(id: string | undefined): Promise<MirrorEntry | null> {
	if (!id) return null;
	try {
		return (await getEntry(id)) ?? null;
	} catch {
		return null;
	}
}
```

### Step 4 — `EntryArticle.svelte` and `EntryKeepsakeActions.svelte`
**Model:** sonnet — markup moved from two named files; the testid contract below is exact.

Create `c:\Users\localuser\dev\evertold\frontend\src\lib\components\EntryArticle.svelte`:
- Imports: `type { Snippet } from 'svelte'`, `HighlightedBody from '#lib/components/HighlightedBody.svelte'`,
  `{ entryBadge, entryHeading, memoryDateSummary } from '#lib/journaler/entryDisplay.ts'`,
  `type { MirrorEntry } from '#lib/sync/db.ts'`.
- Props (`interface Props`, read with `$props()`):
  - `entry: MirrorEntry`
  - `query: string`: the search words, passed to `HighlightedBody`.
  - `sparkedByLabel: string`: the Journaler passes `strings.prompts.answeringHeading`, the Viewer
    passes `strings.viewer.readSparkedBy`. The copy differs on purpose (second person vs third).
  - `showBadge?: boolean = false`: only the Journaler shows draft/private/custom badges.
  - `testIds: { article: string; body: string; sparked?: string; occurred?: string }`
  - `children: Snippet`: each page's own content, rendered after the body.
- `const badge = $derived(showBadge ? entryBadge(entry) : null);`
  `const occurred = $derived(memoryDateSummary(entry));`
- Markup, in this order. It is the union of the two pages' current markup:
  `<article class="mt-4" data-print="entry" data-testid={testIds.article}>`
  - `{#if entry.answered_prompt_text}`: `<p class="text-neutral-600" data-print="question" data-testid={testIds.sparked}>{sparkedByLabel} <span class="italic">{entry.answered_prompt_text}</span></p>`.
    Move the Viewer's "question that sparked it" comment onto this block.
  - `<div class="mt-1 flex flex-wrap items-baseline gap-3"><h1 class="text-2xl font-semibold">{entryHeading(entry)}</h1>{#if badge}<span class="no-print rounded-full bg-neutral-200 px-3 py-1 text-base text-neutral-800" data-testid={badge.testId}>{badge.label}</span>{/if}</div>`
  - `{#if occurred}<p class="mt-1 text-neutral-600" data-print="date" data-testid={testIds.occurred}>{occurred}</p>{/if}`
  - `<div data-print="body"><HighlightedBody text={entry.body} {query} testId={testIds.body} /></div>`
  - `{@render children()}`
  - `</article>`
- An `undefined` `data-testid` leaves the attribute off in Svelte 5, so the Journaler's DOM
  gains no new testids.

Create `c:\Users\localuser\dev\evertold\frontend\src\lib\components\EntryKeepsakeActions.svelte`:
- Props: `entryId: string`.
- Move the script verbatim from either page: `let exportError = $state('')` and
  `async function saveAsFile()`, which calls `downloadArchive(entryExportUrl(entryId), 'memory.zip')`
  and sets `exportError = strings.errors.generic` on failure. Imports:
  `{ downloadArchive, entryExportUrl } from '#lib/api/export.ts'`, `{ strings } from '#lib/strings.ts'`.
- Markup: the current `<div class="no-print mt-6 flex flex-col gap-3">` block, unchanged
  (testids `entry-print`, `entry-export`, the `role="status"` error line), with its existing
  "print keepsake actions" comment.

### Step 5 — Journaler page uses the shared pieces
**Model:** sonnet — mechanical swap; e2e specs back it up.

`c:\Users\localuser\dev\evertold\frontend\src\routes\(journaler)\entries\[id]\+page.svelte`:
- The `$effect` becomes:
  ```ts
  $effect(() => {
  	void loadEntryForPage(page.params.id).then((found) => {
  		if (found === null) failed = true;
  		else entry = found;
  	});
  });
  ```
  Remove the miss comment; it now lives on the helper.
- Delete `badge`, `occurred`, `exportError`, `saveAsFile`, and the now-unused imports
  (`HighlightedBody`, `downloadArchive`, `entryExportUrl`, `entryBadge`, `entryHeading`,
  `memoryDateSummary`, `getEntry`). Keep `trashEntry`, `trash()`, `error`, `q`.
- Markup in `{#if entry}`:
  `<EntryArticle {entry} query={q} sparkedByLabel={strings.prompts.answeringHeading} showBadge testIds={{ article: 'entry-read', body: 'entry-body-read' }}>`.
  The children are, in today's order:
  1. `<ReactionSentences entryId={entry.id} />`
  2. the Edit link
  3. `<EntryKeepsakeActions entryId={entry.id} />`
  4. the trash block with its §12 comment

  Leave the `{:else if failed}` and `{:else}` branches unchanged.

### Step 6 — Viewer page uses the shared pieces
**Model:** sonnet — mechanical swap, but the race-token logic must not change; existing page
tests back it up.

`c:\Users\localuser\dev\evertold\frontend\src\routes\(viewer)\read\[id]\+page.svelte`:
- The first `$effect` becomes:
  ```ts
  $effect(() => {
  	loadEntryForPage(page.params.id)
  		.then(async (found) => {
  			if (found === null) {
  				failed = true;
  				return;
  			}
  			entry = found;
  			const [journal, auth] = await Promise.all([cachedJournal(found.journal_id), readAuth(db)]);
  			writerName = journal?.journaler_display_name ?? '';
  			personId = auth?.person_id ?? null;
  			await refreshFamilyAsked(found.id, writerName, personId);
  		})
  		.catch(() => (failed = true));
  });
  ```
  Keep the outer `.catch`: the journal, auth and question loads can still reject. Do not touch
  `familyAskedToken`, `refreshFamilyAsked`, the `engine.subscribe` effect, `ask()` or any of
  their comments.
- Delete `occurred`, `exportError`, `saveAsFile` and the unused imports (`HighlightedBody`,
  `downloadArchive`, `entryExportUrl`, `entryHeading`, `memoryDateSummary`, `getEntry`).
- Markup in `{#if entry}`:
  `<EntryArticle {entry} query={q} sparkedByLabel={strings.viewer.readSparkedBy} testIds={{ article: 'viewer-entry-read', body: 'viewer-entry-body', sparked: 'viewer-entry-sparked', occurred: 'viewer-entry-occurred' }}>`.
  The children are, in today's order:
  1. `<EntryKeepsakeActions entryId={entry.id} />`
  2. `<ReactionSentences … />` with its "Ungated" comment
  3. the family-questions section
  4. the `canAsk` ReactionBar / Ask block

  Leave the missing and loading branches unchanged.

### Step 7 — Tests, then close both items in the docs
**Model:** sonnet — tests from the table below, then moving doc sections.

Write the tests in the Tests table. Then:
- Move `### 20.` and `### 21.` out of `c:\Users\localuser\dev\evertold\docs\ENGINEERING-IMPROVEMENTS.md`
  to the top of the item list in `c:\Users\localuser\dev\evertold\docs\archive\ENGINEERING-IMPROVEMENTS-2026.md`
  (just below the intro paragraph). Put 21 above 20, add ` — DONE (<today>)` to each heading, and
  drop the `<!-- sweep:fp=… -->` markers *only if* the sweep tool doesn't need them to stay
  deduplicated. Check `~/.claude/scripts/archive_backlog.py` for how it treats them, and keep
  them if unsure.
- Add one "Resolution:" line under each archived item:
  - #20: the three settings, the override commands, and the uv relock downgrades.
  - #21: the two components and the helper, and why there are two components (the pages order
    their content differently).
- In `ENGINEERING-IMPROVEMENTS.md`, `## Open` keeps a single line `_None._`. "Next item number"
  stays 22.
- Lasting lessons live in code: the comments added in Steps 1–4. No CLAUDE.md change.

## Tests
Fixture/setup files: `#lib/sync/test-helpers.ts` (`makeEntry`), `#lib/components/test-setup.ts`
(existing component setup). Mock `#lib/sync/entries.ts` / `#lib/api/export.ts` with `vi.mock`.

| Test | File | Setup | Expected |
|---|---|---|---|
| returns the entry on a mirror hit | `frontend/src/lib/journaler/entryPage.test.ts` | `getEntry` mocked → `makeEntry()` | resolves to that entry |
| miss → null | same | `getEntry` → `undefined` | `null` |
| missing id → null, no lookup | same | `id = undefined` and `''` (parametrized) | `null`; `getEntry` not called |
| read failure → null, never throws | same | `getEntry` rejects | resolves `null` |
| renders heading, date, highlighted body with given testids | `frontend/src/lib/components/entryArticle.svelte.test.ts` | mount with `makeEntry({ title: 'Kitchen', body: 'the old kitchen' })`, `query: 'kitchen'`, viewer testIds, children snippet via `createRawSnippet` | `viewer-entry-read`, `viewer-entry-body` present; a `<mark>` exists in the body; children rendered inside the article |
| sparked-by line only when a prompt sparked it | same | `answered_prompt_text: null` vs `'Where did you grow up?'` | absent vs present with `sparkedByLabel` text |
| badge only when `showBadge` | same | draft entry, `showBadge` false vs true | `badge-draft` absent vs present |
| no stray testids when optional ids omitted | same | Journaler testIds (no `sparked`/`occurred`) with a sparked entry | no `[data-testid="undefined"]`; the sparked `<p>` has no `data-testid` attribute |
| save-as-file calls the single-entry export | `frontend/src/lib/components/entryKeepsakeActions.svelte.test.ts` | `downloadArchive` mocked resolve; click `entry-export` | called with `(entryExportUrl('e1'), 'memory.zip')`; no status line |
| export failure shows kind copy, retry clears it | same | first call rejects, second resolves | `strings.errors.generic` shown in `role=status`, then gone after the second click |

The existing `frontend/src/lib/viewer/readPage.svelte.test.ts` (8 cases, including the two race
cases) must stay green with no edits. It is the wiring check for Step 6.

## Verification
- `cd backend && uv lock --check`: the lock matches `exclude-newer = "7 days"`.
- `cd frontend && npm config get min-release-age`: prints `7`.
- `cd frontend && npm ci`: no `Unknown project config "min-release-age"` warning.
- `just check-fast`: lint + unit tests, both stacks.
- `just check-e2e-smoke e2e/journaler-trash.spec.ts e2e/viewer-family-loop.spec.ts e2e/reactions.spec.ts e2e/search.spec.ts`.
  These cover the Journaler page (badge, edit, trash), the Viewer page (sparked/occurred, Ask),
  reactions on both pages, and `?q=` highlighting.
- `just test-matrix-fast`: not required. No shared layout, `app.css` or `src/lib/shell/` changes.
  The 4px heading shift is local to one page.
- `just test-api-ops`: not required. `.github/dependabot.yml` is not deploy config, and the
  Dockerfile is untouched.
- Smoke, after push (human): GitHub → Insights → Dependency graph → Dependabot shows no config
  error for any of the five entries.

## Out of scope
- Same cooldown in sibling repos (potd ENGINEERING #6): one `/deps` pass there.
- The id-change race in both reading pages: a slow lookup for an old `page.params.id` can land
  after the new one. This plan does not change the behaviour. File it in `docs/BACKLOG.md` if
  wanted.
