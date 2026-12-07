# Plan: Shared shell body and bottom bar (ENGINEERING-IMPROVEMENTS #22)

## Context
The Journaler and Viewer shells each carry a byte-for-byte copy of the bottom region: the
`<main>` padding that consumes `--bottom-bar`, the fixed container measured by
`reserveBottomBarSpace`, the safe-area inset, the §14 help footer (phone / no-phone branches)
and its `fetchHelpContact()` call, and the 200%-font-scale tab grid. Every tab anchor also
repeats the same 120-character class string and the same 10-line `<svg>` wrapper (9 copies).
An accessibility fix to one shell must currently be hand-copied to the other; after this
change it lands once.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Journaler shell (bottom region at lines 164–339, help fetch 104–109) | `frontend/src/routes/(journaler)/+layout.svelte` |
| Viewer shell (bottom region at lines 182–317, help fetch 72–77) | `frontend/src/routes/(viewer)/+layout.svelte` |
| Bottom-bar measurement action | `#lib/shell/bottomBar.ts` → `reserveBottomBarSpace(node: HTMLElement)` |
| Sticky header (reads `--bottom-bar`, 10rem fallback) | `#lib/shell/stickyHeader.ts` (unchanged) |
| Help contact API + type | `#lib/api/auth.ts` → `fetchHelpContact(): Promise<HelpContact>`, `type HelpContact = { steward_name: string; phone: string \| null }` |
| Copy | `#lib/strings.ts` → `strings.journaler.needHelpCall(name)`, `strings.journaler.needHelpNoPhone(name)`, `strings.nav.mainLabel` |
| Snippet prop precedent | `frontend/src/lib/components/EntryArticle.svelte` (`import type { Snippet } from 'svelte'`, `children: Snippet`) |
| Component-test precedent (createRawSnippet, mount, mocked API) | `frontend/src/lib/admin/adminShell.svelte.test.ts`, `frontend/src/lib/journaler/journalerShell.svelte.test.ts` lines 1–60, 170–220 |
| Shared client test setup (ResizeObserver no-op polyfill) | `frontend/src/lib/components/test-setup.ts` (wired for all `*.svelte.test.ts` in `vite.config.ts`) |

No genekit module applies (Svelte UI, app-local).

## Approach
Two new components in `frontend/src/lib/shell/`:

- **`ShellBody.svelte`** owns everything below the header: the `<main>` with the
  `pb-[calc(var(--bottom-bar,10rem)+1rem)]` padding, the fixed bottom container with
  `use:reserveBottomBarSpace` and `pb-[env(safe-area-inset-bottom)]`, the help-contact fetch
  and footer, and the `<nav>` grid. Props: `children` (screen content) and `tabs` (the tab
  list). The `--bottom-bar` *producer* (the measured container) and its *consumer* (`<main>`'s
  padding) now live in one file, which is the coupling the item's "measured reservation" fix
  depends on. Rejected: a `BottomBar.svelte` that leaves `<main>` in each layout — that keeps
  the padding formula duplicated and separates it from the measurement it depends on.
- **`BottomTab.svelte`** owns one tab: the anchor's class string, `aria-current`, the 24px
  stroke `<svg>` wrapper and the `break-words` label. Props: `href`, `current`, `testid`,
  `label`, `icon` snippet (SVG children only), optional `children` (the Questions badge).
  Callers still compute `current` themselves — the Viewer's journal tab uses a prefix match,
  the rest exact matches, and that stays the layout's knowledge.

Moving the help fetch into `ShellBody` is deliberate: it was a third duplicated piece. Small
behaviour shift: the fetch now starts when the shell's guard resolves (`ShellBody` renders
inside `{#if allowed}`) instead of at layout mount — harmless, since the footer was never
visible before `allowed` anyway. The shell tests' `vi.mock('#lib/api/auth.ts')` is module-wide,
so it still intercepts the call. `needs-link/+page.svelte` also fetches the help contact but
renders different copy in a different layout; it stays as is.

**Known silent-failure risk:** the `icon` snippet is declared in the layout and holds bare
`<path>`/`<circle>` elements rendered inside `BottomTab`'s `<svg>`. Svelte 5 infers the SVG
namespace for a snippet whose root nodes are all SVG-only element names, so they are created
with the SVG namespace — but if inference ever fails they would be created as inert HTML
elements and the icons would vanish with no error. The new test asserts `namespaceURI` to
catch this.

