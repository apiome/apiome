'use client';

/**
 * A table whose body mounts only the rows that can be on screen (SCT-6.2, #7404), so a HAR capture
 * of 5,000 entries — and the 5,000 results of checking it — scroll and filter without the page
 * stalling. The arithmetic is `utils/windowed-rows`; this owns the scroll listener, the two spacer
 * rows that keep the scrollbar's true length, and the row height, measured from the first row drawn
 * (so it follows the font-size preference).
 *
 * A viewport that measures nothing (jsdom, or a hidden tab) mounts every row: a list is never cut
 * short by a bad measurement.
 */

import * as React from 'react';
import { computeWindowedRange } from '@/app/utils/windowed-rows';

/** The row height assumed until a row has been measured, in pixels. */
const DEFAULT_ROW_HEIGHT = 36;

/** Rows mounted above and below the viewport. */
const OVERSCAN_ROWS = 8;

/** Props for {@link WindowedRows}. */
export interface WindowedRowsProps<T> {
  /** Every row, in order. */
  rows: readonly T[];
  /** A stable key of a row. */
  rowKey: (row: T) => string | number;
  /** One `<tr>` (the key is set here). */
  renderRow: (row: T) => React.ReactElement;
  /** The header's `<tr>`. */
  header: React.ReactNode;
  /** How many columns the table has (the spacer rows span them). */
  columns: number;
  /** What the table is, for assistive technology. */
  label: string;
  'data-testid'?: string;
}

/**
 * The windowed table.
 *
 * @param props - The rows and how to draw one.
 * @returns A scrolling region holding the table.
 */
export function WindowedRows<T>({ rows, rowKey, renderRow, header, columns, label, 'data-testid': testId }: WindowedRowsProps<T>) {
  const viewport = React.useRef<HTMLDivElement | null>(null);
  const body = React.useRef<HTMLTableSectionElement | null>(null);
  const [scrollTop, setScrollTop] = React.useState(0);
  const [viewportHeight, setViewportHeight] = React.useState(0);
  const [rowHeight, setRowHeight] = React.useState(DEFAULT_ROW_HEIGHT);

  React.useLayoutEffect(() => {
    const measure = () => {
      setViewportHeight(viewport.current?.clientHeight ?? 0);
      const row = body.current?.querySelector<HTMLTableRowElement>('tr[data-row]');
      if (row && row.offsetHeight > 0) setRowHeight(row.offsetHeight);
    };
    measure();
    window.addEventListener('resize', measure);
    return () => window.removeEventListener('resize', measure);
  }, [rows.length]);

  const range = computeWindowedRange({ rowCount: rows.length, rowHeight, viewportHeight, scrollTop, overscan: OVERSCAN_ROWS });

  return (
    <div
      ref={viewport}
      className="ctk-rows"
      // A scrolling region must be reachable by keyboard.
      tabIndex={0}
      role="group"
      aria-label={label}
      onScroll={(event) => setScrollTop(event.currentTarget.scrollTop)}
      data-testid={testId}
    >
      <table className="ctk-rows__table" aria-rowcount={rows.length + 1}>
        <thead>{header}</thead>
        <tbody ref={body}>
          {range.paddingTop > 0 ? (
            <tr aria-hidden="true">
              <td colSpan={columns} className="ctk-rows__spacer" style={{ blockSize: range.paddingTop }} />
            </tr>
          ) : null}
          {rows.slice(range.startIndex, range.endIndex).map((row) => (
            <React.Fragment key={rowKey(row)}>{renderRow(row)}</React.Fragment>
          ))}
          {range.paddingBottom > 0 ? (
            <tr aria-hidden="true">
              <td colSpan={columns} className="ctk-rows__spacer" style={{ blockSize: range.paddingBottom }} />
            </tr>
          ) : null}
        </tbody>
      </table>
    </div>
  );
}

export default WindowedRows;
