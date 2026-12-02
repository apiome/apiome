/**
 * Handing an exchange to **Check a payload** — SCT-6.7 (#7409).
 *
 * A link to the Check page names the check in its query (project, version, operation), never a
 * payload: an address reaches server logs and the browser's history. The exchange itself is put in
 * this tab's `sessionStorage` under a one-time key when the link is clicked, the link carries the key
 * as `?from=`, and the Check page reads the entry and deletes it at once.
 *
 * The link opens a new tab with `rel="opener"`, so the browser copies the session storage to it and
 * the page it left (an unsaved mock draft, a running test drive) stays as it was. The copy left
 * behind is deleted a few seconds later.
 */

const PREFIX = 'apiome.contracts.handoff.';

/** How long the first tab keeps its copy: the new tab has its own as soon as it is created. */
export const HANDOFF_CLEANUP_MS = 5000;

/** Whether a `?from=` value is a key this module makes. */
export function isHandoffKey(value: string): boolean {
  return /^[0-9a-f]{32}$/.test(value);
}

/** A new one-time key: 32 random hex digits. */
export function newHandoffKey(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('');
}

/** Delete one exchange (nothing happens when the storage cannot be used). */
export function dropExchange(key: string): void {
  try {
    window.sessionStorage.removeItem(PREFIX + key);
  } catch {
    // No storage: nothing was kept.
  }
}

/**
 * Keep an exchange for the Check page to take.
 *
 * @param key - A key from {@link newHandoffKey}.
 * @param exchange - The exchange JSON.
 * @returns Whether it was kept (`false` when the storage is off or the exchange does not fit).
 */
export function stashExchange(key: string, exchange: string): boolean {
  try {
    window.sessionStorage.setItem(PREFIX + key, exchange);
  } catch {
    return false;
  }
  window.setTimeout(() => dropExchange(key), HANDOFF_CLEANUP_MS);
  return true;
}

/**
 * Take the exchange a link left, deleting it.
 *
 * @param key - The address's `?from=`.
 * @returns The exchange JSON, or `null` when there is none (already taken, or another browser tab).
 */
export function takeExchange(key: string): string | null {
  try {
    const exchange = window.sessionStorage.getItem(PREFIX + key);
    dropExchange(key);
    return exchange;
  } catch {
    return null;
  }
}
