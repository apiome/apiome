'use client';

/**
 * `<ForecastChart>` — where a steady trend lands, and when it crosses a line (OPS-1.7, #8178).
 *
 * The mockup's "Disk used, with 30-day forecast": the history as a solid line, a straight-line
 * fit carried forward as a dashed one, a shaded band for how sure that is (it widens with
 * distance), and the threshold to act by. The answer the chart exists for is printed on it in
 * words — `71% now, 90% in about 27 days` — so nobody has to read it off the slope.
 *
 * It has its own time axis (the past and the future), so it does not follow the page's zoom or
 * cursor.
 */

import * as React from 'react';
import { ChartPanel, type PanelSpan } from './ChartPanel';
import { useOpsTime } from './OpsTimeContext';
import {
  bandPath,
  crossingTime,
  formatReading,
  isReading,
  linePath,
  linearFit,
  linearScale,
  OPS_FORMAT,
  type OpsUnit,
  type Reading,
} from './opsChartModel';
import { LimitLine, PLOT_BOTTOM, PLOT_LEFT, PLOT_RIGHT, PLOT_TOP, ValueAxis, useMeasuredWidth } from './TimePlot';
import { chartSeriesStyle } from '../mcp/charts/chartTokens';

/** The series colour, from the chart kit's tones (a `currentColor` carrier for the marks). */
const MARK_CLASS = chartSeriesStyle('indigo').textClass;

const DAY = 86_400_000;

/** Props for {@link ForecastChart}. */
export interface ForecastChartProps {
  /** Title. */
  title: string;
  /** History times, ascending; the last is "now". */
  times: readonly number[];
  /** History values. */
  values: readonly Reading[];
  /** How far ahead to project (default 30 days). */
  horizon?: number;
  /** The line to act by. */
  threshold: { value: number; label: string };
  /** Unit (default percent). */
  unit?: OpsUnit;
  /** Top of the axis (default 100). */
  max?: number;
  /** Plot height (default 190). */
  height?: number;
  /** Where the number comes from. */
  source?: string;
  /** Grid columns (default 8). */
  span?: PanelSpan;
  /** `data-testid` of the panel. */
  testId?: string;
}

/**
 * The forecast in words.
 *
 * @param unit Unit.
 * @param now The latest reading.
 * @param crossing When the threshold is reached, or `null`.
 * @param last The latest time.
 * @param threshold The threshold.
 * @returns E.g. `"71% now, 90% in about 27 days"` — also past the drawn horizon, as the mockup
 *   says it: the date is the answer, whether or not the chart reaches it.
 */
export function forecastSentence(
  unit: OpsUnit,
  now: number,
  crossing: number | null,
  last: number,
  threshold: number,
): string {
  const f = OPS_FORMAT[unit];
  if (now >= threshold) return `${f(now)} now, already over ${f(threshold)}`;
  if (crossing === null) return `${f(now)} now, not heading for ${f(threshold)}`;
  const days = Math.max(1, Math.round((crossing - last) / DAY));
  return `${f(now)} now, ${f(threshold)} in about ${days} day${days === 1 ? '' : 's'}`;
}

/**
 * Render a forecast. See {@link ForecastChartProps}.
 *
 * @returns The panel.
 */
export function ForecastChart({
  title,
  times,
  values,
  horizon = 30 * DAY,
  threshold,
  unit = 'pct',
  max = 100,
  height = 190,
  source,
  span = 8,
  testId,
}: ForecastChartProps) {
  const { timeZone } = useOpsTime();
  const [ref, width] = useMeasuredWidth<HTMLDivElement>();
  const format = OPS_FORMAT[unit];
  const first = times[0] ?? 0;
  const last = times[times.length - 1] ?? 0;
  const end = last + horizon;
  const fit = React.useMemo(() => linearFit(times, values), [times, values]);
  const nowValue = [...values].reverse().find(isReading) ?? null;
  const crossing = fit ? crossingTime(fit, threshold.value, last) : null;
  const sentence =
    nowValue === null ? 'No readings yet' : forecastSentence(unit, nowValue, crossing, last, threshold.value);
  const day = (t: number) => new Intl.DateTimeFormat('en-GB', { month: 'short', day: 'numeric', timeZone }).format(t);

  const x = linearScale(first, end, PLOT_LEFT, width - PLOT_RIGHT);
  const y = linearScale(0, max, height - PLOT_BOTTOM, PLOT_TOP + 4);
  const frame = { width, height, left: PLOT_LEFT, x, span: [first, end] as const };
  const project = (t: number) => (fit && nowValue !== null ? nowValue + fit.slope * (t - last) : null);
  const ahead = [last, last + horizon / 2, end];
  const spreadAt = (t: number) => (fit ? 2 * fit.spread + Math.abs(fit.slope) * (t - last) * 0.4 : 0);
  const projected = ahead.map(project);
  const high = ahead.map((t, i) => (projected[i] === null ? null : Math.min(max, (projected[i] as number) + spreadAt(t))));
  const low = ahead.map((t, i) => (projected[i] === null ? null : Math.max(0, (projected[i] as number) - spreadAt(t))));
  const ticks = [-28, -14, 0, 14, 28].map((d) => last + d * DAY).filter((t) => t >= first && t <= end);

  const table = () => {
    const step = Math.max(1, Math.floor(times.length / 30));
    const rows: string[][] = [];
    for (let i = 0; i < times.length; i += step) rows.push([day(times[i]), formatReading(unit, values[i]), '']);
    for (let d = 7; d * DAY <= horizon; d += 7) {
      const t = last + d * DAY;
      const p = project(t);
      rows.push([day(t), '', p === null ? '' : `${format(Math.max(0, p - spreadAt(t)))} to ${format(Math.min(max, p + spreadAt(t)))}`]);
    }
    return { columns: ['Day', 'Measured', 'Forecast'], rows };
  };

  return (
    <ChartPanel
      title={title}
      source={source}
      span={span}
      table={table}
      tableNote={`Measured readings, then the forecast a week at a time. ${threshold.label}: ${format(threshold.value)}.`}
      testId={testId}
    >
      <div ref={ref}>
        <svg
          className="ops-plot__svg"
          width={width}
          height={height}
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label={`${title}: ${sentence}`}
        >
          <ValueAxis frame={frame} y={y} domain={[0, max]} format={format} />
          <g className="ops-axis" aria-hidden>
            {ticks.map((t) => (
              <text key={t} className="ops-axis__label" x={x(t)} y={height - 4} textAnchor="middle">
                {t === last ? 'Today' : day(t)}
              </text>
            ))}
          </g>
          <g className={MARK_CLASS} aria-hidden>
            <path className="ops-forecast__band" d={bandPath(ahead, high, low, [0, 2], x, y)} />
            <path className="ops-line ops-line--previous" d={linePath(ahead, projected, [0, 2], x, y)} />
            <path className="ops-line" d={linePath(times, values, [0, times.length - 1], x, y)} />
          </g>
          <LimitLine frame={frame} y={y} value={threshold.value} top={max} text={`${threshold.label} ${format(threshold.value)}`} />
          {nowValue !== null ? (
            <text
              className="ops-forecast__sentence"
              // A narrow panel has no room right of "now": the sentence ends at the right edge instead.
              x={width < 560 ? width - PLOT_RIGHT : x(last) + 8}
              textAnchor={width < 560 ? 'end' : 'start'}
              y={Math.min(height - PLOT_BOTTOM - 6, y(nowValue) + 24)}>
              {sentence}
            </text>
          ) : null}
        </svg>
      </div>
    </ChartPanel>
  );
}
