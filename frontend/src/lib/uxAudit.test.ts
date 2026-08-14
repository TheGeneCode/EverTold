import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

/**
 * The audit is a claim about the product, not a document that happens to exist. This keeps it
 * from decaying back into a to-do list: a rule added to UX-PRINCIPLES.md without a row here, or
 * a FAIL left without a resolution, fails `just test-web`.
 */

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = join(here, '..', '..', '..');

const auditDoc = readFileSync(join(repoRoot, 'docs', 'UX-AUDIT.md'), 'utf-8');
const principlesDoc = readFileSync(join(repoRoot, 'docs', 'UX-PRINCIPLES.md'), 'utf-8');

/** A top-level markdown ordered-list item, `N. …` at the start of a line — how both docs number rules. */
const RULE_NUMBER = /^(\d+)\.\s/;

function countRuleNumbers(doc: string): number {
	return doc.split('\n').filter((line) => RULE_NUMBER.test(line)).length;
}

/** A markdown table row: starts and ends with `|`, split into trimmed, non-edge cells. */
function tableRowCells(rawLine: string): string[] | null {
	// Trimmed first: a stray space or line-ending artifact after the final pipe is exactly the
	// kind of thing that survives a hand-edited table review, and must not silently drop the
	// row from the "no unresolved FAIL" scan below.
	const line = rawLine.trim();
	if (!line.startsWith('|') || !line.endsWith('|')) return null;
	const cells = line.split('|');
	// `split('|')` on a well-formed `| a | b |` row yields ['', ' a ', ' b ', ''] — drop the
	// leading/trailing empties from the edge pipes.
	return cells.slice(1, -1).map((cell) => cell.trim());
}

describe('the audit record is complete and signed off', () => {
	it('contains no unfilled TODO placeholder', () => {
		expect(auditDoc).not.toMatch(/TODO/);
	});

	it('has a Sign-off section with a real name and date', () => {
		const signOffIndex = auditDoc.indexOf('## Sign-off');
		expect(signOffIndex, 'no ## Sign-off heading found').toBeGreaterThanOrEqual(0);

		const signOffSection = auditDoc.slice(signOffIndex);
		expect(signOffSection).toMatch(/Signed off by:/);
		expect(signOffSection).not.toMatch(/<name>/);
		expect(signOffSection).not.toMatch(/<date>/);
	});

	it('leaves no FAIL row without a Resolution', () => {
		const unresolved = auditDoc
			.split('\n')
			.filter((line) => line.includes('FAIL'))
			.map(tableRowCells)
			.filter((cells): cells is string[] => cells !== null)
			// The last cell is Resolution in the rule table and every other table this audit
			// uses (Findings, Screen-by-screen) alike — always the rightmost column.
			.filter((cells) => (cells.at(-1) ?? '') === '');
		expect(unresolved, 'FAIL rows with an empty final (Resolution) cell').toEqual([]);
	});

	it('has one rule-table row per rule in UX-PRINCIPLES.md', () => {
		const principleCount = countRuleNumbers(principlesDoc);
		expect(principleCount).toBeGreaterThan(0);

		const ruleTableStart = auditDoc.indexOf('## Rule-by-rule');
		const ruleTableEnd = auditDoc.indexOf('### Edge states', ruleTableStart);
		expect(ruleTableStart, 'no ## Rule-by-rule heading found').toBeGreaterThanOrEqual(0);
		expect(ruleTableEnd, 'no ### Edge states heading found after it').toBeGreaterThan(
			ruleTableStart
		);

		const ruleRows = auditDoc
			.slice(ruleTableStart, ruleTableEnd)
			.split('\n')
			.filter((line) => /^\|\s*\d+\s*\|/.test(line));

		expect(ruleRows).toHaveLength(principleCount);
		// And each numbered 1..N in order, not just N rows of arbitrary numbers.
		const numbers = ruleRows.map((line) => Number.parseInt(line.slice(1).trim(), 10));
		expect(numbers).toEqual(Array.from({ length: principleCount }, (_, i) => i + 1));
	});
});

/**
 * `tableRowCells` and `countRuleNumbers` are what stand between this file and a false "all
 * clear" on the audit doc — a parsing miss here means an actually-unresolved FAIL row, or a
 * rule silently missing its evidence row, sails through undetected. They're small enough to be
 * pure, so exercised directly against synthetic input rather than only indirectly through
 * whatever `docs/UX-AUDIT.md` happens to contain today.
 */
describe('tableRowCells', () => {
	it('splits a well-formed row into trimmed cells, dropping the edge pipes', () => {
		expect(tableRowCells('| 12 | Rule text | PASS | some notes |')).toEqual([
			'12',
			'Rule text',
			'PASS',
			'some notes'
		]);
	});

	it('returns an empty string for a cell that is only whitespace', () => {
		expect(tableRowCells('| 1 | Rule | PASS |   |')).toEqual(['1', 'Rule', 'PASS', '']);
	});

	it('rejects a line missing the leading pipe', () => {
		expect(tableRowCells('1 | Rule | PASS | notes |')).toBeNull();
	});

	it('rejects a line missing the trailing pipe', () => {
		expect(tableRowCells('| 1 | Rule | PASS | notes')).toBeNull();
	});

	// Markdown table rows are frequently hand-edited, and a stray space after the final pipe
	// (or a line-ending artifact) must not silently drop the row from the "no FAIL row without
	// a Resolution" scan below — a genuinely unresolved FAIL row with trailing whitespace on
	// its line would otherwise pass unnoticed.
	it('tolerates leading/trailing whitespace around the row', () => {
		expect(tableRowCells('  | 1 | Rule | FAIL |  |  ')).toEqual(['1', 'Rule', 'FAIL', '']);
	});

	// Markdown escapes a literal pipe inside a cell as `\|`. A naive `split('|')` does not
	// know about that escape and splits on it anyway, fragmenting one cell into several and
	// leaving stray backslashes behind. No live row in `docs/UX-AUDIT.md` currently ends a
	// Resolution cell right on an escaped pipe, but if one ever does, the "last cell" this
	// function returns would be a fragment of the real text, not a reliable emptiness check.
	it('does not honor a markdown-escaped pipe inside a cell (parser gap)', () => {
		const row = String.raw`| 1 | Rule | FAIL | see \|A\|B\| toggle |`;
		const cells = tableRowCells(row);
		// A pipe-escape-aware parser would return exactly 4 cells; the naive split fragments
		// the escaped cell into several, which is the behavior being locked in as a known gap.
		expect(cells?.length).toBeGreaterThan(4);
	});
});

describe('countRuleNumbers', () => {
	it('counts double-digit rule numbers', () => {
		expect(countRuleNumbers('21. Rule\n22. Rule')).toBe(2);
	});

	it('does not count a decimal that merely starts with digits (e.g. "3.1 heading")', () => {
		expect(countRuleNumbers('3.1 Sub-heading text')).toBe(0);
	});

	it('does not count an indented numbered list item', () => {
		// Rules are numbered flush-left; a nested/indented numbered list (e.g. a Manual
		// validation step list elsewhere in the doc) must not be mistaken for a rule.
		expect(countRuleNumbers('  1. indented step')).toBe(0);
	});

	it('does not count a number with no following space (e.g. "1.Rule")', () => {
		expect(countRuleNumbers('1.Rule with no space after the dot')).toBe(0);
	});

	it('returns 0 for a document with no numbered lines', () => {
		expect(countRuleNumbers('# Heading\nSome prose.\n')).toBe(0);
	});
});
