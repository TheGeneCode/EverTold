import { describe, expect, it } from 'vitest';
import { strings } from './strings';

export interface StringLeaf {
	path: string;
	value: string;
}

/**
 * Walks the `strings` tree and yields `{ path, value }` for every string leaf. Function-valued
 * entries are resolved by calling them with placeholder arguments (`Function.length` decides
 * how many); the first argument uses `namePlaceholder` (default `'Steward'`) since it is almost
 * always the interpolated person's name, subsequent ones use `'2'`, `'3'`, … Arrays (e.g.
 * `install.iosSteps`) are walked element-by-element.
 */
export function walkStrings(
	node: unknown,
	opts: { namePlaceholder?: string } = {},
	prefix = ''
): StringLeaf[] {
	const namePlaceholder = opts.namePlaceholder ?? 'Steward';
	if (typeof node === 'string') {
		return [{ path: prefix, value: node }];
	}
	if (typeof node === 'function') {
		const fn = node as (...args: unknown[]) => unknown;
		const args = Array.from({ length: fn.length }, (_, i) =>
			i === 0 ? namePlaceholder : String(i + 1)
		);
		// A placeholder is always a string, but a handful of functions (e.g. `roleJoin`) take
		// an array instead — `Function.length` reveals arity, never parameter type, so there is
		// no way to know that ahead of the call. Skipping rather than crashing the whole audit
		// mirrors the non-string-result branch below: something this walker cannot represent as
		// a leaf, not a defect in the string module.
		let result: unknown;
		try {
			result = fn(...args);
		} catch {
			return [];
		}
		return typeof result === 'string' ? [{ path: prefix, value: result }] : [];
	}
	if (Array.isArray(node)) {
		return node.flatMap((item, i) => walkStrings(item, opts, `${prefix}[${i}]`));
	}
	if (node !== null && typeof node === 'object') {
		return Object.entries(node).flatMap(([key, value]) =>
			walkStrings(value, opts, prefix ? `${prefix}.${key}` : key)
		);
	}
	return [];
}

/**
 * §9 bans jargon in *elder-facing* copy; §22 explicitly lets the Steward's admin area be
 * denser. The Steward is the person who configures prompts and audiences and needs the real
 * words for them, so these branches are audited for kindness but not for vocabulary.
 */
const STEWARD_BRANCHES = [
	'admin',
	'setup',
	'login',
	'install',
	'email',
	'backups',
	'import',
	'passwordField'
];

function isStewardFacing(path: string): boolean {
	return STEWARD_BRANCHES.some((branch) => path.startsWith(branch));
}

const BANNED_TERMS = [
	'prompt',
	'audience',
	'entry',
	'entries',
	'journaler',
	'viewer',
	'steward',
	'sync',
	'mirror',
	'outbox',
	'revision',
	'tombstone',
	'claim token',
	'device session'
];

function bannedWordHit(value: string): string | null {
	for (const term of BANNED_TERMS) {
		if (new RegExp(`\\b${term}\\b`, 'i').test(value)) return term;
	}
	return null;
}

const WAY_OUT = /try again|check your|ask |call |tap |we saved|nothing (was |is )?lost/i;

/** `errors` and its way-out check legitimately has non-error entries mixed in. */
const WAY_OUT_ALLOWLIST: Record<string, string> = {
	'errors.loading': 'a loading state, not an error — nothing has failed yet, so no way out is owed'
};

