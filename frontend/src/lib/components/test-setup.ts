// Setup for the `client` Vitest project (see vite.config.ts). Imported once per worker, before
// any spec, which is why the matchers and the teardown live here rather than in each file.
//
// jsdom ships no IndexedDB, and the elder-facing components mount straight onto the mirror
// (`FactForm` writes through `$lib/sync/facts`), so their specs would fail at import time
// without one. Same reasoning as `src/lib/sync/test-setup.ts`: Dexie resolves the global when
// the module-level `new EvertoldDb()` runs, which is far too early for an import inside a spec.
import 'fake-indexeddb/auto';
import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/svelte';
import { afterEach } from 'vitest';

// Components mounted by one test would otherwise still be in the document for the next one, and
// `getByTestId` would throw on the duplicate rather than on the real defect.
afterEach(() => {
	cleanup();
});
