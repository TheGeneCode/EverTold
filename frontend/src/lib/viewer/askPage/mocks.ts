import { vi } from 'vitest';

/**
 * Module factories for the `askPage/*.svelte.test.ts` specs. `vi.mock` is hoisted per spec
 * file, so each spec still declares its own calls and loads these through a dynamic import
 * inside the factory. Nothing here may import a module those calls mock at runtime: the
 * factory would end up waiting on itself (`typeof import(...)` is type-only and fine).
 */

type ImportOriginal = <T>() => Promise<T>;

export function appState() {
	return { page: { url: new URL('http://localhost/ask') } };
}

export function appPaths() {
	return {
		resolve: (_path: string, params?: Record<string, string>) => `/read/${params?.id ?? ''}`
	};
}

export function syncEngine() {
	return {
		engine: { syncNow: vi.fn(() => Promise.resolve()), subscribe: vi.fn(() => () => {}) }
	};
}

export function syncApi() {
	return { syncPull: vi.fn(), syncPush: vi.fn() };
}

// Online-only, and offline is the ordinary case: rejected by default so every spec that does
// not opt in exercises the mirror-alone path.
export function asksApi() {
	return { listAsks: vi.fn(() => Promise.reject(new Error('offline'))) };
}

// Real implementations by default (a Dexie read, and the real mirror-write), overridden per
// test to simulate a load-time or send-time failure without changing every other test's
// otherwise-real behaviour.
export async function syncJournals(importOriginal: ImportOriginal) {
	const actual = await importOriginal<typeof import('$lib/sync/journals')>();
	return { ...actual, cachedJournals: vi.fn(actual.cachedJournals) };
}

export async function syncPrompts(importOriginal: ImportOriginal) {
	const actual = await importOriginal<typeof import('$lib/sync/prompts')>();
	return { ...actual, askQuestion: vi.fn(actual.askQuestion) };
}

export async function syncMirror(importOriginal: ImportOriginal) {
	const actual = await importOriginal<typeof import('$lib/sync/mirror')>();
	return {
		...actual,
		myAsks: vi.fn(actual.myAsks),
		publicQuestionsFor: vi.fn(actual.publicQuestionsFor)
	};
}
