import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { INSTANCES, ORIGINS, PORT_BASE, WORKERS } from './instances';

const here = path.dirname(fileURLToPath(import.meta.url));

describe('the e2e instance table', () => {
	it('has one instance per worker', () => {
		expect(INSTANCES.length).toBe(WORKERS);
		expect(ORIGINS.length).toBe(WORKERS);
	});

	it('indexes instances by parallelIndex', () => {
		expect(INSTANCES.map((instance) => instance.index)).toEqual(
			Array.from({ length: WORKERS }, (_unused, index) => index)
		);
	});

	it('gives every instance its own port and origin', () => {
		const ports = INSTANCES.map((instance) => instance.port);
		expect(new Set(ports).size).toBe(WORKERS);
		expect(new Set(ORIGINS).size).toBe(WORKERS);
		expect(INSTANCES[0].port).toBe(PORT_BASE);
	});

	it("gives every instance its own data directory, clear of the drill's", () => {
		const dataDirs = INSTANCES.map((instance) => instance.dataDir);
		expect(new Set(dataDirs).size).toBe(WORKERS);
		expect(dataDirs.some((dataDir) => dataDir.endsWith('drill-data'))).toBe(false);
	});
});

/**
 * Every `import … from '@playwright/test'` statement in a spec, minus any `import type`
 * statement — a type-only import carries no runtime `test` binding to worry about.
 */
function playwrightTestImports(source: string): string[] {
	const lines = source.split('\n').filter((line) => !/^\s*import\s+type\b/.test(line));
	const matches = lines
		.join('\n')
		.matchAll(/import\s+([^;]+?)\s+from\s+['"]@playwright\/test['"]/g);
	return Array.from(matches, (match) => match[1]);
}

/**
 * Does one `import { ... }` (or default/namespace) clause bind `test` as a runtime value?
 * Catches `test`, `test as base`, `* as pw` (a namespace import re-exposes `test` too), and a
 * bare default import (`import test from ...`, which this codebase never does but a typo could).
 */
function bindsTestAsValue(clause: string): boolean {
	if (clause.startsWith('*')) return true;
	if (!clause.startsWith('{')) return true;
	const specifiers = clause
		.replace(/^\{/, '')
		.replace(/\}$/, '')
		.split(',')
		.map((specifier) => specifier.trim())
		.filter(Boolean);
	return specifiers.some((specifier) => specifier === 'test' || specifier.startsWith('test as '));
}

describe('the import-hygiene parser', () => {
	it('flags a bare `test` specifier', () => {
		const source = "import { test } from '@playwright/test';";
		expect(playwrightTestImports(source).some(bindsTestAsValue)).toBe(true);
	});

	it('flags an aliased `test as base` specifier', () => {
		const source = "import { test as base } from '@playwright/test';";
		expect(playwrightTestImports(source).some(bindsTestAsValue)).toBe(true);
	});

	it('flags a namespace import, which re-exposes `test` too', () => {
		const source = "import * as pw from '@playwright/test';";
		expect(playwrightTestImports(source).some(bindsTestAsValue)).toBe(true);
	});

	it('excludes a type-only import line from scanning entirely', () => {
		const source = "import type { Page } from '@playwright/test';";
		expect(playwrightTestImports(source)).toEqual([]);
	});
});

describe('every spec uses the shared test fixture', () => {
	const specs = readdirSync(here).filter((name) => name.endsWith('.spec.ts'));

	it('imports the runtime test binding only from ./fixtures', () => {
		const offenders = specs.filter((name) => {
			const source = readFileSync(path.join(here, name), 'utf-8');
			return playwrightTestImports(source).some(bindsTestAsValue);
		});

		expect(
			offenders,
			`${offenders.join(', ') || 'none'}: \`test\` from '@playwright/test' has no per-worker ` +
				'`baseURL` override, so that spec would drive whichever backend the config happens ' +
				'to name — silently, since a relative `goto` still resolves.'
		).toEqual([]);
	});

	it('finds specs to check', () => {
		expect(specs.length).toBeGreaterThan(20);
	});
});