const BLAME =
	/invalid|failed|error|forbidden|unauthorized|denied|illegal|you (must|cannot|can't)|\b4\d{2}\b|\b5\d{2}\b/i;

const SUCCESS_MENTIONS = /family|they|saved|kept|safe|read/i;

/**
 * Leaves that are matched by the Test D scope (`publish.*`, or any path containing `confirm`/
 * `saved`) but are not themselves success/confirmation copy — action-button labels, in-progress
 * labels, choice options, and confirmation *questions* (asking permission, not reporting an
 * outcome). Each entry states why it is exempt from the family/reader-mention bar.
 */
const SUCCESS_COPY_ALLOWLIST: Record<string, string> = {
	'adminVoice.saved':
		'the house inline "Saved" tick beside a Steward switch, which names itself by sitting next to the switch that changed',
	'publish.save': 'a button label ("Save"), not a confirmation of what happened',
	'publish.saving': 'a transient in-progress label, not a confirmation',
	'publish.keepPrivate': 'a choice option, not a confirmation',
	'publish.chooseWho': 'a button label, not a confirmation',
	'publish.chooseWhoHeading': 'a sheet heading, not a confirmation',
	'publish.chooseWhoPrivate': 'a choice option, not a confirmation',
	'publish.chooseWhoCustom': 'a choice option, not a confirmation',
	'publish.chooseWhoDone': 'a button label, not a confirmation',
	'publish.noAudiences': 'an empty-state explanation, not a confirmation',
	'publish.emptyCustomFallback':
		'explains a fallback (nothing picked stays private) — the point is nobody but the writer sees it, so a family/reader mention would say the opposite of what happened',
	'publish.retry': 'a button label, not a confirmation',
	'publish.answerPrivateNotice':
		"a notice shown on the composer *before* Save is ever tapped, naming the one person who asked — not a confirmation of what happened, and deliberately not 'family' since the whole point is that it is not the family",
	'publish.answerPrivateSomebody':
		'a fallback fragment spliced into answerPrivateNotice when no name reached us, not standalone success copy',
	'facts.confirm':
		"a Steward action button (approves a suggested fact), not the elder's success copy",
	'facts.removeConfirm':
		'a confirmation *question* asked before an action, not success feedback reported after one',
	'adminPrompts.retireConfirm':
		'a confirmation *question* asked before an action, not success feedback reported after one',
	'audiences.deleteConfirm':
		'a confirmation *question* asked before an action, not success feedback reported after one',
	// Deliberately-quiet inline status chips next to the control just used (a toggle, a form
	// field, the autosave indicator while writing) — §13's "loud" bar is for the moment a memory
	// is shared with the family (`publish.confirm*`, already warm), not every ambient autosave
	// tick. `FactForm.svelte`'s own comment on this exact string says as much ("§13: quiet,
	// factual, and never in the way of the answer it is about").
	'audiences.saved': 'an inline status chip next to the rename field, Steward-facing',
	'facts.saved':
		'an inline autosave status chip next to the field just answered — deliberately quiet',
	'adminPrompts.cadenceSaved':
		'an inline status chip next to the cadence Save button, Steward-facing',
	'settings.notifySaved': 'an inline status chip next to the toggle just changed',
	'editor.savingSaved': 'the live autosave chip shown while writing, not the publish confirmation',
	'editor.savedShared': 'the live autosave chip shown while writing, not the publish confirmation',
	'facts.confirmed':
		"the Steward's confirmation after approving a suggested fact — already plain and terse, §22 admin density",
	'forgotPassword.confirmationTitle':
		'a non-enumeration confirmation (does not reveal whether the account/email exists) for security; deliberately evasive rather than naming what happened to the family',
	'forgotPassword.confirmationBody':
		'a non-enumeration confirmation that explains next steps without revealing account/email state, following the same security principle as confirmationTitle'
};

describe('walkStrings', () => {
	it('returns a single leaf for a bare string, keyed by the prefix passed in', () => {
		expect(walkStrings('hello', {}, 'a.b')).toEqual([{ path: 'a.b', value: 'hello' }]);
	});

	it('returns nothing for null, undefined, number, and boolean nodes', () => {
		expect(walkStrings(null)).toEqual([]);
		expect(walkStrings(undefined)).toEqual([]);
		expect(walkStrings(42)).toEqual([]);
		expect(walkStrings(true)).toEqual([]);
	});

	it('returns nothing for an empty object or empty array', () => {
		expect(walkStrings({})).toEqual([]);
		expect(walkStrings([])).toEqual([]);
	});

	it('indexes array elements with bracket notation and walks each one', () => {
		expect(walkStrings(['first', 'second'], {}, 'steps')).toEqual([
			{ path: 'steps[0]', value: 'first' },
			{ path: 'steps[1]', value: 'second' }
		]);
	});

	it('joins nested object keys with dots, and omits the leading dot at the root', () => {
		const leaves = walkStrings({ outer: { inner: 'value' } });
		expect(leaves).toEqual([{ path: 'outer.inner', value: 'value' }]);
	});

	it('calls a 0-arg function with no arguments and keeps a string result', () => {
		expect(walkStrings(() => 'zero args', {}, 'p')).toEqual([{ path: 'p', value: 'zero args' }]);
	});

	it('calls a 1-arg function with the name placeholder, default "Steward"', () => {
		expect(walkStrings((name: string) => `Hi ${name}`, {}, 'p')).toEqual([
			{ path: 'p', value: 'Hi Steward' }
		]);
	});

	it('honours a custom namePlaceholder for the first argument', () => {
		const fn = (name: string) => `Hi ${name}`;
		expect(walkStrings(fn, { namePlaceholder: 'Sam' }, 'p')).toEqual([
			{ path: 'p', value: 'Hi Sam' }
		]);
	});

	it('fills arguments after the first with String(i + 1), regardless of declared type', () => {
		// memberMany's third parameter is typed `number`, but walkStrings has no way to know that
		// from Function.length — it always stringifies. This is a known limitation (the singular
		// "1 other" branch of memberMany is never exercised via walkStrings, only via
		// audiences.test.ts's direct calls), not a bug in production copy.
		const fn = (a: string, b: string, rest: number) => `${a}, ${b}, ${typeof rest}:${rest}`;
		expect(walkStrings(fn, {}, 'p')).toEqual([{ path: 'p', value: 'Steward, 2, string:3' }]);
	});

	it('drops a function whose result is not a string, rather than stringifying it', () => {
		expect(walkStrings(() => 42, {}, 'p')).toEqual([]);
		expect(walkStrings(() => null, {}, 'p')).toEqual([]);
		expect(walkStrings(() => undefined, {}, 'p')).toEqual([]);
	});

	it('walks a mix of plain strings, functions, and nested arrays under one root', () => {
		const tree = {
			plain: 'value',
			fn: (name: string) => `Hi ${name}`,
			list: ['a', 'b'],
			nested: { deep: 'leaf' }
		};
		expect(walkStrings(tree)).toEqual([
			{ path: 'plain', value: 'value' },
			{ path: 'fn', value: 'Hi Steward' },
			{ path: 'list[0]', value: 'a' },
			{ path: 'list[1]', value: 'b' },
			{ path: 'nested.deep', value: 'leaf' }
		]);
	});
});

describe('strings copy audit', () => {
	it('no elder-facing string uses a glossary term as if it were English', () => {
		const leaves = walkStrings(strings, { namePlaceholder: 'Sam' });
		const offenders = leaves
			.filter((leaf) => !isStewardFacing(leaf.path))
			.map((leaf) => ({ ...leaf, word: bannedWordHit(leaf.value) }))
			.filter((leaf) => leaf.word !== null);

		expect(
			offenders,
			offenders.map((o) => `${o.path}: "${o.value}" uses "${o.word}"`).join('\n')
		).toEqual([]);
	});

	it('every error string offers a way out', () => {
		const leaves = walkStrings(strings).filter(
			(leaf) => leaf.path.startsWith('errors.') || /[Ee]rrors?$/.test(leaf.path)
		);
		const offenders = leaves.filter(
			(leaf) => !WAY_OUT.test(leaf.value) && !(leaf.path in WAY_OUT_ALLOWLIST)
		);

		expect(offenders, offenders.map((o) => `${o.path}: "${o.value}"`).join('\n')).toEqual([]);
	});

	it('no error string blames the person or uses developer vocabulary', () => {
		const leaves = walkStrings(strings).filter(
			(leaf) => leaf.path.startsWith('errors.') || /[Ee]rrors?$/.test(leaf.path)
		);
		const offenders = leaves.filter((leaf) => BLAME.test(leaf.value));

		expect(offenders, offenders.map((o) => `${o.path}: "${o.value}"`).join('\n')).toEqual([]);
	});

	it('success copy names what happened for the family', () => {
		const leaves = walkStrings(strings).filter(
			(leaf) => leaf.path.startsWith('publish.') || /confirm|saved/i.test(leaf.path)
		);
		const offenders = leaves.filter(
			(leaf) =>
				!(leaf.path in SUCCESS_COPY_ALLOWLIST) &&
				(leaf.value.length < 20 || !SUCCESS_MENTIONS.test(leaf.value))
		);

		expect(offenders, offenders.map((o) => `${o.path}: "${o.value}"`).join('\n')).toEqual([]);
	});

	// BACKLOG.md #2: purge_enabled defaults False (config.py:18) and nothing schedules
	// purge_expired_trash in v1 (docs/CONFIGURATION.md, `EVERTOLD_PURGE_ENABLED`), so trash retention is permanent — no
	// string may promise a deletion date the backend never honours.
	it('no trash string promises a numbered-day deletion the backend never runs', () => {
		const leaves = walkStrings(strings);
		const offenders = leaves.filter((leaf) =>
			/\d+[- ]days?\b[^.]*delet|delet[^.]*\d+[- ]days?/i.test(leaf.value)
		);

		expect(offenders, offenders.map((o) => `${o.path}: "${o.value}"`).join('\n')).toEqual([]);
	});
});