## Implementation Steps
**Model profile:** 0 opus · 6 sonnet · 0 haiku

### Step 1 — `BottomTab.svelte`
**Model:** sonnet — new small component copied from existing markup.

Create `frontend/src/lib/shell/BottomTab.svelte`:

```svelte
<script lang="ts">
	import type { Snippet } from 'svelte';

	/**
	 * One tab in a shell's bottom bar. Both shells' tabs share one look (§22): worded, ≥48px
	 * (`min-h-touch-lg`), icon above label, `min-w-0` + `break-words` so a long label (the
	 * Viewer's "Mary's journal") wraps inside its grid cell at 200% font scale instead of
	 * widening the bar. `current` is the caller's to compute: most tabs match their path
	 * exactly, the Viewer's journal tab matches a prefix.
	 */
	interface Props {
		href: string;
		current: boolean;
		testid: string;
		label: string;
		/** SVG children only (`<path>`, `<circle>`); this component owns the `<svg>` element. */
		icon: Snippet;
		/** Extra content after the label — the Journaler's Questions badge. */
		children?: Snippet;
	}

	let { href, current, testid, label, icon, children }: Props = $props();
</script>

<a
	{href}
	class="flex min-h-touch-lg min-w-0 flex-col items-center justify-center gap-1 px-1 text-center text-neutral-600 aria-[current=page]:font-semibold aria-[current=page]:text-neutral-900"
	aria-current={current ? 'page' : undefined}
	data-testid={testid}
>
	<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor"
		stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
		{@render icon()}
	</svg>
	<span class="break-words">{label}</span>
	{@render children?.()}
</a>
```
Class string and svg attributes must match the current layouts exactly (copy them, let
Prettier format). If `eslint-plugin-svelte` flags `{href}` on an `<a>` with
`svelte/no-navigation-without-resolve`, keep the rule satisfied by having callers pass
`resolve(...)` output (they already do) and add a one-line disable comment only if the rule
cannot see through the prop — check `npx eslint` output, don't guess.

### Step 2 — `ShellBody.svelte`
**Model:** sonnet — move existing markup and fetch into one component.

Create `frontend/src/lib/shell/ShellBody.svelte`:

- Script imports: `onMount` from `svelte`; `type Snippet` from `svelte`;
  `fetchHelpContact, type HelpContact` from `#lib/api/auth.ts`; `reserveBottomBarSpace` from
  `#lib/shell/bottomBar.ts`; `strings` from `#lib/strings.ts`.
- `interface Props { children: Snippet; tabs: Snippet }`; `let { children, tabs }: Props = $props();`
- `let help = $state<HelpContact | null>(null);`
- `onMount(() => { fetchHelpContact().then((c) => (help = c)).catch(() => { /* comment */ }); });`
  Merge the two catch comments into one: "A missing help footer must never block writing or
  reading (UX-PRINCIPLES §14): stay null and render nothing rather than surfacing an error
  nobody can act on."
- Component doc comment (top of script): one paragraph saying this owns the region below each
  shell's header for both Journaler and Viewer, and that `<main>`'s padding and the measured
  container are kept together because the padding is only correct while it reads the height
  `reserveBottomBarSpace` publishes (point at `bottomBar.ts` for the full history).
- Markup, in order — copy verbatim from `(journaler)/+layout.svelte` lines 164–206 (the main,
  the fixed-region comment, the fixed `<div>`, the help footer `{#if help}` block, the grid
  comment, the `<nav>` open tag), with these changes:
  - `<main class="mx-auto w-full max-w-2xl px-4 pb-[calc(var(--bottom-bar,10rem)+1rem)]">{@render children()}</main>`
    (no `ConflictNotice` — the Journaler layout passes it inside `children`).
  - Inside `<nav ...>`: `{@render tabs()}`.
  - Keep the Journaler's full grid rationale comment (the Viewer's short pointer comment is
    deleted with the Viewer copy). Reword "four tabs" to "the tabs" since it now serves both.
  - Keep every `data-testid` (`help-footer`) and every class unchanged.

### Step 3 — Journaler layout uses `ShellBody` + `BottomTab`
**Model:** sonnet — mechanical replacement with a test backstop.

`frontend/src/routes/(journaler)/+layout.svelte`:
- Remove imports `fetchHelpContact`, `HelpContact`, `reserveBottomBarSpace`; add
  `import ShellBody from '#lib/shell/ShellBody.svelte';` and
  `import BottomTab from '#lib/shell/BottomTab.svelte';`.
