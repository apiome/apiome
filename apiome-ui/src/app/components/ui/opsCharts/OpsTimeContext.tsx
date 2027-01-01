'use client';

/**
 * `<OpsTimeProvider>` — the one clock every chart on an operations page reads (OPS-1.7, #8178).
 *
 * It holds what the charts on one page share:
 *
 * - **the range** the page shows and the **zoom** inside it (drag across any chart to set it,
 *   `Reset zoom` or `0` to clear it);
 * - **compare** — whether every chart also draws the previous period;
 * - the **event marks** (deploys, alerts, changes) every time chart draws as a dashed line;
 * - **the cursor**: the moment the reader is pointing at.
 *
 * ## Why the cursor is not React state
 *
 * A cursor moves every frame the pointer does. Held in context, each move would re-render every
 * chart on the page — 30 panels of 300 points is 9,000 points of path rebuilt per frame. So the
 * cursor lives in a tiny external store ({@link createCursorStore}); only the small cursor layer
 * of each chart subscribes to it (`useSyncExternalStore`), and the plots themselves re-render
 * only when the span, the data or the hidden series change. Moving the cursor costs one binary
 * search and one line per chart. The gallery measures it (`/design-system/ops-charts`).
 */

import * as React from 'react';
import type { TimeSpan } from './opsChartModel';

/** Where the cursor is, and who put it there. */
export interface CursorState {
  /** The moment pointed at, or `null` when nothing is. */
  t: number | null;
  /** The chart that moved it (its readout is the one shown), or `null`. */
  source: string | null;
  /** Moved by keyboard: the readout is announced, which a pointer's is not. */
  viaKeyboard: boolean;
}

/** The cursor store: a value, a setter and a subscription, nothing else. */
export interface CursorStore {
  /** The current state. */
  get: () => CursorState;
  /** Move the cursor (or clear it with `t: null`). */
  set: (next: CursorState) => void;
  /** Listen for moves; returns the unsubscribe. */
  subscribe: (listener: () => void) => () => void;
  /** `performance.now()` at the last move — what the gallery's frame meter measures from. */
  lastSetAt: () => number;
}

const EMPTY: CursorState = { t: null, source: null, viaKeyboard: false };

/**
 * A new cursor store.
 *
 * @returns The store; moves that change nothing notify no one.
 */
