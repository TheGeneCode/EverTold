// A real IndexedDB implementation on globalThis, installed before any Dexie import. Dexie
// resolves the global at construction time, so this must be a setup file — importing it
// from inside a spec is too late for a module-level `new EvertoldDb()`.
import 'fake-indexeddb/auto';
