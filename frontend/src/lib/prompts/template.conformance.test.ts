/**
 * Both engines, one fixture. The only defence against the Python and TypeScript template
 * engines drifting apart.
 *
 * The twin of `backend/tests/test_template_conformance.py`: same cases, same assertions, in the
 * same order. If one of these files goes green while the other goes red, the fixture is the
 * arbiter — edit `shared/template-cases.json`, then make both pass.
 */

import { existsSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { expand, render } from '#lib/prompts/template.ts';
import type { Era } from '#lib/prompts/agemath.ts';
import type { FactContext, FactRef } from '#lib/prompts/facts.ts';

// Resolved from this file, not from cwd: the `server` Vitest project runs from `frontend/`,
// but a future runner may not. A missing fixture is a hard failure, never a skip -- a
// silently-skipped conformance suite is worse than no conformance suite.
const FIXTURE = fileURLToPath(new URL('../../../../shared/template-cases.json', import.meta.url));

interface MemberSpec {
	id: string;
	name: string;
	birth_year?: number | null;
}

interface ContextSpec {
	name?: string | null;
	birth_year?: number | null;
	hometown?: string | null;
	spouse?: string | null;
	self_fact_id?: string | null;
	hometown_fact_id?: string | null;
	spouse_fact_id?: string | null;
	collections?: Record<string, MemberSpec[]>;
}

interface RenderCase {
	name: string;
	context: string;
	template: string;
	era: [number, number] | null;
	expect_text: string;
	expect_resolved: boolean;
	expect_missing: string[];
}

interface FanoutCase {
	name: string;
	context: string;
	template: string;
	era: [number, number] | null;
	expect_relation: string | null;
	expect_resolved: boolean;
	expect_missing: string[];
	expect_instances: { fact_id: string; text: string }[];
}

interface Fixture {
	version: number;
	contexts: Record<string, ContextSpec>;
	render_cases: RenderCase[];
	fanout_cases: FanoutCase[];
}

function load(): Fixture {
	if (!existsSync(FIXTURE)) throw new Error(`conformance fixture missing at ${FIXTURE}`);
	return JSON.parse(readFileSync(FIXTURE, 'utf-8')) as Fixture;
}

const fixture = load();

function ref(member: MemberSpec): FactRef {
	return {
		id: member.id,
		name: member.name,
		birth_year: member.birth_year ?? null,
		death_year: null,
		start_year: null,
		end_year: null
	};
}

/** Rebuild a `FactContext` from one fixture context entry — the twin of Python's `_context`. */
function contextFrom(spec: ContextSpec): FactContext {
	const collections: Record<string, readonly FactRef[]> = {};
	for (const [relation, members] of Object.entries(spec.collections ?? {})) {
		collections[relation] = members.map(ref);
	}
	return {
		name: spec.name ?? null,
		birth_year: spec.birth_year ?? null,
		hometown: spec.hometown ?? null,
		spouse: spec.spouse ?? null,
		self_fact_id: spec.self_fact_id ?? null,
		hometown_fact_id: spec.hometown_fact_id ?? null,
		spouse_fact_id: spec.spouse_fact_id ?? null,
		collections
	};
}

function contextFor(testCase: { context: string }): FactContext {
	const spec = fixture.contexts[testCase.context];
	if (spec === undefined) throw new Error(`fixture has no context named ${testCase.context}`);
	return contextFrom(spec);
}

function eraFor(testCase: { era: [number, number] | null }): Era | null {
	return testCase.era === null ? null : [testCase.era[0], testCase.era[1]];
}

describe('the render fixture', () => {
	it('conformance fixture is present', () => {
		expect(existsSync(FIXTURE)).toBe(true);
	});

	it('fixture version is 1', () => {
		// Bumping the fixture forces both engines to be revisited rather than one drifting.
		expect(fixture.version).toBe(1);
	});

	it.each(fixture.render_cases)('render case [$name]', (testCase) => {
		const result = render(testCase.template, contextFor(testCase), eraFor(testCase));

		expect(result.text).toBe(testCase.expect_text);
		expect(result.resolved).toBe(testCase.expect_resolved);
		expect([...result.missing].sort()).toEqual([...testCase.expect_missing].sort());
	});
});

describe('the fan-out fixture', () => {
	it.each(fixture.fanout_cases)('fanout case [$name]', (testCase) => {
		const plan = expand(testCase.template, contextFor(testCase), eraFor(testCase));

		expect(plan.relation).toBe(testCase.expect_relation);
		expect(plan.resolved).toBe(testCase.expect_resolved);
		expect([...plan.missing].sort()).toEqual([...testCase.expect_missing].sort());

		expect(plan.count).toBe(testCase.expect_instances.length);
		expect(plan.instances.map((instance) => instance.factId)).toEqual(
			testCase.expect_instances.map((want) => want.fact_id)
		);
		expect(plan.instances.map((instance) => instance.text)).toEqual(
			testCase.expect_instances.map((want) => want.text)
		);
	});
});
