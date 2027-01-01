'use client';

/**
 * `<TimeChart>` — lines or a stacked area over time (OPS-1.7, #8178).
 *
 * The workhorse of the operations page (`docs/mockups/ops-dashboard/index.html`): latency
 * percentiles, error rate, requests by result, queue depth. It shares the page's span, zoom,
 * compare switch, event marks and cursor through {@link OpsTimeProvider}.
 *
 * - `kind="line"` draws each series as a 2 px line; a chart of **one** series also gets a soft
 *   fill under it, as in the mockup.
 * - `kind="stack"` adds the series up, bottom band first; the readout adds a Total row.
 * - **Gaps** (`null`) break the line or the stack — never drawn as zero.
 * - **Compare** draws each series' `previous` values dashed (a stack: its previous total).
 * - **Limit** draws a dashed line with its name and value; the axis grows to show it when the data
 *   comes within reach of it.
 * - **Stopped** (`stoppedAt`) shades everything after a source's last reading, with "No readings" on
 *   it; the readout there names the source instead of a value (OPS-1.23, #8196).
 */

import * as React from 'react';
import { cn } from '@lib/utils';
import type { ChartSeriesTone } from '../mcp/charts/chartTokens';
import { ChartPanel, legendTextClass, useHiddenSeries, type PanelSpan } from './ChartPanel';
import { useOpsTime } from './OpsTimeContext';
import {
  bandPath,
  describeReadings,
  formatReading,
  formatTime,
  linePath,
  linearScale,
  nearestIndex,
  NO_READING,
  OPS_FORMAT,
  stackSeries,
  stackTotals,
  valueDomain,
  visibleRange,
  type OpsUnit,
  type Reading,
} from './opsChartModel';
import {
  EventMarks,
  LimitLine,
  PLOT_BOTTOM,
  PLOT_TOP,
  StoppedArea,
  TimeAxis,
  TimePlot,
  ValueAxis,
  plotFrame,
  useMeasuredWidth,
  type ReadoutRow,
} from './TimePlot';

/** One series of a time chart. */
export interface TimeSeries {
  /** Stable id (used for the legend's hide state). */
  id: string;
  /** Its name, in the legend and the readout. */
  name: string;
  /** Its colour; defaults to its place in the categorical order. */
  tone?: ChartSeriesTone;
  /** One value per time; `null` is a gap. */
  values: readonly Reading[];
  /** The previous period's values at the same offsets, drawn dashed when compare is on. */
  previous?: readonly Reading[];
}

/** A limit line. */
export interface ChartLimit {
  /** Where. */
  value: number;
  /** What it is (`"Alert"`, `"Target p99"`). */
  label: string;
}

/** A source that stopped answering. */
export interface ChartStop {
  /** Its last reading, in epoch milliseconds. */
  at: number;
  /** What it is (`"PostgreSQL"`). */
  source: string;
}

/** Props for {@link TimeChart}. */
export interface TimeChartProps {
  /** Title. */
  title: string;
  /** Lines or a stack (default lines). */
  kind?: 'line' | 'stack';
  /** Reading times, ascending, shared by every series. */
  times: readonly number[];
  /** The series. */
  series: readonly TimeSeries[];
  /** Unit of the values (default a plain number). */
  unit?: OpsUnit;
  /** Plot height in px (default 150, the mockup's). */
  height?: number;
  /** Pin the bottom of the axis. */
  min?: number;
  /** Pin the top of the axis. */
  max?: number;
  /** A limit line. */
  limit?: ChartLimit;
  /** Set when what the chart is read from does not answer: everything after is shaded. */
  stopped?: ChartStop;
  /** Where the number comes from. */
  source?: string;
  /** Grid columns (default 4). */
  span?: PanelSpan;
  /** `data-testid` of the panel. */
  testId?: string;
}

/**
 * Render a time chart. See {@link TimeChartProps}.
 *
 * @returns The panel.
 */