export function createCursorStore(): CursorStore {
  let state = EMPTY;
  let stamp = 0;
  const listeners = new Set<() => void>();
  return {
    get: () => state,
    set: (next) => {
      if (next.t === state.t && next.source === state.source && next.viaKeyboard === state.viaKeyboard) return;
      state = next;
      stamp = typeof performance !== 'undefined' ? performance.now() : Date.now();
      listeners.forEach((listener) => listener());
    },
    subscribe: (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    lastSetAt: () => stamp,
  };
}

/** What an event mark is: a deploy, an alert or a change. Each draws a different dash. */
export type OpsEventKind = 'deploy' | 'alert' | 'change';

/** One event mark. */
export interface OpsEvent {
  /** When. */
  t: number;
  /** What kind. */
  kind: OpsEventKind;
  /** What happened, in words (`"REST 1.984.1"`). */
  label: string;
}

/** The words for each event kind — the mark's shape is not the only signal. */
export const OPS_EVENT_WORDS: Readonly<Record<OpsEventKind, string>> = {
  deploy: 'Deploy',
  alert: 'Alert',
  change: 'Change',
};

/** What the provider shares. */
export interface OpsTimeValue {
  /** The whole range the page shows. */
  range: TimeSpan;
  /** The span on screen: the zoom, or the whole range. */
  span: TimeSpan;
  /** The zoom, or `null`. */
  zoom: TimeSpan | null;
  /** Zoom to a span (`null` resets). */
  setZoom: (zoom: TimeSpan | null) => void;
  /** Draw the previous period too. */
  compare: boolean;
  /** Turn compare on or off. */
  setCompare: (compare: boolean) => void;
  /** Event marks. */
  events: readonly OpsEvent[];
  /** IANA time zone for every label (default the reader's own). */
  timeZone?: string;
  /** The cursor. */
  cursor: CursorStore;
}

/** No events: one constant, so a page without any does not rebuild the context each render. */
const NO_EVENTS: readonly OpsEvent[] = [];

const OpsTimeContext = React.createContext<OpsTimeValue | null>(null);

/** Props for {@link OpsTimeProvider}. */
export interface OpsTimeProviderProps {
  /** The whole range the page shows. */
  range: TimeSpan;
  /** Event marks every time chart draws. */
  events?: readonly OpsEvent[];
  /** IANA time zone for labels; the gallery pins `UTC` so its screenshots are stable. */
  timeZone?: string;
  /** Start with compare on. */
  defaultCompare?: boolean;
  /**
   * The zoom, held by the page (`null`: none). Give it with `onZoomChange` when the zoom lives
   * outside the provider, such as in the address; a new `range` then leaves it alone.
   */
  zoom?: TimeSpan | null;
  /** The reader zoomed, or reset the zoom. */
  onZoomChange?: (zoom: TimeSpan | null) => void;
  /** Compare, held by the page. Give it with `onCompareChange`. */
  compare?: boolean;
  /** The reader turned compare on or off. */
  onCompareChange?: (compare: boolean) => void;
  /** A store to use (the gallery passes one so its frame meter can read it). */
  cursorStore?: CursorStore;
  /** The charts. */
  children: React.ReactNode;
}

/**
 * Share one range, zoom, compare switch, event list and cursor with every chart inside.
 *
 * Changing `range` clears the zoom: a zoom into the last 6 hours means nothing in a 30-day view.
 * A page that holds the zoom itself (`zoom` and `onZoomChange`) decides that on its own.
 *
 * @param props See {@link OpsTimeProviderProps}.
 * @returns The provider.
 */
export function OpsTimeProvider({
  range,
  events = NO_EVENTS,
  timeZone,
  defaultCompare = false,
  zoom: heldZoom,
  onZoomChange,
  compare: heldCompare,
  onCompareChange,
  cursorStore,
  children,
}: OpsTimeProviderProps) {
  const [ownZoom, setZoomState] = React.useState<TimeSpan | null>(null);
  const [ownCompare, setOwnCompare] = React.useState(defaultCompare);
  const zoomIsHeld = heldZoom !== undefined;
  const zoom = zoomIsHeld ? heldZoom : ownZoom;
  const compare = heldCompare ?? ownCompare;
  const [ownStore] = React.useState(createCursorStore);
  const cursor = cursorStore ?? ownStore;
  const [a, b] = range;

  // A new range drops a zoom that was made inside the old one.
  const [rangeKey, setRangeKey] = React.useState(`${a}:${b}`);
  if (rangeKey !== `${a}:${b}`) {
    setRangeKey(`${a}:${b}`);
    setZoomState(null);
  }

  const setZoom = React.useCallback(
    (next: TimeSpan | null) => {
      if (zoomIsHeld) onZoomChange?.(next);
      else setZoomState(next);
      cursor.set({ t: null, source: null, viaKeyboard: false });
    },
    [cursor, zoomIsHeld, onZoomChange],
  );

  const setCompare = React.useCallback(
    (next: boolean) => {
      if (heldCompare === undefined) setOwnCompare(next);
      onCompareChange?.(next);
    },
    [heldCompare, onCompareChange],
  );

  const value = React.useMemo<OpsTimeValue>(
    () => ({
      range: [a, b],
      span: zoom ?? [a, b],
      zoom,
      setZoom,
      compare,
      setCompare,
      events,
      timeZone,
      cursor,
    }),
    [a, b, zoom, setZoom, compare, setCompare, events, timeZone, cursor],
  );
  return <OpsTimeContext.Provider value={value}>{children}</OpsTimeContext.Provider>;
}

/**
 * The shared clock.
 *
 * @returns The provider's value.
 * @throws When used outside an {@link OpsTimeProvider}: a time chart on its own has no span.
 */
export function useOpsTime(): OpsTimeValue {
  const value = React.useContext(OpsTimeContext);
  if (!value) throw new Error('Operations charts must be inside an <OpsTimeProvider>.');
  return value;
}

/**
 * The cursor, for a component that draws it. Re-renders on every move — keep the subscriber small.
 *
 * @returns The cursor state.
 */
export function useCursor(): CursorState {
  const { cursor } = useOpsTime();
  return React.useSyncExternalStore(cursor.subscribe, cursor.get, () => EMPTY);
}
