/**
 * [INPUT]
 * - Browser Web Storage API (`sessionStorage`, `localStorage`)
 *
 * [OUTPUT]
 * - enableDurableMobilePair, clearDurableMobilePair, isDurableMobilePair
 *
 * [POS]
 * The paired-phone credentials and the durable flag that keeps them across a page restart. A subscription to Web Push
 * turns the flag on and copies the token and desktop key currently in tab storage into the durable one; unsubscribing
 * clears both the durable copies and the flag.
 */

const MOBILE_PAIR_STORAGE_KEY = 'mobile_pair_token';
const SERVER_KEY_STORAGE_KEY = 'mobile_e2ee_server_key';
const DURABLE_FLAG_KEY = 'mobile_pair_durable';

export function isDurableMobilePair(): boolean {
  if (typeof window === 'undefined') {
    return false;
  }
  try {
    return localStorage.getItem(DURABLE_FLAG_KEY) === '1';
  } catch {
    return false;
  }
}

/** Turn the durable flag on and copy the hub token and desktop key this tab holds into durable storage. */
export function enableDurableMobilePair(): void {
  if (typeof window === 'undefined') {
    return;
  }
  try {
    localStorage.setItem(DURABLE_FLAG_KEY, '1');
    for (const key of [MOBILE_PAIR_STORAGE_KEY, SERVER_KEY_STORAGE_KEY]) {
      const value = sessionStorage.getItem(key);
      if (value) {
        localStorage.setItem(key, value);
      }
    }
  } catch {
    // Storage refused: the pair still works for this tab, as it did before the flag existed.
  }
}

/** Clear the durable copies and the flag; the tab's own storage is left to its owner. */
export function clearDurableMobilePair(): void {
  if (typeof window === 'undefined') {
    return;
  }
  try {
    localStorage.removeItem(DURABLE_FLAG_KEY);
    localStorage.removeItem(MOBILE_PAIR_STORAGE_KEY);
    localStorage.removeItem(SERVER_KEY_STORAGE_KEY);
  } catch {
    // Storage refused: nothing durable was ever written by this helper.
  }
}
