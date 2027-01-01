'use client';

/**
 * `<HealthStrip>` — one row of blocks per service, over time (OPS-1.7, #8178).
 *
 * The mockup's "Service health" and "Alerts firing" strips. Each row is a service (or a rule);
 * each block is a slice of the span, at the **worst** state any reading in that slice had,
 * because a minute of failing inside a healthy quarter hour is what the strip is there to show.
 *
 * **State is shape first, colour second.** Healthy is a full block, a warning a thin one,
 * failing a tall one (in `calm` mode — alerts — quiet is a flat line instead, so a page of quiet
 * rules is quiet to look at). The key under the strip says so in words, and the readout and the
 * Data table name each state. A slice with no readings is an empty outline: a gap. A slice is never
 * shorter than the time between two readings, so an outline always means that one is missing.
 */

import * as React from 'react';
import { cn } from '@lib/utils';
import { ChartPanel, type PanelSpan } from './ChartPanel';
import { OPS_EVENT_WORDS, useOpsTime } from './OpsTimeContext';
import { formatTime, lowerBound, nearestIndex, NO_READING, visibleRange } from './opsChartModel';
import { PLOT_RIGHT, TimeAxis, TimePlot, plotFrame, useMeasuredWidth, type ReadoutRow } from './TimePlot';

/** A row's state at one reading: 0 healthy, 1 warning, 2 failing, `null` no reading. */
export type HealthLevel = 0 | 1 | 2 | null;

/** One row of the strip. */
export interface HealthRow {
  /** Service or rule name. */
  name: string;
  /** One level per time. */
  levels: readonly HealthLevel[];
}

/** Props for {@link HealthStrip}. */
export interface HealthStripProps {
  /** Title. */
  title: string;
  /** Reading times, ascending. */
  times: readonly number[];
  /** The rows. */
  rows: readonly HealthRow[];
  /** Words for each level, `[healthy, warning, failing]`. */
  words?: readonly [string, string, string];
  /** Alerts mode: quiet is a flat line, and the readout lists only the rules that are not quiet. */
  calm?: boolean;
  /** Width of the row names (default 80). */
  labelWidth?: number;
  /** Extra readout rows at a reading index (the mockup adds 5xx and p99). */
  more?: (index: number) => ReadoutRow[];
  /** List the events in the span under the strip (default true). */
  listEvents?: boolean;
  /** Where the number comes from. */
  source?: string;
  /** Grid columns (default 12). */
  span?: PanelSpan;
  /** `data-testid` of the panel. */
  testId?: string;
}

/** Height of one row. */
const ROW = 20;
/** Room for the time labels under the rows. */
const AXIS = 18;
/** Narrowest a block may be. */
const BLOCK = 7;
/** Block heights for healthy, warning, failing. */
const HEIGHTS = [14, 9, 15] as const;
/** In calm mode, quiet is a flat line. */
const CALM_HEIGHTS = [3, 9, 15] as const;
/** Default words. */
const DEFAULT_WORDS = ['healthy', 'slow', 'failing its target'] as const;

/**
 * The worst level among the readings in `[from, to)`.
 *
 * @param times Ascending times.
 * @param levels Levels.
 * @param from Slice start.
 * @param to Slice end.
 * @returns The worst level, or `null` when no reading falls in the slice.
 */
export function worstLevel(times: readonly number[], levels: readonly HealthLevel[], from: number, to: number): HealthLevel {
  let worst: HealthLevel = null;
  for (let i = lowerBound(times, from); i < times.length && times[i] < to; i++) {
    const level = levels[i];
    if (level === null || level === undefined) continue;
    if (worst === null || level > worst) worst = level;
  }
  return worst;
}

/**
 * How many blocks a row has: as many as fit, and no more than there are readings to fill them.
 *
 * @param times Reading times, ascending.
 * @param span The span on screen.
 * @param room The width the blocks share, in pixels.
 * @returns The number of blocks, at least one.
 */
export function blockCount(times: readonly number[], span: readonly [number, number], room: number): number {
  const fit = Math.max(8, Math.floor(room / BLOCK));
  let step = Infinity;
  for (let i = 1; i < times.length; i++) step = Math.min(step, times[i] - times[i - 1]);
  if (!Number.isFinite(step) || step <= 0) return fit;
  return Math.max(1, Math.min(fit, Math.floor((span[1] - span[0]) / step)));
}

/**
 * Render a health strip. See {@link HealthStripProps}.
 *
 * @returns The panel.
 */
