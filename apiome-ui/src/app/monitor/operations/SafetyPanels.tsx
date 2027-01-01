'use client';

/**
 * The Safety net's two panels that are not time charts (OPS-1.10, #8181), as the design draws
 * them (`docs/mockups/ops-dashboard/index.html`):
 *
 * - {@link BackupNights}: 30 nights, a bar as tall as the night's backup is large, and a cross
 *   where a night was missed, with the count of missed nights and the last practised restore in
 *   words under them;
 * - {@link CertificateDays}: each hostname's days left as a bar, the soonest to end first. Under
 *   30 days a row is marked with an icon and with words, never by its colour alone.
 *
 * Neither follows the page's range, zoom or cursor: both are about now.
 */

import * as React from 'react';
import { cn } from '@lib/utils';
import {
  ChartPanel,
  OPS_FORMAT,
  niceCeil,
  useMeasuredWidth,
  type PanelSpan,
} from '@/app/components/ui/opsCharts';
import { chartSeriesStyle } from '@/app/components/ui/mcp/charts/chartTokens';
import {
  CERTIFICATE_SOON_DAYS,
  backupNights,
  backupSummary,
  certificateRows,
  certificateSummary,
  type PanelAnswer,
} from './operationsModel';

/** The bars' colour: the first series tone, as in the design. */
const MARK_CLASS = chartSeriesStyle('blue').textClass;

/** The backups drawing, as in the design: 150 high, the bars stand on a line at 125. */
const BACKUPS = { height: 150, left: 62, right: 8, base: 125, top: 17 } as const;

/**
 * Backups, last 30 nights.
 *
 * @param props.title The panel's title.
 * @param props.answer The `backups` panel's answer.
 * @param props.now The current time, in epoch milliseconds: the restore's age is counted from it.
 * @param props.span Grid columns.
 * @param props.testId `data-testid` of the panel.
 * @returns The panel.
 */
export function BackupNights({
  title,
  answer,
  now,
  span = 6,
  testId,
}: {
  title: string;
  answer: PanelAnswer;
  now: number;
  span?: PanelSpan;
  testId?: string;
}) {
  const [ref, width] = useMeasuredWidth<HTMLDivElement>();
  const nights = React.useMemo(() => backupNights(answer), [answer]);
  const summary = backupSummary(answer, now);
  const largest = Math.max(0, ...nights.map((night) => night.megabytes ?? 0));
  // A whole number of gigabytes at every line once a backup is that large; megabytes before.
  const top = largest >= 1024 ? niceCeil(largest / 1024) * 1024 : niceCeil(largest || 1);
  const y = (megabytes: number) => BACKUPS.base - (megabytes / top) * (BACKUPS.base - BACKUPS.top);
  const slot = (width - BACKUPS.left - BACKUPS.right) / Math.max(1, nights.length);
  const lines = [0, 1, 2, 3].map((i) => (top * i) / 3);
  // The axis in one unit, without the decimals a reading has: `0 GB`, `10 GB`, `20 GB`, `30 GB`.
  const size = (megabytes: number) => (top >= 1024 ? `${+(megabytes / 1024).toFixed(1)} GB` : `${Math.round(megabytes)} MB`);

  const table = React.useCallback(
    () => ({
      columns: ['Night', 'Backup', 'Size', 'Took'],
      rows: nights.map((night) => [
        night.day,
        night.state === 'taken' ? 'Taken' : night.state === 'missed' ? 'Missed' : 'Nothing yet',
        night.megabytes === null ? '' : OPS_FORMAT.mb(night.megabytes),
        night.seconds === null ? '' : OPS_FORMAT.s(night.seconds),
      ]),
    }),
    [nights],
  );

  return (
    <ChartPanel
      title={title}
      span={span}
      table={table}
      tableNote={`Each night is a day in UTC, and counts when a full backup was taken on it. ${summary}`}
      testId={testId}
    >
      <div ref={ref}>
        <svg
          className="ops-plot__svg"
          width={width}
          height={BACKUPS.height}
          viewBox={`0 0 ${width} ${BACKUPS.height}`}
          role="img"
          aria-label={`${title}: ${summary}`}
        >
          <g className="ops-axis" aria-hidden>
            {lines.map((value, i) => (
              <React.Fragment key={i}>
                <path
                  className={i === 0 ? 'ops-axis__base' : 'ops-axis__grid'}
                  d={`M${BACKUPS.left} ${y(value).toFixed(1)}H${width - BACKUPS.right}`}
                />
                <text className="ops-axis__label" x={BACKUPS.left - 6} y={y(value) + 4} textAnchor="end">
                  {size(value)}
                </text>
              </React.Fragment>
            ))}
          </g>
          <g className={MARK_CLASS}>
            {nights.map((night, i) => {
              const x = BACKUPS.left + i * slot;
              if (night.state === 'missed') {
                return (
                  <text key={night.night} className="ops-backups__missed" x={x + slot / 2} y={BACKUPS.base - 4} textAnchor="middle">
                    ✕<title>{night.words}</title>
                  </text>
                );
              }
              if (night.state !== 'taken') return null;
              // A backup whose size was not recorded still stands: a night with a bar was backed up.
              const height = Math.max(2, BACKUPS.base - y(night.megabytes ?? 0));
              return (
                <rect
                  key={night.night}
                  className="ops-backups__bar"
                  x={x + 1}
                  y={BACKUPS.base - height}
                  width={Math.max(1, slot - 2)}
                  height={height}
                  rx={2}
                >
                  <title>{night.words}</title>
                </rect>
              );
            })}
          </g>
          <text className="ops-backups__summary" x={BACKUPS.left} y={BACKUPS.height - 5}>
            {summary}
          </text>
        </svg>
      </div>
    </ChartPanel>
  );
}

/**
 * Certificate days left.
 *
 * @param props.title The panel's title.
 * @param props.answer The `certificates` panel's answer.
 * @param props.span Grid columns.
 * @param props.testId `data-testid` of the panel.
 * @returns The panel.
 */
export function CertificateDays({
  title,
  answer,
  span = 6,
  testId,
}: {
  title: string;
  answer: PanelAnswer;
  span?: PanelSpan;
  testId?: string;
}) {
  const rows = React.useMemo(() => certificateRows(answer), [answer]);
  const soon = rows.some((row) => row.soon);
  return (
    <ChartPanel title={title} span={span} testId={testId}>
      <ul className="ops-certs" aria-label={title}>
        {rows.map((row) => (
          <li key={row.hostname} className={cn('ops-certs__row', row.soon && 'ops-certs__row--soon')}>
            <span className="ops-certs__name" title={row.hostname}>
              {row.hostname}
            </span>
            <span className="ops-certs__bar" aria-hidden>
              <i style={{ width: `${row.share}%` }} />
            </span>
            <b className="ops-certs__days">
              {row.soon ? <span aria-hidden>⚠ </span> : null}
              {row.text}
              {row.soon ? <span className="sr-only">, under {CERTIFICATE_SOON_DAYS} days left</span> : null}
            </b>
          </li>
        ))}
      </ul>
      <p className={cn('ops-certs__summary', soon && 'ops-certs__summary--soon')} role="status">
        {soon ? <span aria-hidden>⚠ </span> : null}
        {certificateSummary(rows)}
      </p>
    </ChartPanel>
  );
}
