'use client';

/**
 * The format-maturity store (FMT-2, #8018).
 *
 * One module-level index, filled once per page load by {@link loadFormatMaturity} (which the app
 * shell's {@link FormatMaturityLoader} calls), and read by every badge through
 * {@link useFormatMaturityIndex}. A badge never fetches on its own: the format pill is drawn in
 * dozens of places, and a fetch per pill — or a fetch from a component rendered in isolation, as
 * in a unit test — would be a cost and a surprise.
 *
 * Until the index loads, and when it cannot be loaded, it is empty, and every format reads as
 * unknown: no badge, no notice.
 */

import * as React from 'react';

import {
  buildFormatMaturityIndex,
  type FormatMaturityIndex,
  type FormatMaturityRow,
} from '@/app/utils/format-maturity';

/** The UI route that proxies the server's format matrix, trimmed to what maturity needs. */
export const FORMAT_MATURITY_ROUTE = '/api/formats/maturity';

const EMPTY_INDEX: FormatMaturityIndex = new Map();

let currentIndex: FormatMaturityIndex = EMPTY_INDEX;
let inflight: Promise<void> | null = null;
const listeners = new Set<() => void>();

/** Notify every subscribed component that the index changed. */
function emit(): void {
  for (const listener of listeners) listener();
}

/**
 * Replace the index. Used by the loader, and by tests and screenshot fixtures that seed known
 * maturities without a network.
 *
 * @param rows The matrix rows, or `null` to clear the index.
 */
export function setFormatMaturityRows(rows: ReadonlyArray<FormatMaturityRow> | null): void {
  currentIndex = rows ? buildFormatMaturityIndex(rows) : EMPTY_INDEX;
  emit();
}

/** Clear the index and forget any finished load, so the next {@link loadFormatMaturity} fetches again. */
export function resetFormatMaturity(): void {
  inflight = null;
  setFormatMaturityRows(null);
}

/** The current index, for code outside React. */
export function getFormatMaturityIndex(): FormatMaturityIndex {
  return currentIndex;
}

/**
 * Fetch the maturity rows once. Later calls share the first call's promise. A failure leaves the
 * index empty (no badges) and is not retried until the next page load: maturity is a label, and a
 * missing label must never break the screen it sits on.
 *
 * @returns A promise that settles when the load has finished, successfully or not.
 */
export function loadFormatMaturity(): Promise<void> {
  if (inflight) return inflight;
  inflight = (async () => {
    try {
      const res = await fetch(FORMAT_MATURITY_ROUTE, { credentials: 'include' });
      if (!res.ok) return;
      const data = (await res.json().catch(() => null)) as { formats?: FormatMaturityRow[] } | null;
      if (Array.isArray(data?.formats)) setFormatMaturityRows(data.formats);
    } catch {
      // Leave the index empty: no badge is better than a broken page.
    }
  })();
  return inflight;
}

/** Subscribe to index changes (for `useSyncExternalStore`). */
function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * Read the maturity index in a component; re-renders when it loads.
 *
 * @returns The current index (empty until loaded).
 */
export function useFormatMaturityIndex(): FormatMaturityIndex {
  return React.useSyncExternalStore(subscribe, getFormatMaturityIndex, () => EMPTY_INDEX);
}

/**
 * Mount once in the app shell: loads the maturity index after first paint. Renders nothing.
 *
 * @returns `null`.
 */
export function FormatMaturityLoader(): null {
  React.useEffect(() => {
    void loadFormatMaturity();
  }, []);
  return null;
}
