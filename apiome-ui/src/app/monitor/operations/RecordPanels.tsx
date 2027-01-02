'use client';

/**
 * The Track record's panels (OPS-1.18, #8191), as the design draws them
 * (`docs/mockups/ops-dashboard/index.html`):
 *
 * - {@link DaysOnTarget}: 90 days, one bar a day. A day with an incident is a tall bar, a day
 *   without one a short one, and a day nothing was read an outline;
 * - {@link DeploysPerWeek}: 13 weeks, the deploys that needed a fix on top of the others, with an
 *   icon over them;
 * - {@link Incidents}: the table of incidents with the three lines written in the admin console.
 *   **They are only shown**: the monitor site has no control that changes them.
 *
 * None follows the page's range, zoom or cursor: they are of the last 90 days in every view. Days
 * and weeks are UTC's, as the monitor API counts them.
 */

import * as React from 'react';
import { cn } from '@lib/utils';
import { ChartPanel, niceCeil, useMeasuredWidth, type PanelSpan } from '@/app/components/ui/opsCharts';
import { chartSeriesStyle } from '@/app/components/ui/mcp/charts/chartTokens';
import {
  LONG_INCIDENT_MINUTES,
  deployWeeks,
  incidentRows,
  recordDays,
  type IncidentLine,
  type PanelAnswer,
  type RecordDay,
} from './operationsModel';
import { TablePanel } from './TablePanels';

/** What every panel of the track record takes. */
interface RecordPanelProps {
  /** The panel's title. */
  title: string;
  /** Its answer. */
  answer: PanelAnswer;
  /** Grid columns. */
  span?: PanelSpan;
  /** `data-testid` of the panel. */
  testId?: string;
}

/** The days drawing, as in the design: a tall bar is a day with an incident. */
const DAYS = { height: 90, labels: 86, tall: { y: 2, height: 68 }, usual: { y: 14, height: 44 } } as const;

/** Each state's block, in the colours of the health strip. */
const DAY_CLASS: Readonly<Record<RecordDay['state'], string>> = {
  on_target: 'ops-strip__block--ok',
  short: 'ops-strip__block--warn',
  long: 'ops-strip__block--fail',
  none: 'ops-strip__block--gap',
};

/** Each state in words, for the Data table. */
const DAY_WORDS: Readonly<Record<RecordDay['state'], string>> = {
  on_target: 'On target',
  short: `Incident, ${LONG_INCIDENT_MINUTES} minutes or less`,
  long: `Incident, over ${LONG_INCIDENT_MINUTES} minutes`,
  none: 'Nothing read',
};

/**
 * On target, day by day.
 *
 * @param props See {@link RecordPanelProps}.
 * @returns The panel.
 */
export function DaysOnTarget({ title, answer, span = 8, testId }: RecordPanelProps) {
  const [ref, width] = useMeasuredWidth<HTMLDivElement>();
  const days = React.useMemo(() => recordDays(answer), [answer]);
  const off = days.filter((day) => day.state === 'short' || day.state === 'long').length;
  const unread = days.some((day) => day.state === 'none');
  const slot = (width - 2) / Math.max(1, days.length);

  const table = React.useCallback(
    () => ({
      columns: ['Day', 'State', 'Minutes off target'],
      rows: days.map((day) => [day.day, DAY_WORDS[day.state], day.minutesOff === null ? '' : String(day.minutesOff)]),
    }),
    [days],
  );

  return (
    <ChartPanel title={title} span={span} table={table} tableNote="Each day is a day in UTC." testId={testId}>
      <div ref={ref}>
        <svg
          className="ops-plot__svg"
          width={width}
          height={DAYS.height}
          viewBox={`0 0 ${width} ${DAYS.height}`}
          role="img"
          aria-label={`${title}: ${off} of ${days.length} days with an incident`}
        >
          {days.map((day, i) => {
            const { y, height } = day.state === 'short' || day.state === 'long' ? DAYS.tall : DAYS.usual;
            return (
              <rect
                key={day.id}
                className={DAY_CLASS[day.state]}
                x={(1 + i * slot).toFixed(1)}
                y={y}
                width={Math.max(1, slot - 1.5).toFixed(1)}
                height={height}
              >
                <title>{day.words}</title>
              </rect>
            );
          })}
          <text className="ops-axis__label" x={1} y={DAYS.labels}>
            {days.length} days ago
          </text>
          <text className="ops-axis__label" x={width - 1} y={DAYS.labels} textAnchor="end">
            Today
          </text>
        </svg>
        <p className="ops-table__note">
          One bar a day. A tall bar is a day with an incident: red when it ran over {LONG_INCIDENT_MINUTES} minutes,
          yellow when under.{unread ? ' An outline is a day nothing was read.' : ''}
        </p>
      </div>
    </ChartPanel>
  );
}

/** The deploys drawing, as in the design, with room over the highest bar for the icon. */
const DEPLOYS = { height: 132, left: 62, right: 8, base: 112, top: 18 } as const;

/** Lines over the axis: a whole number of deploys at each. */
const DEPLOY_LINES = 3;

/** Every fourth week has its date under it. */
const WEEK_LABEL_EVERY = 4;

/** Half the width of a week's date, so that the last one stays inside. */
const WEEK_LABEL_HALF = 20;

/** The two parts of a bar, in the design's colours. */
const DEPLOY_PARTS = [
  { name: 'Went out clean', className: chartSeriesStyle('blue').textClass },
  { name: 'Needed a fix', className: chartSeriesStyle('red').textClass },
] as const;

