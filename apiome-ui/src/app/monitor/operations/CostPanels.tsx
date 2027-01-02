'use client';

/**
 * Cost of watching (OPS-1.22, #8195): the figures of the Operations page's last section, and its
 * table of sources.
 *
 * The rows and the figures are worked out in `costModel.ts`; here they are only drawn. The three
 * charts of the section are ordinary charts, with the budget as their limit line.
 */

import * as React from 'react';
import { FigureTiles } from './OperationsDashboard';
import { TablePanel } from './TablePanels';
import { costFigures, pageFigure, panelCount, sourceRows, type DrawLog } from './costModel';
import type { Dashboard, PanelAnswer } from './operationsModel';

/** What stands under the table of sources, as in the design. */
const SOURCES_NOTE =
  'A separate metrics database reads every source over the internal network and keeps the history. Nothing is added to Apiome’s own PostgreSQL, and no service waits for it. The page asks for a panel only when it scrolls into view, so opening it costs a few panels, not all of them. If PostgreSQL cannot be reached, the page keeps working from the metrics database and says so.';

/**
 * Where every number comes from: each source with the panels that draw from it, the numbers kept of
 * it, how often it is read and what reading it adds to the machine.
 *
 * @param props.title The panel's title.
 * @param props.dashboards The dashboards of the monitor site: their panels are counted.
 * @param props.answer The `number_sources` panel's answer.
 * @param props.testId `data-testid` of the panel.
 * @returns The panel.
 */
export function NumberSources({
  title,
  dashboards,
  answer,
  testId,
}: {
  title: string;
  dashboards: readonly Dashboard[];
  answer: PanelAnswer;
  testId: string;
}) {
  return (
    <TablePanel title={title} testId={testId} note={SOURCES_NOTE}>
      <thead>
        <tr>
          <th scope="col">Source</th>
          <th scope="col" className="ops-table__line">
            What it is
          </th>
          <th scope="col">Panels</th>
          <th scope="col">Numbers kept</th>
          <th scope="col">Read every</th>
          <th scope="col" className="ops-table__line">
            What it adds to the machine
          </th>
        </tr>
      </thead>
      <tbody>
        {sourceRows(dashboards, answer).map((row) => (
          <tr key={row.id} data-source={row.id}>
            <th scope="row">{row.name}</th>
            <td className="ops-table__line">{row.what}</td>
            <td>{row.panels}</td>
            <td>{row.numbers}</td>
            <td>{row.every}</td>
            <td className="ops-table__line">{row.adds}</td>
          </tr>
        ))}
      </tbody>
    </TablePanel>
  );
}

/**
 * The section's seven figures: six that the monitor API answers, and the page timing itself.
 *
 * Only this component draws again when a panel is timed: the charts do not.
 *
 * @param props.answer The `watching_cost` panel's answer, or `undefined` before it arrives.
 * @param props.dashboards The dashboards of the monitor site: their panels are counted.
 * @param props.onPage How many panels this page has.
 * @param props.log The page's record of its own drawing.
 * @returns The tiles.
 */
export function CostFigures({
  answer,
  dashboards,
  onPage,
  log,
}: {
  answer: PanelAnswer | undefined;
  dashboards: readonly Dashboard[];
  onPage: number;
  log: DrawLog;
}) {
  const drawn = React.useSyncExternalStore(log.subscribe, log.totals, log.totals);
  return (
    <FigureTiles
      label="Cost of watching figures"
      figures={[...costFigures(answer, panelCount(dashboards)), pageFigure(drawn, onPage)]}
      testId="monitor-cost-figures"
    />
  );
}
