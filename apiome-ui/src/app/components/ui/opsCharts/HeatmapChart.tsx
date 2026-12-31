'use client';

/**
 * `<HeatmapChart>` — how a distribution moves over time (OPS-1.7, #8178).
 *
 * The mockup's "Response time distribution, REST": one column per moment, one row per latency
 * bucket (a log scale, as a histogram's buckets are), each cell shaded by its share of that
 * column's requests. An optional overlay line — the p99 — is drawn across it.
 *
 * The shade is a single hue at seven strengths (`.ops-heat__cell[data-level]`), not a rainbow,
 * so it reads the same in every theme and to a reader who sees few colours; the readout and the
 * Data table carry the counts. A column with no readings at all is left empty — a gap, not a
 * column of zeros.
 */

import * as React from 'react';
import { ChartPanel, type PanelSpan } from './ChartPanel';
import { useOpsTime } from './OpsTimeContext';
import {
  bucketPosition,
  formatReading,
  formatTime,
  heatLevel,
  isReading,
  linePath,
  nearestIndex,
  OPS_FORMAT,
  visibleRange,
  type OpsUnit,
  type Reading,
} from './opsChartModel';
import {
  EventMarks,
  PLOT_BOTTOM,
  PLOT_RIGHT,
  PLOT_TOP,
  TimeAxis,
  TimePlot,
  plotFrame,
  useMeasuredWidth,
  type ReadoutRow,
} from './TimePlot';
import { chartSeriesStyle } from '../mcp/charts/chartTokens';

/** The overlay's swatch colour in the readout: the orange the overlay line is drawn in. */
const OVERLAY_CLASS = chartSeriesStyle('orange').textClass;

/** Props for {@link HeatmapChart}. */
export interface HeatmapChartProps {
  /** Title. */
  title: string;
  /** Column times, ascending. */
  times: readonly number[];
  /** Upper bound of each bucket, ascending (`[5, 10, 20, …]` ms). */
  uppers: readonly number[];
  /** Counts per column, per bucket: `counts[column][bucket]`. A `null` column is a gap. */
  counts: readonly (readonly number[] | null)[];
  /** Unit of the bucket bounds (default ms). */
  unit?: OpsUnit;
  /** A line drawn over the cells, in the same unit (the p99). */
  overlay?: { name: string; values: readonly Reading[] };
  /** Plot height (default 270, the mockup's). */
  height?: number;
  /** Where the number comes from. */
  source?: string;
  /** Grid columns (default 8). */
  span?: PanelSpan;
  /** `data-testid` of the panel. */
  testId?: string;
}

/**
 * Render a heatmap. See {@link HeatmapChartProps}.
 *
 * @returns The panel.
 */
