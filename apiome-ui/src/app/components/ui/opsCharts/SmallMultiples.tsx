'use client';

/**
 * `<SmallMultiples>` — one small chart per thing, on one scale (OPS-1.7, #8178).
 *
 * The mockup's "Processor by container, % of its limit": ten containers, each its own little
 * line, all on the same 0–100 axis so a reader compares heights at a glance. Every cell shows the
 * shared cursor; the cell pointed at shows the readout of **all** the cells at that moment.
 *
 * Each cell's header says `now 34%, peak ▲ 88%` — the ▲ marks a peak at or over `warnAt`, so a
 * hot container is flagged in text, not only by the height of its line.
 */

import * as React from 'react';
import { ChartPanel, type PanelSpan } from './ChartPanel';
import { useOpsTime } from './OpsTimeContext';
import {
  bandPath,
  formatReading,
  formatTime,
  isReading,
  linePath,
  linearScale,
  nearestIndex,
  visibleRange,
  type OpsUnit,
  type Reading,
} from './opsChartModel';
import { TimePlot, plotFrame, useMeasuredWidth, type ReadoutRow } from './TimePlot';
import { chartSeriesStyle } from '../mcp/charts/chartTokens';

/** The series colour, from the chart kit's tones (a `currentColor` carrier for the marks). */
const MARK_CLASS = chartSeriesStyle('indigo').textClass;

/** One small chart. */
export interface MultipleItem {
  /** Its name. */
  name: string;
  /** One value per time; `null` is a gap. */
  values: readonly Reading[];
}

/** Props for {@link SmallMultiples}. */
export interface SmallMultiplesProps {
  /** Title. */
  title: string;
  /** Reading times, ascending. */
  times: readonly number[];
  /** The charts. */
  items: readonly MultipleItem[];
  /** Unit (default percent). */
  unit?: OpsUnit;
  /** Top of every cell's axis (default 100). */
  max?: number;
  /** A peak at or over this is flagged ▲ (default 85). */
  warnAt?: number;
  /** Where the number comes from. */
  source?: string;
  /** Grid columns (default 12). */
  span?: PanelSpan;
  /** `data-testid` of the panel. */
  testId?: string;
}

/** Cell height, as in the mockup. */
const CELL_HEIGHT = 74;
/** Gap between cells. */
const GAP = 12;
/** Narrowest a cell may be. */
const MIN_CELL = 210;

/**
 * Render small multiples. See {@link SmallMultiplesProps}.
 *
 * @returns The panel.
 */
export function SmallMultiples({
  title,
  times,
  items,
  unit = 'pct',
  max = 100,
  warnAt = 85,
  source,
  span: columns = 12,
  testId,
}: SmallMultiplesProps) {
  const chartId = React.useId();
  const { span, timeZone } = useOpsTime();
  const [ref, width] = useMeasuredWidth<HTMLDivElement>();
  const perRow = Math.max(2, Math.floor(width / MIN_CELL));
  const cellWidth = Math.max(60, Math.floor((width - (perRow - 1) * GAP) / perRow));
  const frame = React.useMemo(() => plotFrame(span, cellWidth, CELL_HEIGHT, 0), [span, cellWidth]);
  const y = React.useMemo(() => linearScale(0, max, CELL_HEIGHT - 2, 4), [max]);
  const [lo, hi] = visibleRange(times, span);
  // The cell headers are a glance, so a percentage is whole, as in the mockup; the readout and
  // the Data table keep the unit's full precision.
  const short = (value: number | null) =>
    value === null ? formatReading(unit, null) : unit === 'pct' ? `${Math.round(value)}%` : formatReading(unit, value);

  const readout = React.useCallback(
    (t: number): ReadoutRow[] => {
      const i = nearestIndex(times, t);
      return items.map((item) => ({ name: item.name, value: formatReading(unit, item.values[i]) }));
    },
    [times, items, unit],
  );

  const table = React.useCallback(() => {
    const rows: string[][] = [];
    for (let i = lo; i <= hi; i++) {
      rows.push([formatTime(times[i], span[1] - span[0], timeZone), ...items.map((item) => formatReading(unit, item.values[i]))]);
    }
    return { columns: ['Time', ...items.map((item) => item.name)], rows };
  }, [lo, hi, times, span, items, unit, timeZone]);

  return (
    <ChartPanel title={title} source={source} span={columns} table={table} testId={testId}>
      <div ref={ref} className="ops-multiples" style={{ '--ops-multiples-columns': perRow } as React.CSSProperties}>
        {items.map((item, index) => {
          const visible = item.values.slice(lo, hi + 1).filter(isReading);
          const peak = visible.length ? Math.max(...visible) : null;
          const now = [...visible].pop();
          const line = linePath(times, item.values, [lo, hi], frame.x, y);
          const floor = item.values.map((v) => (isReading(v) ? 0 : null));
          return (
            <div key={item.name} className="ops-multiples__cell">
              <div className="ops-multiples__head">
                <span className="ops-multiples__name">{item.name}</span>
                <span className="ops-multiples__note">
                  now {short(now ?? null)}, peak {peak !== null && peak >= warnAt ? '▲ ' : ''}
                  {short(peak)}
                </span>
              </div>
              <TimePlot
                chartId={`${chartId}-${index}`}
                label={`${item.name}: now ${short(now ?? null)}, peak ${short(peak)}`}
                frame={frame}
                times={times}
                readout={readout}
                cursorExtent={[0, CELL_HEIGHT]}
                focusable={index === 0}
              >
                <path className="ops-axis__grid" d={`M0 ${y(max)}H${cellWidth}M0 ${y(max / 2)}H${cellWidth}`} />
                <path className="ops-axis__base" d={`M0 ${y(0)}H${cellWidth}`} />
                <g className={MARK_CLASS}>
                  <path className="ops-area" d={bandPath(times, item.values, floor, [lo, hi], frame.x, y)} />
                  <path className="ops-line" d={line} />
                </g>
              </TimePlot>
            </div>
          );
        })}
      </div>
    </ChartPanel>
  );
}
