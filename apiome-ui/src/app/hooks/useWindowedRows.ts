'use client';

/**
 * Windowing for a scrolling list of uniform rows (RCU-56, #7860): the measuring and scroll listening
 * around `utils/windowed-rows`, for any markup. {@link WindowedList} and {@link WindowedTable} are
 * the two ready-made lists built on it.
 *
 * Every mounted row must carry `data-windowed-row`. The row pitch is measured from the first two, so
 * it follows the font-size preference and includes the gap between rows. A viewport that measures
 * nothing (jsdom, or a hidden tab) mounts every row: a list is never cut short by a bad measurement.
 */

import * as React from 'react';

import { computeWindowedRange } from '@/app/utils/windowed-rows';

/** Row pitch assumed until rows have been measured, in pixels. */
const DEFAULT_ROW_PITCH = 40;
/** Viewport height assumed for the first render, so a long list never mounts whole, in pixels. */
const DEFAULT_VIEWPORT_HEIGHT = 400;
/** Rows mounted above and below the viewport. */
const OVERSCAN_ROWS = 8;

/** What the list must render. */
export interface WindowedRows {
  /** Props of the scrolling element. */
  viewportProps: {
    ref: React.RefObject<HTMLDivElement | null>;
    onScroll: (event: React.UIEvent<HTMLDivElement>) => void;
  };
  /** Index of the first row to mount. */
  startIndex: number;
  /** Index one past the last row to mount. */
  endIndex: number;
  /** Height of the spacer above the rows, in pixels; 0 for none. */
  spaceBefore: number;
  /** Height of the spacer below the rows, in pixels; 0 for none. */
  spaceAfter: number;
}

/**
 * Window a list.
 *
 * @param rowCount How many rows the list has.
 * @param windowAbove Lists of up to this many rows mount whole.
 * @returns The rows to mount, the spacers, and the scrolling element's props.
 */
export function useWindowedRows(rowCount: number, windowAbove: number): WindowedRows {
  const ref = React.useRef<HTMLDivElement | null>(null);
  const [scrollTop, setScrollTop] = React.useState(0);
  const [viewportHeight, setViewportHeight] = React.useState(DEFAULT_VIEWPORT_HEIGHT);
  const [row, setRow] = React.useState({ pitch: DEFAULT_ROW_PITCH, gap: 0 });
  const windowed = rowCount > windowAbove;

  React.useLayoutEffect(() => {
    if (!windowed) return;
    const measure = () => {
      const viewport = ref.current;
      if (!viewport) return;
      setViewportHeight(viewport.clientHeight);
      const [first, second] = viewport.querySelectorAll<HTMLElement>('[data-windowed-row]');
      if (!first || !second) return;
      const pitch = second.offsetTop - first.offsetTop;
      if (pitch > 0) setRow({ pitch, gap: Math.max(0, pitch - first.offsetHeight) });
    };
    measure();
    window.addEventListener('resize', measure);
    return () => window.removeEventListener('resize', measure);
  }, [windowed]);

  const onScroll = (event: React.UIEvent<HTMLDivElement>) => {
    if (windowed) setScrollTop(event.currentTarget.scrollTop);
  };
  const viewportProps = { ref, onScroll };
  if (!windowed) return { viewportProps, startIndex: 0, endIndex: rowCount, spaceBefore: 0, spaceAfter: 0 };

  // A filter can shorten the list under a scrolled viewport: stay within the rows there are.
  const lastScrollTop = Math.max(0, rowCount * row.pitch - viewportHeight);
  const range = computeWindowedRange({
    rowCount,
    rowHeight: row.pitch,
    viewportHeight,
    scrollTop: Math.min(scrollTop, lastScrollTop),
    overscan: OVERSCAN_ROWS,
  });
  return {
    viewportProps,
    startIndex: range.startIndex,
    endIndex: range.endIndex,
    // The spacer is followed (or preceded) by one more row gap of its own.
    spaceBefore: Math.max(0, range.paddingTop - row.gap),
    spaceAfter: Math.max(0, range.paddingBottom - row.gap),
  };
}
