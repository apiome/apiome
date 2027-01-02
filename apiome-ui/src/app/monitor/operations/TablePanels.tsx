'use client';

/**
 * The Operations page's panels that are a table: the slowest routes (OPS-1.8, #8179), the statements
 * that take the most database time and the containers (OPS-1.21, #8194).
 *
 * The rows are worked out in `operationsModel.ts`; here they are only drawn, in one frame.
 */

import * as React from 'react';
import { cn } from '@lib/utils';
import { PanelSource, type Reading } from '@/app/components/ui/opsCharts';
import { chartSeriesStyle } from '@/app/components/ui/mcp/charts/chartTokens';
import {
  containerRows,
  routeRows,
  sparkPath,
  statementRows,
  type FlaggedCount,
  type PanelAnswer,
} from './operationsModel';

/** What every table panel takes. */
interface TableProps {
  /** The panel's title. */
  title: string;
  /** Its answer. */
  answer: PanelAnswer;
  /** `data-testid` of the panel. */
  testId: string;
}

/**
 * The frame of a table panel: its title, and the table in a box that scrolls sideways by itself.
 *
 * @param props.title The panel's title.
 * @param props.testId `data-testid` of the panel.
 * @param props.note A line under the table.
 * @param props.children The table's head and body.
 * @returns The panel.
 */
export function TablePanel({
  title,
  testId,
  note,
  children,
}: {
  title: string;
  testId?: string;
  note?: string;
  children: React.ReactNode;
}) {
  const headingId = React.useId();
  return (
    <section className="ops-panel" aria-labelledby={headingId} data-testid={testId}>
      <header className="ops-panel__header">
        <h3 id={headingId} className="ops-panel__title">
          {title}
        </h3>
        <PanelSource />
      </header>
      <div className="ops-table-scroll ops-table-panel" tabIndex={0} role="region" aria-labelledby={headingId}>
        <table className="ops-table">{children}</table>
      </div>
      {note ? <p className="ops-table__note">{note}</p> : null}
    </section>
  );
}

/** A sparkline's box, as in the design. */
const SPARK = { width: 110, height: 22 } as const;

/** The sparkline's colour: the first series tone. */
const SPARK_CLASS = chartSeriesStyle('blue').textClass;

/**
 * A small line of a row's figure over the range.
 *
 * @param props.trend The values; `null` is a gap.
 * @param props.words The same in words, for a reader who cannot see the line.
 * @returns The line and its words.
 */
function Sparkline({ trend, words }: { trend: readonly Reading[]; words: string }) {
  return (
    <>
      <svg
        className={cn('ops-spark', SPARK_CLASS)}
        viewBox={`0 0 ${SPARK.width} ${SPARK.height}`}
        width={SPARK.width}
        height={SPARK.height}
        aria-hidden
      >
        <path d={sparkPath(trend, SPARK.width, SPARK.height)} />
      </svg>
      <span className="sr-only">{words}</span>
    </>
  );
}

/**
 * The slowest routes of the range, slowest first.
 *
 * @param props See {@link TableProps}.
 * @returns The panel.
 */
export function SlowestRoutes({ title, answer, testId }: TableProps) {
  return (
    <TablePanel title={title} testId={testId}>
      <thead>
        <tr>
          <th scope="col">Route</th>
          <th scope="col">Per second</th>
          <th scope="col">p50</th>
          <th scope="col">p99</th>
          <th scope="col">p99 trend</th>
          <th scope="col">Against previous</th>
          <th scope="col">5xx</th>
          <th scope="col">Statements</th>
        </tr>
      </thead>
      <tbody>
        {routeRows(answer).map((row) => (
          <tr key={row.route}>
            <th scope="row">{row.route}</th>
            <td>{row.perSecond}</td>
            <td>{row.p50}</td>
            <td>{row.p99}</td>
            <td>
              <Sparkline trend={row.trend} words={row.trendWords} />
            </td>
            <td>{row.against}</td>
            <td>{row.errors}</td>
            <td>{row.statements}</td>
          </tr>
        ))}
      </tbody>
    </TablePanel>
  );
}

/**
 * The statements that take the most database time, the costliest first. A statement is its verb and
 * first table, never its text.
 *
 * @param props See {@link TableProps}.
 * @returns The panel.
 */
export function CostliestStatements({ title, answer, testId }: TableProps) {
  return (
    <TablePanel title={title} testId={testId}>
      <thead>
        <tr>
          <th scope="col">Statement</th>
          <th scope="col">Calls per second</th>
          <th scope="col">Mean time</th>
          <th scope="col" className="ops-table__share">
            Share of database time
          </th>
          <th scope="col">Against previous</th>
          <th scope="col">Trend</th>
        </tr>
      </thead>
      <tbody>
        {statementRows(answer).map((row) => (
          <tr key={row.id}>
            <th scope="row">{row.statement}</th>
            <td>{row.callsPerSecond}</td>
            <td>{row.mean}</td>
            <td className="ops-table__share">
              <span className="ops-share" aria-hidden>
                <i style={{ width: `${row.bar}%` }} />
              </span>
              {row.share}
            </td>
            <td>{row.against}</td>
            <td>
              <Sparkline trend={row.trend} words={row.trendWords} />
            </td>
          </tr>
        ))}
      </tbody>
    </TablePanel>
  );
}

/** What the containers' percentages are of. */
const CONTAINERS_NOTE =
  "Processor, memory and held back are each a share of the container's own limit, read at the end of the range shown. " +
  'Without a limit, processor and memory are a share of the whole machine.';

/** A count, with an icon before it when something happened. */
function Flagged({ count }: { count: FlaggedCount }) {
  return (
    <>
      {count.flagged ? <span aria-hidden>⚠ </span> : null}
      {count.text}
    </>
  );
}

/**
 * The containers that run at the end of the range. A restart and an out-of-memory kill are marked
 * with an icon and their number.
 *
 * @param props See {@link TableProps}.
 * @returns The panel.
 */
export function Containers({ title, answer, testId }: TableProps) {
  return (
    <TablePanel title={title} testId={testId} note={CONTAINERS_NOTE}>
      <thead>
        <tr>
          <th scope="col">Container</th>
          <th scope="col">Version</th>
          <th scope="col">Up for</th>
          <th scope="col">Restarts, 7 days</th>
          <th scope="col">Out-of-memory kills, 7 days</th>
          <th scope="col">Processor</th>
          <th scope="col">Memory</th>
          <th scope="col">Held back</th>
        </tr>
      </thead>
      <tbody>
        {containerRows(answer).map((row) => (
          <tr key={row.container}>
            <th scope="row">{row.container}</th>
            <td>{row.version}</td>
            <td>{row.up}</td>
            <td>
              <Flagged count={row.restarts} />
            </td>
            <td>
              <Flagged count={row.oomKills} />
            </td>
            <td>{row.processor}</td>
            <td>{row.memory}</td>
            <td>{row.heldBack}</td>
          </tr>
        ))}
      </tbody>
    </TablePanel>
  );
}
