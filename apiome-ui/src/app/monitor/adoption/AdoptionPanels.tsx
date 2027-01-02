'use client';

/**
 * The Adoption dashboard's two panels that are not time charts (OPS-1.25, #8200), as the design
 * draws them (`docs/mockups/ops-dashboard/index.html`):
 *
 * - {@link RetentionCohorts}: a row for each week's workspaces that first imported, and in it the
 *   share still active in each week after, tinted by how many stayed;
 * - {@link ActiveDid}: what the workspaces active this week did in it, a bar for each thing.
 *
 * Both are of the last good count, whatever range is on screen, and say beside their title how old
 * it is. **Every percentage has its count beside it**, and a group too small to be shown says so in
 * words: it has no number and no tint. **They hold counts only**: no workspace, project or person
 * is named.
 */

import * as React from 'react';
import { ChartPanel, type PanelSpan } from '@/app/components/ui/opsCharts';
import { TOO_FEW, countedWords, wholeNumber, type PanelAnswer } from '../operations/operationsModel';
import { CountBars } from '../operations/ProductPanels';
import { COHORT_WEEKS, activeDid, cohortRows } from './adoptionModel';

/** What both panels take. */
interface AdoptionPanelProps {
  /** The panel's title. */
  title: string;
  /** Its answer. */
  answer: PanelAnswer;
  /** The current time, in epoch milliseconds: the count's age is told from it. */
  now: number;
  /** Grid columns. */
  span?: PanelSpan;
  /** `data-testid` of the panel. */
  testId?: string;
}

/** The weeks after a first import, as the table's columns. */
const WEEKS = Array.from({ length: COHORT_WEEKS }, (_, week) => week);

/**
 * Still active, by weeks since a first import.
 *
 * @param props See {@link AdoptionPanelProps}.
 * @returns The panel: a table that scrolls sideways in itself where it does not fit.
 */
export function RetentionCohorts({ title, answer, now, span = 8, testId }: AdoptionPanelProps) {
  const rows = React.useMemo(() => cohortRows(answer), [answer]);
  const headingId = React.useId();
  return (
    <ChartPanel title={title} source={countedWords(answer, now)} span={span} testId={testId}>
      <div className="ops-table-scroll" tabIndex={0} role="region" aria-labelledby={headingId}>
        <table className="ops-table ops-cohorts">
          <caption id={headingId} className="sr-only">
            {title}: the share of each week’s workspaces still active in each week after, with the number of workspaces
          </caption>
          <thead>
            <tr>
              <th scope="col">First import in the week of</th>
              <th scope="col">Workspaces</th>
              {WEEKS.map((week) => (
                <th key={week} scope="col">
                  Week {week}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id} data-row={row.id} data-held={row.tooFew || undefined}>
                <th scope="row">{row.weekOf}</th>
                {row.tooFew ? (
                  <td className="ops-cohorts__held" colSpan={COHORT_WEEKS + 1}>
                    {TOO_FEW}
                  </td>
                ) : (
                  <>
                    <td>{row.workspaces === null ? '' : wholeNumber(row.workspaces)}</td>
                    {row.cells.map((cell, week) =>
                      cell ? (
                        <td key={week} className="ops-matrix__cell ops-cohorts__cell" data-level={cell.level}>
                          <span className="ops-cohorts__share">{cell.text}</span>
                          {cell.count === null ? null : (
                            <span className="ops-cohorts__count">
                              <span className="sr-only">, </span>
                              {wholeNumber(cell.count)}
                              <span className="sr-only"> of {wholeNumber(row.workspaces ?? 0)} workspaces</span>
                            </span>
                          )}
                        </td>
                      ) : (
                        <td key={week} />
                      ),
                    )}
                  </>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="ops-table__note">
        Read across: of the workspaces that first imported in that week, the share still active in each week after, and
        under it how many workspaces that is. Read down a column to see whether newer workspaces stay better than older
        ones.
      </p>
    </ChartPanel>
  );
}

/**
 * What active workspaces did in a week.
 *
 * @param props See {@link AdoptionPanelProps}.
 * @returns The panel.
 */
export function ActiveDid({ title, answer, now, span = 6, testId }: AdoptionPanelProps) {
  const did = React.useMemo(() => activeDid(answer), [answer]);
  return (
    <ChartPanel title={title} source={countedWords(answer, now)} span={span} testId={testId}>
      <CountBars label={`${title}: the share of the active workspaces, and how many`} rows={did.rows} wide />
      <p className="ops-certs__summary" role="status">
        {did.note}
      </p>
    </ChartPanel>
  );
}