export function TimeChart({
  title,
  kind = 'line',
  times,
  series,
  unit = 'n',
  height = 150,
  min,
  max,
  limit,
  stopped,
  source,
  span: columns,
  testId,
}: TimeChartProps) {
  const chartId = React.useId();
  const { span, compare, events, timeZone } = useOpsTime();
  const [ref, width] = useMeasuredWidth<HTMLDivElement>();
  const [hidden, toggle] = useHiddenSeries(series.map((s) => s.id));
  const stacked = kind === 'stack';
  const format = OPS_FORMAT[unit];
  const stoppedAt = stopped?.at;
  const stoppedSource = stopped?.source;

  // Tone classes follow a series' place in the full list, so hiding one does not recolour the rest.
  const shown = React.useMemo(
    () =>
      series
        .map((s, index) => ({ ...s, toneClass: legendTextClass(s, index) }))
        .filter((s) => !hidden.has(s.id)),
    [series, hidden],
  );

  const drawing = React.useMemo(() => {
    const frame = plotFrame(span, width, height);
    const range = visibleRange(times, span);
    const layers = stacked ? stackSeries(shown.map((s) => s.values), times.length) : null;
    const previousTotals =
      stacked && compare ? stackTotals(shown.map((s) => s.previous ?? []), times.length) : null;
    const forDomain = [
      ...(layers ? [stackTotals(shown.map((s) => s.values), times.length)] : shown.map((s) => s.values)),
      ...(compare ? (previousTotals ? [previousTotals] : shown.map((s) => s.previous ?? [])) : []),
    ];
    const domain = valueDomain({ series: forDomain, range, limit: limit?.value, min, max });
    const y = linearScale(domain[0], domain[1], height - PLOT_BOTTOM, PLOT_TOP + 4);
    const extent = [PLOT_TOP, height - PLOT_BOTTOM] as const;

    return (
      <>
        <ValueAxis frame={frame} y={y} domain={domain} format={format} />
        <TimeAxis frame={frame} timeZone={timeZone} />
        {stoppedAt !== undefined ? <StoppedArea frame={frame} since={stoppedAt} extent={extent} /> : null}
        <EventMarks frame={frame} events={events} extent={extent} />
        <g className="ops-series">
          {layers
            ? shown.map((s, i) => (
                <path
                  key={s.id}
                  className={cn('ops-band', s.toneClass)}
                  d={bandPath(times, layers[i].high, layers[i].low, range, frame.x, y)}
                />
              ))
            : shown.map((s) => (
                <g key={s.id} className={s.toneClass}>
                  {shown.length === 1 ? (
                    <path
                      className="ops-area"
                      d={bandPath(times, s.values, s.values.map((v) => (v === null ? null : domain[0])), range, frame.x, y)}
                    />
                  ) : null}
                  {compare && s.previous ? (
                    <path className="ops-line ops-line--previous" d={linePath(times, s.previous, range, frame.x, y)} />
                  ) : null}
                  <path className="ops-line" d={linePath(times, s.values, range, frame.x, y)} />
                </g>
              ))}
          {previousTotals ? (
            <path className="ops-line ops-line--previous ops-line--total" d={linePath(times, previousTotals, range, frame.x, y)} />
          ) : null}
        </g>
        {limit ? (
          <LimitLine frame={frame} y={y} value={limit.value} top={domain[1]} text={`${limit.label} ${format(limit.value)}`} />
        ) : null}
      </>
    );
  }, [span, width, height, times, stacked, shown, compare, limit, min, max, format, timeZone, events, stoppedAt]);

  const frame = React.useMemo(() => plotFrame(span, width, height), [span, width, height]);

  const readout = React.useCallback(
    (t: number): ReadoutRow[] => {
      if (stoppedAt !== undefined && t > stoppedAt) return [{ name: `${stoppedSource} did not answer`, value: NO_READING }];
      const i = nearestIndex(times, t);
      const rows: ReadoutRow[] = shown.map((s) => ({
        name: s.name,
        value: formatReading(unit, s.values[i]),
        toneClass: s.toneClass,
      }));
      if (compare) {
        shown.forEach((s) => {
          if (s.previous) rows.push({ name: `${s.name}, previous period`, value: formatReading(unit, s.previous[i]) });
        });
      }
      if (stacked && shown.length > 1) {
        const total = stackTotals(shown.map((s) => [s.values[i]]), 1)[0];
        rows.push({ name: 'Total', value: formatReading(unit, total) });
      }
      return rows;
    },
    [times, shown, unit, compare, stacked, stoppedAt, stoppedSource],
  );

  const table = React.useCallback(() => {
    const [lo, hi] = visibleRange(times, span);
    const columns = ['Time', ...series.flatMap((s) => (compare && s.previous ? [s.name, `${s.name}, previous`] : [s.name]))];
    const rows: string[][] = [];
    for (let i = lo; i <= hi; i++) {
      rows.push([
        formatTime(times[i], span[1] - span[0], timeZone),
        ...series.flatMap((s) =>
          compare && s.previous
            ? [formatReading(unit, s.values[i]), formatReading(unit, s.previous[i])]
            : [formatReading(unit, s.values[i])],
        ),
      ]);
    }
    return { columns, rows };
  }, [times, span, series, compare, unit, timeZone]);

  const [lo, hi] = visibleRange(times, span);
  const summary = [
    ...shown.map((s) => `${s.name}: ${describeReadings(unit, s.values.slice(lo, hi + 1))}`),
    ...(stoppedAt !== undefined && stoppedAt < span[1]
      ? [`no readings since ${formatTime(stoppedAt, span[1] - span[0], timeZone)}: ${stoppedSource} did not answer`]
      : []),
  ].join('; ');

  return (
    <ChartPanel
      title={title}
      source={source}
      span={columns}
      legend={series}
      boxSwatches={stacked}
      hidden={hidden}
      onToggle={toggle}
      table={table}
      tableNote={limit ? `Every reading in the span on screen. ${limit.label}: ${format(limit.value)}.` : undefined}
      testId={testId}
    >
      <div ref={ref}>
        <TimePlot
          chartId={chartId}
          label={`${title}${stacked ? ', stacked' : ''}. ${summary}`}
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
