'use client';

/**
 * `<MatrixChart>` — counts by two things at once, as a shaded table (OPS-1.7, #8178).
 *
 * The mockup's "Failures by format and stage": formats down the side, stages across the top,
 * each cell the count for the span shown, shaded on a doubling scale so a 1 stands out from
 * nothing and a 30 from a 3. It *is* a table — every number is printed in its cell — so it needs
 * no Data button and colour is never the only signal.
 */

import * as React from 'react';
import { ChartPanel, type PanelSpan } from './ChartPanel';
import { countLevel, OPS_FORMAT } from './opsChartModel';

/** Props for {@link MatrixChart}. */
export interface MatrixChartProps {
  /** Title. */
  title: string;
  /** What the rows are (`"Format"`), the top-left heading. */
  rowHeading: string;
  /** Row names. */
  rows: readonly string[];
  /** Column names. */
  columns: readonly string[];
  /** `counts[row][column]`. */
  counts: readonly (readonly number[])[];
  /** Where the number comes from. */
  source?: string;
  /** Grid columns (default 8). */
  span?: PanelSpan;
  /** `data-testid` of the panel. */
  testId?: string;
}

/**
 * Render a matrix. See {@link MatrixChartProps}.
 *
 * @returns The panel.
 */
export function MatrixChart({ title, rowHeading, rows, columns, counts, source, span = 8, testId }: MatrixChartProps) {
  return (
    <ChartPanel title={title} source={source} span={span} testId={testId}>
      <div className="ops-table-scroll" tabIndex={0} role="region" aria-label={title}>
        <table className="ops-table ops-matrix">
          <caption className="sr-only">{title}</caption>
          <thead>
            <tr>
              <th scope="col">{rowHeading}</th>
              {columns.map((column) => (
                <th key={column} scope="col">
                  {column}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, r) => (
              <tr key={row}>
                <th scope="row">{row}</th>
                {columns.map((column, c) => {
                  const count = counts[r]?.[c] ?? 0;
                  return (
                    <td key={column} className="ops-matrix__cell" data-level={countLevel(count)}>
                      {OPS_FORMAT.n(count)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </ChartPanel>
  );
}