export function HealthStrip({
  title,
  times,
  rows,
  words = DEFAULT_WORDS,
  calm = false,
  labelWidth = 80,
  more,
  listEvents = true,
  source,
  span: columns = 12,
  testId,
}: HealthStripProps) {
  const chartId = React.useId();
  const { span, events, timeZone } = useOpsTime();
  const [ref, width] = useMeasuredWidth<HTMLDivElement>();
  const left = Math.min(labelWidth, width * 0.5);
  const stripHeight = rows.length * ROW + 4;
  const height = stripHeight + AXIS;
  const frame = React.useMemo(() => plotFrame(span, width, height, left), [span, width, height, left]);

  const drawing = React.useMemo(() => {
    const n = blockCount(times, span, width - left - PLOT_RIGHT);
    const cw = (width - left - PLOT_RIGHT) / n;
    const [a, b] = span;
    const heights = calm ? CALM_HEIGHTS : HEIGHTS;
    // Whole milliseconds, as the readings are: a rounding error must not move one to the next block.
    const edge = (k: number) => Math.round(a + ((b - a) * k) / n);
    // A reading speaks for the step that ends at it, and the newest one ends at or after the span:
    // the last block takes it too, and none after it, which a zoom leaves outside the span.
    const newest = lowerBound(times, b);
    const end = newest < times.length ? times[newest] + 1 : b;
    return (
      <>
        {rows.map((row, r) => (
          <g key={row.name}>
            <text className="ops-strip__name" x={0} y={r * ROW + 15}>
              {row.name}
            </text>
            {Array.from({ length: n }, (_, k) => {
              const level = worstLevel(times, row.levels, edge(k), k === n - 1 ? end : edge(k + 1));
              const h = level === null ? 13 : heights[level];
              return (
                <rect
                  key={k}
                  className={cn(
                    'ops-strip__block',
                    level === null && 'ops-strip__block--gap',
                    level === 0 && (calm ? 'ops-strip__block--quiet' : 'ops-strip__block--ok'),
                    level === 1 && 'ops-strip__block--warn',
                    level === 2 && 'ops-strip__block--fail',
                  )}
                  x={(left + k * cw).toFixed(1)}
                  y={(r * ROW + 3 + (15 - h) / 2).toFixed(1)}
                  width={Math.max(0.5, cw - 1.5).toFixed(1)}
                  height={h}
                />
              );
            })}
          </g>
        ))}
        {events
          .filter((event) => event.t > a && event.t < b)
          .map((event) => (
            <path
              key={`${event.t}-${event.label}`}
              className={cn('ops-event', `ops-event--${event.kind}`)}
              d={`M${frame.x(event.t).toFixed(1)} 0V${stripHeight}`}
            >
              <title>{`${OPS_EVENT_WORDS[event.kind]}: ${event.label}`}</title>
            </path>
          ))}
        <TimeAxis frame={frame} timeZone={timeZone} />
      </>
    );
  }, [width, left, span, calm, rows, times, events, frame, timeZone, stripHeight]);

  const readout = React.useCallback(
    (t: number): ReadoutRow[] => {
      const i = nearestIndex(times, t);
      const word = (level: HealthLevel | undefined) => (level === null || level === undefined ? NO_READING : words[level]);
      let out: ReadoutRow[] = rows.map((row) => ({ name: row.name, value: word(row.levels[i]) }));
      if (calm) {
        out = out.filter((row) => row.value !== words[0]);
        if (out.length === 0) out = [{ name: 'Every rule', value: words[0] }];
      }
      return more ? [...out, ...more(i)] : out;
    },
    [times, rows, words, calm, more],
  );

  const table = React.useCallback(() => {
    const [lo, hi] = visibleRange(times, span);
    const body: string[][] = [];
    for (let i = lo; i <= hi; i++) {
      body.push([
        formatTime(times[i], span[1] - span[0], timeZone),
        ...rows.map((row) => {
          const level = row.levels[i];
          return level === null || level === undefined ? NO_READING : words[level];
        }),
      ]);
    }
    return { columns: ['Time', ...rows.map((row) => row.name)], rows: body };
  }, [times, span, rows, words, timeZone]);

  const visibleEvents = listEvents ? events.filter((event) => event.t > span[0] && event.t < span[1]) : [];

  return (
    <ChartPanel title={title} source={source} span={columns} table={table} testId={testId}>
      <div ref={ref}>
        <TimePlot
          chartId={chartId}
          label={`${title}: ${rows.length} rows of ${words.join(', ')}`}
          frame={frame}
          times={times}
          readout={readout}
          cursorExtent={[0, stripHeight]}
        >
          {drawing}
        </TimePlot>
      </div>
      <div className="ops-legend ops-legend--static">
        {calm ? (
          <>
            <span>Flat line: {words[0]}</span>
            <span>Thin block: {words[1]}</span>
            <span>Tall block: {words[2]}</span>
          </>
        ) : (
          <>
            <span>Full block: {words[0]}</span>
            <span>Thin block: {words[1]}</span>
            <span>Tall block: {words[2]}</span>
          </>
        )}
        <span>Outline: {NO_READING.toLowerCase()}</span>
      </div>
      {visibleEvents.length > 0 ? (
        <dl className="ops-events">
          {visibleEvents.map((event) => (
            <React.Fragment key={`${event.t}-${event.label}`}>
              <dt>{formatTime(event.t, span[1] - span[0], timeZone)}</dt>
              <dd>
                {OPS_EVENT_WORDS[event.kind]}: {event.label}
              </dd>
            </React.Fragment>
          ))}
        </dl>
      ) : null}
    </ChartPanel>
  );
}