/**
 * Deploys per week.
 *
 * @param props See {@link RecordPanelProps}.
 * @returns The panel.
 */
export function DeploysPerWeek({ title, answer, span = 4, testId }: RecordPanelProps) {
  const [ref, width] = useMeasuredWidth<HTMLDivElement>();
  const weeks = React.useMemo(() => deployWeeks(answer), [answer]);
  const most = Math.max(0, ...weeks.map((week) => week.deploys));
  const step = Math.ceil(niceCeil(most / DEPLOY_LINES));
  const y = (count: number) =>
    DEPLOYS.base - (count / (step * DEPLOY_LINES)) * (DEPLOYS.base - DEPLOYS.top);
  const slot = (width - DEPLOYS.left - DEPLOYS.right) / Math.max(1, weeks.length);
  const total = weeks.reduce((sum, week) => sum + week.deploys, 0);
  const fixed = weeks.reduce((sum, week) => sum + week.fixed, 0);

  const table = React.useCallback(
    () => ({
      columns: ['Week of', 'Deploys', 'Needed a fix'],
      rows: weeks.map((week) => [week.day, String(week.deploys), String(week.fixed)]),
    }),
    [weeks],
  );

  return (
    <ChartPanel
      title={title}
      span={span}
      table={table}
      tableNote="A week starts on Monday, in UTC."
      testId={testId}
    >
      <div className="ops-legend ops-legend--static">
        {DEPLOY_PARTS.map((part) => (
          <span key={part.name} className={cn('ops-legend__key', part.className)}>
            <i className="ops-legend__swatch ops-legend__swatch--box" aria-hidden />
            <span className="ops-legend__name">{part.name}</span>
          </span>
        ))}
      </div>
      <div ref={ref}>
        <svg
          className="ops-plot__svg"
          width={width}
          height={DEPLOYS.height}
          viewBox={`0 0 ${width} ${DEPLOYS.height}`}
          role="img"
          aria-label={`${title}: ${total} in ${weeks.length} weeks, ${fixed} needed a fix`}
        >
          <g className="ops-axis" aria-hidden>
            {Array.from({ length: DEPLOY_LINES + 1 }, (_, i) => (
              <React.Fragment key={i}>
                <path
                  className={i === 0 ? 'ops-axis__base' : 'ops-axis__grid'}
                  d={`M${DEPLOYS.left} ${y(i * step).toFixed(1)}H${width - DEPLOYS.right}`}
                />
                <text className="ops-axis__label" x={DEPLOYS.left - 6} y={y(i * step) + 4} textAnchor="end">
                  {i * step}
                </text>
              </React.Fragment>
            ))}
          </g>
          {weeks.map((week, i) => {
            const x = DEPLOYS.left + i * slot + 2;
            const wide = Math.max(1, slot - 4);
            const clean = y(week.deploys - week.fixed);
            const top = y(week.deploys);
            return (
              <g key={week.id} data-week={week.id}>
                <title>{week.words}</title>
                {week.deploys > week.fixed ? (
                  <rect
                    className={cn('ops-deploys__bar', DEPLOY_PARTS[0].className)}
                    x={x}
                    y={clean}
                    width={wide}
                    height={DEPLOYS.base - clean}
                    rx={2}
                  />
                ) : null}
                {week.fixed > 0 ? (
                  <>
                    <rect
                      className={cn('ops-deploys__bar', DEPLOY_PARTS[1].className)}
                      x={x}
                      y={top}
                      width={wide}
                      height={Math.max(1, clean - top - 1.5)}
                      rx={2}
                    />
                    <text className="ops-deploys__mark" x={x + wide / 2} y={top - 4} textAnchor="middle" aria-hidden>
                      ⚠
                    </text>
                  </>
                ) : null}
                {i % WEEK_LABEL_EVERY === 0 ? (
                  <text
                    className="ops-axis__label"
                    x={Math.min(x + wide / 2, width - WEEK_LABEL_HALF)}
                    y={DEPLOYS.height - 4}
                    textAnchor="middle"
                  >
                    {week.day}
                  </text>
                ) : null}
              </g>
            );
          })}
        </svg>
      </div>
    </ChartPanel>
  );
}

/** A cell with a line somebody writes, or the words for none. */
function LineCell({ line }: { line: IncidentLine }) {
  return <td className={cn('ops-table__line', !line.written && 'ops-table__line--empty')}>{line.text}</td>;
}

/**
 * The incidents of the last 90 days, newest first.
 *
 * @param props See {@link RecordPanelProps}.
 * @param props.now The current time, in epoch milliseconds: today's incident says so.
 * @returns The panel.
 */
export function Incidents({ title, answer, now, testId }: RecordPanelProps & { now: number }) {
  return (
    <TablePanel title={title} testId={testId}>
      <thead>
        <tr>
          <th scope="col">Day</th>
          <th scope="col" className="ops-table__line">
            What people saw
          </th>
          <th scope="col">Noticed after</th>
          <th scope="col">Back to normal after</th>
          <th scope="col" className="ops-table__line">
            Cause
          </th>
          <th scope="col" className="ops-table__line">
            What changed
          </th>
        </tr>
      </thead>
      <tbody>
        {incidentRows(answer, now).map((row) => (
          <tr key={row.id}>
            <th scope="row">{row.day}</th>
            <LineCell line={row.saw} />
            <td>{row.noticed}</td>
            <td>{row.back}</td>
            <LineCell line={row.cause} />
            <LineCell line={row.changed} />
          </tr>
        ))}
      </tbody>
    </TablePanel>
  );
}
