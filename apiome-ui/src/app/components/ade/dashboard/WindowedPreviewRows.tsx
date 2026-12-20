'use client';

/**
 * The import preview's long lists (RCU-56, #7860): the schema list, the schema tree and the
 * per-property override tables. A document can have thousands of schemas and tens of thousands of
 * properties, so past {@link SCHEMA_PREVIEW_VIRTUALIZE_ABOVE} rows only those near the viewport are
 * mounted.
 */

import * as React from 'react';

import { useWindowedRows } from '@/app/hooks/useWindowedRows';
import { SCHEMA_PREVIEW_VIRTUALIZE_ABOVE } from '@/app/utils/preview-budgets';

/** What both lists take. */
interface WindowedRowsProps<T> {
  /** Every row, in order. */
  rows: readonly T[];
  /** A stable key of a row. */
  rowKey: (row: T) => string;
  /** Draws one row. Its element must carry `data-windowed-row`. */
  renderRow: (row: T) => React.ReactElement;
  /** What the list is, for assistive technology. */
  label: string;
  /** Classes of the scrolling element. */
  className: string;
}

/**
 * A scrolling list of `<div>` rows.
 *
 * @param props The rows and how to draw one.
 * @returns The scrolling region.
 */
export function WindowedList<T>({ rows, rowKey, renderRow, label, className }: WindowedRowsProps<T>) {
  const { viewportProps, startIndex, endIndex, spaceBefore, spaceAfter } = useWindowedRows(
    rows.length,
    SCHEMA_PREVIEW_VIRTUALIZE_ABOVE
  );
  return (
    <div {...viewportProps} role="group" aria-label={label} className={className}>
      {spaceBefore > 0 ? <div aria-hidden style={{ blockSize: spaceBefore }} /> : null}
      {rows.slice(startIndex, endIndex).map((row) => (
        <React.Fragment key={rowKey(row)}>{renderRow(row)}</React.Fragment>
      ))}
      {spaceAfter > 0 ? <div aria-hidden style={{ blockSize: spaceAfter }} /> : null}
    </div>
  );
}

/**
 * A scrolling table.
 *
 * @param props The rows and how to draw one `<tr>`, plus the column headings.
 * @returns The scrolling region holding the table.
 */
export function WindowedTable<T>({
  rows,
  rowKey,
  renderRow,
  label,
  className,
  columns,
}: WindowedRowsProps<T> & {
  /** The column headings. */
  columns: readonly string[];
}) {
  const { viewportProps, startIndex, endIndex, spaceBefore, spaceAfter } = useWindowedRows(
    rows.length,
    SCHEMA_PREVIEW_VIRTUALIZE_ABOVE
  );
  /** A row standing in for the ones that are not mounted. */
  const spacer = (height: number) =>
    height > 0 ? (
      <tr aria-hidden>
        <td colSpan={columns.length} style={{ blockSize: height }} />
      </tr>
    ) : null;
  return (
    <div {...viewportProps} role="group" aria-label={label} className={className}>
      <table className="w-full text-sm" aria-rowcount={rows.length + 1}>
        <thead>
          <tr className="border-b border-border sticky top-0 bg-subtle">
            {columns.map((column) => (
              <th key={column} className="text-left py-2 font-medium text-fg">{column}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {spacer(spaceBefore)}
          {rows.slice(startIndex, endIndex).map((row) => (
            <React.Fragment key={rowKey(row)}>{renderRow(row)}</React.Fragment>
          ))}
          {spacer(spaceAfter)}
        </tbody>
      </table>
    </div>
  );
}
