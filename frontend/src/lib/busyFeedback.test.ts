import { globSync, readFileSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

/**
 * UX-PRINCIPLES §13 as a test: a control that is busy says so. It reads the .svelte sources
 * rather than rendering them, because the forgotten button is the one no test renders.
 */

const srcDir = join(dirname(fileURLToPath(import.meta.url)), '..');

const SOURCES = [
	...globSync(join(srcDir, 'routes/**/*.svelte')),
	...globSync(join(srcDir, 'lib/components/**/*.svelte'))
].map((file) => ({
	file: relative(srcDir, file).replaceAll('\\', '/'),
	text: readFileSync(file, 'utf-8')
}));

/** An opening <button> tag, allowing `>` inside `{…}` (arrow functions) and one nested `{}`. */
const BUTTON_TAG = /<button\b(?:[^>{]|\{(?:[^{}]|\{[^{}]*\})*\})*>/g;
const DISABLED = /\bdisabled=\{((?:[^{}]|\{[^{}]*\})*)\}/;
/** `busy`, `phase`, or an -ing name such as `saving` or `revokingGrant`. */
const IN_FLIGHT = /\b(?:busy|phase|\w+ing(?:[A-Z]\w*)?)\b/;
const LOADING_LINE =
	/<p\b([^>]*)>\s*\{strings\.[\w.]*\.(?:loading|working|previewWorking)\}\s*<\/p>/g;
const TEST_ID = /\bdata-testid="([^"]*)"/;

/** Buttons that are only blocked while something else works, and so stay quiet. */
const BLOCKED_ONLY: Record<string, string> = {
	'audio-fix-words': 'waits for another action on the same attachment',
	'photo-caption-start': 'waits for another action on the same attachment',
	'conflict-keep-kept': 'the working line under the three buttons speaks for all of them',
	'conflict-keep-other': 'the working line under the three buttons speaks for all of them',
	'conflict-keep-both': 'the working line under the three buttons speaks for all of them',
	'audience-delete': 'only opens the confirmation; blocked while another group is saved',
	'admin-fact-edit': 'only opens the editor; blocked while another fact is saved',
	'admin-fact-remove': 'only opens the confirmation; blocked while another fact is saved',
	'admin-prompt-retire-cancel': 'only closes the confirmation',
	'admin-prompt-retire-yes': 'gone from the screen before the request starts'
};

interface Finding {
	line: number;
	testid: string;
}

function lineAt(source: string, index: number): number {
	return source.slice(0, index).split('\n').length;
}

function unmarkedButtons(source: string): Finding[] {
	return [...source.matchAll(BUTTON_TAG)].flatMap((match) => {
		const tag = match[0];
		const disabled = DISABLED.exec(tag)?.[1];
		if (disabled === undefined || !IN_FLIGHT.test(disabled)) return [];
		const testid = TEST_ID.exec(tag)?.[1] ?? '(no data-testid)';
		if (/\bdata-busy=/.test(tag) || testid in BLOCKED_ONLY) return [];
		return [{ line: lineAt(source, match.index), testid }];
	});
}

function unmarkedLoadingLines(source: string): Finding[] {
	return [...source.matchAll(LOADING_LINE)].flatMap((match) => {
		const attributes = match[1] ?? '';
		if (/\bdata-busy\b/.test(attributes)) return [];
		const testid = TEST_ID.exec(attributes)?.[1] ?? '(no data-testid)';
		return [{ line: lineAt(source, match.index), testid }];
	});
}

function report(check: (source: string) => Finding[]): string[] {
	return SOURCES.flatMap(({ file, text }) =>
		check(text).map(({ line, testid }) => `${file}:${line} ${testid}`)
	);
}

describe('busy feedback convention', () => {
	it('every button that waits on work says so', () => {
		expect(report(unmarkedButtons)).toEqual([]);
	});

	it('every loading line is marked', () => {
		expect(report(unmarkedLoadingLines)).toEqual([]);
	});

	it('the blocked-only list has no stale ids', () => {
		const stale = Object.keys(BLOCKED_ONLY).filter(
			(id) => !SOURCES.some(({ text }) => text.includes(`data-testid="${id}"`))
		);

		expect(stale).toEqual([]);
	});

	it('flags an unmarked button whose handler holds an arrow function', () => {
		expect(unmarkedButtons('<button onclick={() => go()} disabled={saving}>')).toHaveLength(1);
	});

	it('ignores a button disabled for another reason', () => {
		expect(unmarkedButtons('<button disabled={stepNumber === 1}>')).toEqual([]);
	});

	it('reads a disabled expression with a template literal', () => {
		expect(unmarkedButtons('<button disabled={busy === `new:${id}`}>')).toHaveLength(1);
	});
});
