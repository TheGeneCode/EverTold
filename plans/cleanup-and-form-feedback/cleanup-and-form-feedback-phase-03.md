# Plan: One `AddSummary` component for the admin "add" disclosures

## Phase Context
Phase 3 of 5. Independent of the other phases. This phase replaces three pasted `<summary>` blocks
on the admin screens with one component. Strategy:
`plans/cleanup-and-form-feedback/strategy-cleanup-and-form-feedback.md`. Sized for one
`/implement-plan` session; if interrupted, re-run `/implement-plan <this file>` — it resumes from
its checkpoint.

## Context
The "add" disclosure summary (round dark badge, inline plus icon, large touch target) appears three
times, and only the `data-testid` and label change between copies. A tweak to one copy, such as
touch size or `aria-hidden`, quietly makes it differ from the others on screens a Steward uses
daily.

## Critical Reference Files / Infrastructure to Reuse
| Capability | File or import path |
|---|---|
| Copy 1 (add journaler) | `frontend/src/routes/admin/+page.svelte:148-170`, testid `admin-add-journaler`, label `strings.admin.addJournaler` |
| Copy 2 (add viewer) | `frontend/src/routes/admin/+page.svelte:195-216`, testid `admin-add-viewer`, label `strings.admin.addViewer` |
| Copy 3 (grant add) | `frontend/src/routes/admin/people/[id]/+page.svelte:637-658`, testid `grant-add`, label `strings.admin.grantAdd` |
| Small-component + test precedent | `frontend/src/lib/components/PasswordField.svelte`, `PasswordField.svelte.test.ts` |
| Existing page tests that click the summaries | `frontend/src/lib/admin/adminPage.svelte.test.ts`, `frontend/src/lib/admin/personPage/` |

## Approach
A component that renders the whole `<summary>`, with props `testid` and `label`. All three copies
use identical classes, so no `class` passthrough is needed, and a badge-only `PlusBadge` would
leave the summary classes duplicated. The parent keeps `<details>` and its content. A `<summary>`
rendered by a child component is still the first child of `<details>` in the DOM, so disclosure
behaviour is unchanged.

## Implementation Steps
**Model profile:** 0 opus · 2 sonnet · 0 haiku

### Step 1 — Create `AddSummary.svelte`
**Model:** sonnet — new small component copied from existing markup.
`frontend/src/lib/components/AddSummary.svelte`:

```svelte
<script lang="ts">
	/**
	 * The "add something" row that opens an admin disclosure: a round badge with a plus, then the
	 * label. One component so the touch size, icon and `aria-hidden` stay identical on every
	 * admin screen that uses it. Render it as the first child of a `<details>`.
	 */
	let { testid, label }: { testid: string; label: string } = $props();
</script>

<summary class="flex min-h-touch items-center gap-3 text-lg font-semibold" data-testid={testid}>
	<span
		class="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-neutral-800 text-white"
		aria-hidden="true"
	>
		<svg
			width="16"
			height="16"
			viewBox="0 0 24 24"
			fill="none"
			stroke="currentColor"
			stroke-width="2.5"
			stroke-linecap="round"
		>
			<path d="M12 5v14" />
			<path d="M5 12h14" />
		</svg>
	</span>
	{label}
</summary>
```

### Step 2 — Use it in the two admin pages
**Model:** sonnet — three mechanical replacements.
- `frontend/src/routes/admin/+page.svelte`: add `import AddSummary from '#lib/components/AddSummary.svelte';`.
  Replace the `<summary>…</summary>` at :148-170 with
  `<AddSummary testid="admin-add-journaler" label={strings.admin.addJournaler} />` and at :195-216
  with `<AddSummary testid="admin-add-viewer" label={strings.admin.addViewer} />`.
- `frontend/src/routes/admin/people/[id]/+page.svelte`: same import; replace :637-658 with
  `<AddSummary testid="grant-add" label={strings.admin.grantAdd} />`.
- Re-read the surrounding lines before editing, since line numbers may have drifted. The
  `<details class="rounded-xl border border-neutral-300 p-4">` wrappers stay.

## Tests
New file `frontend/src/lib/components/AddSummary.svelte.test.ts` (render with
`@testing-library/svelte` as `PasswordField.svelte.test.ts` does):

| Test | Setup | Expected |
|---|---|---|
| renders label and testid | mount with `{ testid: 'add-x', label: 'Add someone' }` | `getByTestId('add-x')` is a `SUMMARY` element with text `Add someone` |
| icon is hidden from assistive tech | same | the badge span has `aria-hidden="true"`; accessible name of the summary is exactly `Add someone` |
| keeps the large touch target | same | summary has class `min-h-touch` |
| existing admin page tests | unchanged | `admin-add-journaler`, `admin-add-viewer`, `grant-add` still found and clickable |

QA mode: unit.

## Verification
- `just check-fast`
- `grep -rn 'd="M12 5v14"' frontend/src/routes` returns nothing (the icon lives only in the component).
