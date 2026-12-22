'use client';

import { createContext, useContext, useSyncExternalStore, type ReactNode } from 'react';

/**
 * One "now" that the server render and the hydrating client render agree on (RCB-14, #7593).
 *
 * A relative time ("59m ago" / "1h ago") computed from `Date.now()` during render differs between
 * the server and the browser, because the two renders run at different instants. The root layout
 * passes the server's render time down through {@link NowProvider}; {@link useNow} returns it while
 * hydrating, then switches to the browser's clock (refreshed every minute) once the page is live.
 */

const NowContext = createContext<number | null>(null);

/** How often the browser clock refreshes the labels, in milliseconds. */
const TICK_MS = 60_000;

let clientNow = Date.now();
const listeners = new Set<() => void>();
let timer: ReturnType<typeof setInterval> | undefined;

/** Move the browser clock forward and tell every subscriber. */
function tick(): void {
  clientNow = Date.now();
  for (const listener of listeners) listener();
}

/**
 * Subscribe a `useNow` caller to the browser clock; the first subscriber starts the minute timer
 * (and refreshes the clock straight away), the last one stops it.
 *
 * @param listener - Called whenever the clock moves.
 * @returns The unsubscribe function.
 */
function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  if (!timer) {
    clientNow = Date.now();
    timer = setInterval(tick, TICK_MS);
  }
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0 && timer) {
      clearInterval(timer);
      timer = undefined;
    }
  };
}

/** The browser clock's current value (stable between ticks, as `useSyncExternalStore` needs). */
function getClientNow(): number {
  return clientNow;
}

/**
 * Hand the server's render time to every client component below.
 *
 * @param now - The server's render time in epoch milliseconds.
 * @param children - The app.
 */
export function NowProvider({ now, children }: { now: number; children: ReactNode }) {
  return <NowContext.Provider value={now}>{children}</NowContext.Provider>;
}

/**
 * The reference time for relative labels, in epoch milliseconds.
 *
 * On the server and while hydrating it is the server's render time from {@link NowProvider}, so
 * both renders print the same label; after hydration it follows the browser clock.
 *
 * @returns The current reference time.
 */
export function useNow(): number {
  const serverNow = useContext(NowContext);
  return useSyncExternalStore(subscribe, getClientNow, () => serverNow ?? getClientNow());
}
