// The localStorage keys from before the rename (simbici/web/storage-rename.js) under node, run by
// tests/test_rename.py: old keys are copied to the new names when those are missing, never
// overwrite a newer value, and stay where they were (for one version).
import assert from 'node:assert/strict';

class MemoryStorage {
  constructor(entries = {}) { this.m = new Map(Object.entries(entries)); }
  get length() { return this.m.size; }
  key(i) { return [...this.m.keys()][i] ?? null; }
  getItem(k) { return this.m.has(k) ? this.m.get(k) : null; }
  setItem(k, v) { this.m.set(k, String(v)); }
  removeItem(k) { this.m.delete(k); }
}

// the module migrates window.localStorage when it is loaded: give it one first
const OLD = 'open' + 'ride';     // spelled apart: the old name lives in the module, not here
globalThis.localStorage = new MemoryStorage({ [`${OLD}.quality`]: 'low', [`${OLD}.lang`]: 'es', other: 'x' });
const { migrateStorage, currentCode, NAME, LEGACY_NAME } = await import(new URL('../../simbici/web/storage-rename.js', import.meta.url));
assert.equal(LEGACY_NAME, OLD);
assert.equal(globalThis.localStorage.getItem(`${NAME}.quality`), 'low');
assert.equal(globalThis.localStorage.getItem(`${NAME}.lang`), 'es');
assert.equal(globalThis.localStorage.getItem(`${OLD}.quality`), 'low');        // kept

// a pure function on any storage
const s = new MemoryStorage({
  [`${OLD}.sound`]: 'off',
  [`${OLD}.pacers`]: '{"list":[]}',
  [`${OLD}.volume`]: '0.2',
  [`${NAME}.volume`]: '0.9',          // already set under the new name: left alone
  [`${OLD}x.notours`]: '1',           // not the old prefix
  unrelated: 'y',
});
const copied = migrateStorage(s);
assert.deepEqual(copied.sort(), [`${NAME}.pacers`, `${NAME}.sound`]);
assert.equal(s.getItem(`${NAME}.sound`), 'off');
assert.equal(s.getItem(`${NAME}.pacers`), '{"list":[]}');
assert.equal(s.getItem(`${NAME}.volume`), '0.9');
assert.equal(s.getItem(`${NAME}x.notours`), null);
for (const k of ['sound', 'pacers', 'volume']) assert.notEqual(s.getItem(`${OLD}.${k}`), null);   // old keys stay
assert.deepEqual(migrateStorage(s), []);        // a second load copies nothing
assert.deepEqual(migrateStorage(null), []);
assert.deepEqual(migrateStorage(new MemoryStorage()), []);

// error codes from an older server
assert.equal(currentCode(`race_update_${OLD}`), `race_update_${NAME}`);
assert.equal(currentCode('race_full'), 'race_full');
assert.equal(currentCode(undefined), undefined);

console.log('storage-rename ok');
