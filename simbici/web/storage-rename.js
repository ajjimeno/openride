// The project was renamed (names.py on the server): settings this browser saved under the old
// name's localStorage keys ("openride.quality", ...) are copied to the new ones
// ("simbici.quality", ...) when the new key is missing. The old keys are kept for one version,
// so going back to an older build still finds them. Imported first by app.js, i18n.js and the
// phone page, so it runs before anything reads a setting. Tested by tests/js/storage-rename.test.mjs.

export const NAME = 'simbici';
export const LEGACY_NAME = 'openride';

/** Copy every `${from}.x` key of `storage` to `${to}.x` where that is missing. Returns the new
 *  keys written. Never removes or overwrites anything. */
export function migrateStorage(storage, from = LEGACY_NAME, to = NAME) {
  const copied = [];
  if (!storage) return copied;
  const keys = [];
  for (let i = 0; i < storage.length; i++) {
    const k = storage.key(i);
    if (k && k.startsWith(from + '.')) keys.push(k);
  }
  for (const k of keys) {
    const nk = to + k.slice(from.length);
    if (storage.getItem(nk) === null) {
      storage.setItem(nk, storage.getItem(k));
      copied.push(nk);
    }
  }
  return copied;
}

/** An error code from a server (errors.<code>): a server from before the rename spells the
 *  old name inside some codes ("race_update_openride"). */
export function currentCode(code) {
  return typeof code === 'string' ? code.split(LEGACY_NAME).join(NAME) : code;
}

try {
  if (typeof localStorage !== 'undefined') migrateStorage(localStorage);
} catch { /* private mode, storage off */ }
