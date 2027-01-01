'use client';

/**
 * `<ForecastChart>` — where a steady trend lands, and when it crosses a line (OPS-1.7, #8178).
 *
 * The mockup's "Disk used, with 30-day forecast": the history as a solid line, a straight-line
 * fit carried forward as a dashed one, a shaded band for how sure that is (it widens with
 * distance), and the threshold to act by. The answer the chart exists for is printed on it in
 * words — `71% now, 90% in about 27 days, between 19 and 45` — so nobody has to read it off the
 * slope, and the range is where the band meets the threshold. With under a week of readings there
 * is no forecast (OPS-1.10, #8181): the history is drawn, and the words say how much more it takes.
 *
 * It has its own time axis (the past and the future), so it does not follow the page's zoom or
 * cursor.
 */

import * as React from 'react';
import { ChartPanel, type PanelSpan } from './ChartPanel';
import { useOpsTime } from './OpsTimeContext';
import {
  bandPath,
  forecast,
  forecastSpread,
  formatReading,
  linePath,
  linearScale,
  OPS_FORMAT,
  type Forecast,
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

/** Past this, a date is not worth saying. */
const FAR_DAYS = 365;

/** Whole days from the last reading to a time, at least one. */
const daysTo = (t: number, last: number) => Math.max(1, Math.round((t - last) / DAY));

/**
 * The forecast in words: the answer, and how sure it is.
 *
 * @param unit Unit.
 * @param result The forecast.
 * @param threshold The threshold.
 * @returns E.g. `"71% now, 90% in about 45 days, between 32 and 75"`, also past the drawn horizon,
 *   as the mockup says it: the date is the answer, whether or not the chart reaches it. With under
 *   a week of readings it gives the reading and no date.
 */
export function forecastSentence(unit: OpsUnit, result: Forecast, threshold: number): string {
  const f = OPS_FORMAT[unit];
  if (result.now === null) return 'No readings yet';
  const now = `${f(result.now)} now`;
  if (result.state === 'short') {
    const days = Math.floor(result.history / DAY);
    return `${now}. No forecast yet: ${days} day${days === 1 ? '' : 's'} of readings, and it takes 7`;
  }
  if (result.state === 'over') return `${now}, already over ${f(threshold)}`;
  if (result.state !== 'heading' || result.crossing === null) return `${now}, not heading for ${f(threshold)}`;
  const days = daysTo(result.crossing, result.last);
  if (days > FAR_DAYS) return `${now}, ${f(threshold)} more than a year away`;
  const soonest = daysTo(result.earliest ?? result.crossing, result.last);
  const latest = daysTo(result.latest ?? result.crossing, result.last);
  const about = `${now}, ${f(threshold)} in about ${days} day${days === 1 ? '' : 's'}`;
  if (soonest === latest) return about;
  return `${about}, between ${soonest} and ${latest > FAR_DAYS ? 'more than a year' : latest}`;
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
  const result = React.useMemo(() => forecast(times, values, threshold.value), [times, values, threshold.value]);
  // The future starts at the latest reading; with none, at the end of the times asked for.
  const { fit, now: nowValue, last } = result;
  const end = last + horizon;
  const sentence = forecastSentence(unit, result, threshold.value);
  const day = (t: number) => new Intl.DateTimeFormat('en-GB', { month: 'short', day: 'numeric', timeZone }).format(t);

  const x = linearScale(first, end, PLOT_LEFT, width - PLOT_RIGHT);
  const y = linearScale(0, max, height - PLOT_BOTTOM, PLOT_TOP + 4);
  const frame = { width, height, left: PLOT_LEFT, x, span: [first, end] as const };
  const project = (t: number) => (fit && nowValue !== null ? nowValue + fit.slope * (t - last) : null);
  const ahead = [last, last + horizon / 2, end];
  const spreadAt = (t: number) => (fit ? forecastSpread(fit, t - last) : 0);
  const projected = ahead.map(project);
  const high = ahead.map((t, i) => (projected[i] === null ? null : Math.min(max, (projected[i] as number) + spreadAt(t))));
  const low = ahead.map((t, i) => (projected[i] === null ? null : Math.max(0, (projected[i] as number) - spreadAt(t))));
  const ticks = [-28, -14, 0, 14, 28].map((d) => last + d * DAY).filter((t) => t >= first && t <= end);

  const table = () => {
    const step = Math.max(1, Math.floor(times.length / 30));
    const rows: string[][] = [];
    for (let i = 0; i < times.length; i += step) rows.push([day(times[i]), formatReading(unit, values[i]), '']);
    for (let d = 7; fit && d * DAY <= horizon; d += 7) {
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
      tableNote={`${
        fit ? 'Measured readings, then the forecast a week at a time' : 'Measured readings. A forecast takes a week of them'
      }. ${threshold.label}: ${format(threshold.value)}.`}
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
