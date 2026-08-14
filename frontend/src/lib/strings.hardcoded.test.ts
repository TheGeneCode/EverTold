import { readFileSync } from 'node:fs';
import { globSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

/**
 * CLAUDE.md's frontend standard — "all user-facing copy in a central strings module" — as a
 * test rather than a convention.
 *
 * It reads the .svelte sources rather than rendering them: rendering only catches copy on a
 * branch some test happens to reach, and the copy that escapes centralization is precisely
 * the copy on the branch nobody renders (an error state, an empty state, a disabled reason).
 */

const srcDir = join(dirname(fileURLToPath(import.meta.url)), '..');

const FILES = [
	...globSync(join(srcDir, 'routes/**/*.svelte')),
	...globSync(join(srcDir, 'lib/components/**/*.svelte'))
];

/** Replaces every non-newline character with a space, so byte offsets and line numbers survive. */
function blank(match: string): string {
	return match.replace(/[^\n]/g, ' ');
}

const SCRIPT_OR_STYLE = /<(script|style)\b[^>]*>[\s\S]*?<\/\1>/g;
const COMMENT = /<!--[\s\S]*?-->/g;
/** One level of `{…}` nesting — enough for Svelte's markers (`{#if}`, `{/if}`, `{expr}`). */
const MUSTACHE = /\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}/g;

const TEXT_NODE = />([^<]+)</g;
const COPY_ATTR = /\b(aria-label|aria-description|placeholder|title|alt|label)="([^"]*)"/g;
const OPTION_VALUE = /<option\b[^>]*\bvalue="([^"]*)"/g;
const META_DESCRIPTION = /<meta\b(?=[^>]*\bname="description")(?=[^>]*\bcontent="([^"]*)")[^>]*>/g;

/** Two or more consecutive words of ≥3 letters — the heuristic's whole judgement. Contractions
 * ("don't", "you're") count as one word via the apostrophe in the class. */
const PROSE = /[A-Za-z']{3,}\s+[A-Za-z']{3,}/;

/** Literals that are not copy. Each needs a reason — this list is the escape hatch and it
 *  is meant to stay short enough to read. */
const ALLOWED: readonly RegExp[] = [
	// Punctuation and separators carry no meaning to translate.
	/^[\s\p{P}\p{S}]+$/u
];

function isAllowed(text: string): boolean {
	return ALLOWED.some((pattern) => pattern.test(text));
}

interface Finding {
	file: string;
	line: number;
	text: string;
}

function lineAt(content: string, index: number): number {
	let line = 1;
	for (let i = 0; i < index; i++) if (content[i] === '\n') line++;
	return line;
}

function scan(file: string): Finding[] {
	const original = readFileSync(file, 'utf-8');
	let stripped = original.replace(SCRIPT_OR_STYLE, blank).replace(COMMENT, blank);
	stripped = stripped.replace(MUSTACHE, blank);

	const findings: Finding[] = [];
	const relPath = relative(srcDir, file).replaceAll('\\', '/');

	function consider(index: number, raw: string): void {
		const text = raw.trim();
		if (text === '' || isAllowed(text) || !PROSE.test(text)) return;
		findings.push({ file: relPath, line: lineAt(original, index), text });
	}

	for (const match of stripped.matchAll(TEXT_NODE)) {
		consider(match.index! + 1, match[1]!);
	}
	for (const match of stripped.matchAll(COPY_ATTR)) {
		consider(match.index!, match[2]!);
	}
	for (const match of stripped.matchAll(OPTION_VALUE)) {
		consider(match.index!, match[1]!);
	}
	for (const match of stripped.matchAll(META_DESCRIPTION)) {
		consider(match.index!, match[1]!);
	}

	return findings;
}

describe('no component hardcodes user-facing copy', () => {
	it('every .svelte text node and copy-bearing attribute comes from strings.ts', () => {
		const findings = FILES.flatMap(scan);

		expect(findings, findings.map((f) => `${f.file}:${f.line} — ${f.text}`).join('\n')).toEqual([]);
	});
});