- Remove `let help = …` (line 43) and the `fetchHelpContact()…` chain in `onMount`
  (lines 104–109); the rest of `onMount` stays.
- Replace lines 164–339 with:
  ```svelte
  <ShellBody>
  	<ConflictNotice />
  	{@render children()}
  	{#snippet tabs()}
  		<BottomTab href={resolve('/(journaler)/home')} current={isActive('/home')} testid="tab-home" label={strings.journaler.tabHome}>
  			{#snippet icon()}<path d="M3 10.5 12 3l9 7.5" /><path d="M5 9.5V21h14V9.5" />{/snippet}
  		</BottomTab>
  		…write, questions, journal, and {#if hasGrants} family …
  	{/snippet}
  </ShellBody>
  ```
  Copy every icon's `<path>`/`<circle>` children exactly. The Questions tab passes the badge
  (`{#if waiting > 0}` block with its comment, both spans, `data-testid="questions-badge"`) as
  `BottomTab`'s default children, after the `icon` snippet. Family tab:
  `href={resolve('/(viewer)/feed')} current={isActive('/feed')} testid="tab-family" label={strings.journaler.tabFamily}`,
  still inside `{#if hasGrants}`.
- Header, `SettingsSheet`, guard and all other script logic are untouched.

### Step 4 — Viewer layout uses `ShellBody` + `BottomTab`
**Model:** sonnet — same as Step 3.

`frontend/src/routes/(viewer)/+layout.svelte`:
- Remove imports `fetchHelpContact`, `HelpContact`, `reserveBottomBarSpace`; add `ShellBody`
  and `BottomTab` imports as in Step 3.
- Remove `let help = …` (line 49) and the `fetchHelpContact()…` chain (lines 72–77).
- Replace lines 182–317 with `<ShellBody>{@render children()}{#snippet tabs()}…{/snippet}</ShellBody>`
  holding four `BottomTab`s:
  - `tab-feed`: `resolve('/(viewer)/feed')`, `isActive('/feed')`, `strings.viewer.tabHome`, house icon.
  - `{#if selected}` `tab-journal`: `resolve('/(viewer)/journals/[id]', { id: selected.id })`,
    `current={page.url.pathname.startsWith('/journals/')}`,
    `label={strings.viewer.tabJournal(selected.journaler_display_name)}`, book icon.
  - `tab-search`: `resolve('/(viewer)/search')`, `isActive('/search')`,
    `strings.search.journalerAction`, magnifier icon (`<circle cx="11" cy="11" r="7" /><path d="m16.5 16.5 4 4" />`).
  - `tab-ask`: `resolve('/(viewer)/ask')`, `isActive('/ask')`, `strings.viewer.tabAsk`, question icon.
- Update the file's top doc comment: it still binds to §22, and now note the bottom region is
  the shared `ShellBody`.

### Step 5 — Tests: one component test, trim the shell duplicates
**Model:** sonnet — tests from the table below, modeled on `journalerShell.svelte.test.ts`.

- Create `frontend/src/lib/shell/shellBody.svelte.test.ts` (no clash with the existing
  `bottomBar.svelte.test.ts` on a case-insensitive filesystem — do NOT name it
  `BottomBar…`). `vi.mock('#lib/api/auth.ts', () => ({ fetchHelpContact: vi.fn() }))`; build
  `children`/`tabs` with `createRawSnippet`; mount `ShellBody` via the same `mount`/`screen`
  helpers `journalerShell.svelte.test.ts` uses. Cover the help-footer branch cells and the
  structure listed in **Tests**. Mount `BottomTab` with `createRawSnippet` icons
  (`render: () => '<path d="M0 0" />'`) for the tab cells.
