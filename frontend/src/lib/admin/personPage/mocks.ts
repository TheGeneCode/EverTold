import { vi } from 'vitest';

/**
 * Module factories for the `personPage/*.svelte.test.ts` specs. `vi.mock` is hoisted per spec
 * file, so each spec still declares its own calls and loads these through a dynamic import
 * inside the factory. Nothing here may import a module those calls mock at runtime: the
 * factory would end up waiting on itself.
 */

export function appState() {
	return { page: { params: { id: 'person-1' } } };
}

export function appNavigation() {
	return { goto: vi.fn() };
}

export function appPaths() {
	return { resolve: (path: string) => path };
}

export function issued() {
	return { takeIssued: vi.fn() };
}

export function adminApi() {
	return {
		listPeople: vi.fn(),
		listLinks: vi.fn(),
		listDevices: vi.fn(),
		listPersonGrants: vi.fn(),
		fetchRemovalImpact: vi.fn(),
		removePerson: vi.fn(),
		restorePerson: vi.fn(),
		grantJournal: vi.fn(),
		giveJournal: vi.fn(),
		revokeJournal: vi.fn(),
		issueLink: vi.fn(),
		qrUrl: vi.fn(),
		revokeDevice: vi.fn(),
		renameDevice: vi.fn(),
		setDefaultSurface: vi.fn()
	};
}

export function adminEmailApi() {
	return {
		sendLinkByEmail: vi.fn(),
		patchPersonContact: vi.fn()
	};
}