export function HeatmapChart({
  title,
  times,
  uppers,
  counts,
  unit = 'ms',
  overlay,
  height = 270,
  source,
  span: columns = 8,
  testId,
}: HeatmapChartProps) {
  const chartId = React.useId();
  const { span, events, timeZone } = useOpsTime();
  const [ref, width] = useMeasuredWidth<HTMLDivElement>();
  const format = OPS_FORMAT[unit];
  const frame = React.useMemo(() => plotFrame(span, width, height), [span, width, height]);
  const rowHeight = (height - PLOT_TOP - PLOT_BOTTOM) / Math.max(1, uppers.length);
  const bottom = height - PLOT_BOTTOM;

  const drawing = React.useMemo(() => {
    const [lo, hi] = visibleRange(times, span);
    const step = times.length > 1 ? (times[times.length - 1] - times[0]) / (times.length - 1) : span[1] - span[0];
    const cells: React.ReactNode[] = [];
    for (let c = lo; c <= hi; c++) {
      const column = counts[c];
      if (!column) continue;
      const total = column.reduce((a, b) => a + b, 0);
      if (!(total > 0)) continue;
      const x0 = Math.max(frame.left, frame.x(times[c] - step / 2));
      const x1 = Math.min(width - PLOT_RIGHT, frame.x(times[c] + step / 2));
      if (x1 - x0 < 0.5) continue;
      column.forEach((count, b) => {
        const level = heatLevel(count / total);
        if (level === 0) return;
        cells.push(
          <rect
            key={`${c}-${b}`}
            className="ops-heat__cell"
            data-level={level}
            x={x0.toFixed(1)}
            y={(bottom - (b + 1) * rowHeight).toFixed(1)}
            width={Math.max(0.5, x1 - x0 - 1).toFixed(1)}
            height={Math.max(0.5, rowHeight - 1).toFixed(1)}
          />,
        );
      });
    }
    const overlayY = (v: number) => bottom - bucketPosition(v, uppers) * rowHeight;
    const overlayPath = overlay ? linePath(times, overlay.values, [lo, hi], frame.x, overlayY) : '';
    const last = overlay ? [...overlay.values.slice(lo, hi + 1)].reverse().find(isReading) : undefined;
    return (
      <>
        <g className="ops-axis" aria-hidden>
          {uppers.map((upper, b) =>
            b % 2 === 0 ? (
              <text key={upper} className="ops-axis__label" x={frame.left - 6} y={bottom - (b + 1) * rowHeight + 4} textAnchor="end">
                {format(upper)}
              </text>
            ) : null,
          )}
        </g>
        <TimeAxis frame={frame} timeZone={timeZone} />
        <g aria-hidden>{cells}</g>
        <EventMarks frame={frame} events={events} extent={[PLOT_TOP, bottom]} />
        {overlay ? (
          <g aria-hidden>
            <path className="ops-heat__halo" d={overlayPath} />
            <path className="ops-heat__overlay" d={overlayPath} />
            {last !== undefined ? (
              <text className="ops-heat__overlay-label" x={width - PLOT_RIGHT - 4} y={overlayY(last) - 9} textAnchor="end">
                {`${overlay.name} ${format(last)}`}
              </text>
            ) : null}
          </g>
        ) : null}
      </>
    );
  }, [times, span, counts, frame, width, bottom, rowHeight, uppers, overlay, format, timeZone, events]);

  const bucketName = React.useCallback(
    (b: number) => (b === 0 ? `under ${format(uppers[0])}` : `${format(uppers[b - 1])} to ${format(uppers[b])}`),
    [format, uppers],
  );

  const readout = React.useCallback(
    (t: number): ReadoutRow[] => {
      const i = nearestIndex(times, t);
      const column = counts[i];
      const rows: ReadoutRow[] = [];
      if (overlay) rows.push({ name: overlay.name, value: formatReading(unit, overlay.values[i]), toneClass: OVERLAY_CLASS });
      if (!column) return [...rows, { name: 'Requests', value: 'No reading' }];
      const total = column.reduce((a, b) => a + b, 0);
      let most = 0;
      let slowest = -1;
      column.forEach((count, b) => {
        if (count > column[most]) most = b;
        if (count > 0) slowest = b;
      });
      rows.push({ name: 'Requests', value: OPS_FORMAT.n(total) });
      if (total > 0) {
        rows.push({ name: 'Most requests', value: bucketName(most) });
        rows.push({ name: 'Slowest seen', value: bucketName(slowest) });
      }
      return rows;
    },
    [times, counts, overlay, unit, bucketName],
  );

  const table = React.useCallback(() => {
    const [lo, hi] = visibleRange(times, span);
    const rows: string[][] = [];
    for (let i = lo; i <= hi; i++) {
      const column = counts[i];
      rows.push([
        formatTime(times[i], span[1] - span[0], timeZone),
        ...(overlay ? [formatReading(unit, overlay.values[i])] : []),
        ...uppers.map((_, b) => (column ? OPS_FORMAT.n(column[b] ?? 0) : 'No reading')),
      ]);
    }
    return { columns: ['Time', ...(overlay ? [overlay.name] : []), ...uppers.map((_, b) => bucketName(b))], rows };
  }, [times, span, counts, overlay, unit, uppers, timeZone, bucketName]);

  return (
    <ChartPanel
      title={title}
      source={source}
      span={columns}
      table={table}
      tableNote="Requests in each bucket, for every reading in the span on screen."
      testId={testId}
    >
      <div ref={ref}>
        <TimePlot
          chartId={chartId}
          label={`${title}: requests by time and bucket, darker where more of them fell${overlay ? `, with the ${overlay.name} drawn over it` : ''}`}
          frame={frame}
          times={times}
          readout={readout}
        >
          {drawing}
        </TimePlot>
      </div>
    </ChartPanel>
  );
}