- Namespace cell: render a real layout instead of a raw snippet (raw snippets are parsed by
  `innerHTML` and do not exercise the compiler's inference). Put it in
  `journalerShell.svelte.test.ts`: after mounting, `screen.getByTestId('tab-home').querySelector('path')!.namespaceURI`
  equals `'http://www.w3.org/2000/svg'`. **If this fails**, the fix is to move the
  `xmlns`-carrying `<svg>` into each icon snippet and drop it from `BottomTab` — do not ship
  with the assertion removed.
- `frontend/src/lib/journaler/journalerShell.svelte.test.ts` `describe('the help footer (§14)')`:
  keep the tel-link test (wiring: proves the shell renders `ShellBody`'s footer); delete the
  no-phone, fetch-rejected and empty-string-phone cases (they move to `shellBody.svelte.test.ts`).
- `frontend/src/lib/viewer/viewerShell.svelte.test.ts`: keep "carries the same §14 help
  footer as the Journaler shell"; delete the comment at ~lines 308–311 ("a second,
  independent implementation…") and the two tests after it — that rationale is now false.
- Every other assertion in both shell files (`tab-*` test ids, `min-h-touch-lg` on the
  search tab, `aria-current`, the badge) must pass unchanged — they are the backstop for
  Steps 3–4.

### Step 6 — Docs: close the item
**Model:** sonnet — small doc edits.

- `frontend/src/lib/shell/bottomBar.ts` doc comment, paragraph "A Svelte action rather than a
  copy in each layout…": replace with one sentence saying the action has a single caller,
  `ShellBody.svelte`, which both shells render, and stays an action so the measurement is
  unit-testable without mounting a component (see `bottomBar.svelte.test.ts`).
- `docs/ENGINEERING-IMPROVEMENTS.md`: remove section `### 22.` (and its `<!-- sweep:fp=… -->`
  marker) from Open; leave "Next item number: 23." unchanged.
- `docs/archive/ENGINEERING-IMPROVEMENTS-2026.md`: insert the section at the top, above
  `### 21.`, heading `### 22. Journaler and Viewer shells copy the bottom bar and help footer — DONE (<today>)`,
  body unchanged plus a final line `- Shipped: \`#lib/shell/ShellBody.svelte\` + \`BottomTab.svelte\`; help fetch moved into ShellBody.`
  Keep the sweep fingerprint comment with it so the sweep does not re-file the finding.
- Run `python ~/.claude/scripts/archive_backlog.py` from the repo root as the size check.

## Tests
Shared setup: `frontend/src/lib/components/test-setup.ts` (auto-applied to `*.svelte.test.ts`).

| Test | Setup | Expected |
|---|---|---|
| shellBody: renders a tel: link ≥48px when a phone is configured | `fetchHelpContact` resolves `{ steward_name: 'Sam', phone: '555-0101' }` | link named `needHelpCall('Sam')`, `href="tel:555-0101"`, class contains `min-h-touch` |
| shellBody: no phone → plain text, no tel: link | resolves `phone: null` | `help-footer` has `needHelpNoPhone('Sam')`, no `a[href^="tel:"]` |
| shellBody: empty-string phone same as none | resolves `phone: ''` | as above |
| shellBody: rejected fetch renders no footer, rest still renders | rejects `new Error('offline')` | `children` and `tabs` content present (await a raw-snippet testid); `help-footer` absent |
| shellBody: tabs render inside the labelled nav | tabs snippet with one `<a data-testid="t">` | `getByRole('navigation', { name: strings.nav.mainLabel })` contains `t` |
| shellBody: children render inside `<main>` | children snippet `<p data-testid="screen">` | `screen` element's closest `main` exists |
| bottomTab: `current` true sets `aria-current="page"`, false omits it | two mounts | attribute `page` / absent |
| bottomTab: renders label and optional children | `label="Home"`, children snippet `<span data-testid="b">` | text `Home` and `b` present; without children no error |
| journalerShell: tab icons are SVG-namespaced | existing journaler seed, mount layout | `tab-home` `path` `namespaceURI === 'http://www.w3.org/2000/svg'` |
| journalerShell / viewerShell: existing tab, badge and tel-link tests | unchanged | pass unchanged |

## Verification
- `just check-fast` — lint (0 warnings) + unit tests, both stacks.
- `just test-matrix-fast` — required: the change touches `src/lib/shell/` and the bottom bar.
- `just check-e2e-smoke e2e/shell-guard.spec.ts e2e/multi-role.spec.ts e2e/viewer-landing.spec.ts`
  — functional specs that drive both tab bars and the Journaler↔Viewer cross-shell navigation
  (`--bottom-bar` hand-off between two `ShellBody` instances). Three specs is the recipe's
  600s budget; the `ux-rules` audit spec is left to the human's `just check-full`.
- Smoke (intent): run the app, sign in as a Journaler-with-grants; on `/home` confirm the
  four tabs + Family render with icons, the help footer shows; tap Family → the Viewer bar
  renders with no gap between `<main>`'s last card and the bar; set the XL text toggle and
  confirm the bar wraps to 2 columns and the last card still scrolls clear of it.
