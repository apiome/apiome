'use client';

/**
 * Product use's two panels that are not time charts (OPS-1.19, #8192), as the design draws them
 * (`docs/mockups/ops-dashboard/index.html`):
 *
 * - {@link SignUpSteps}: the accounts of the last 30 days by how far each came, a bar a step, with
 *   the step most people stop at named under them;
 * - {@link FreeWorkspaces}: free workspaces by projects used, the limit's row marked by its name
 *   and its colour, with how many have used every project the plan allows under them.
 *
 * Both are of the last good count, whatever range is on screen, and say beside their title how old
 * it is. **They hold counts only**: no workspace, project or person is named. A number that covers
 * too few to be shown says so in words and has no bar; it is never drawn as zero.
 */

import * as React from 'react';
import { cn } from '@lib/utils';
import { ChartPanel, type PanelSpan } from '@/app/components/ui/opsCharts';
import { countedWords, signUpLoss, signUpSteps, type CountBar, type FreePlanUse, type PanelAnswer } from './operationsModel';

/**
 * Rows of a name, a bar and a count.
 *
 * @param props.label What the rows are, for a reader who cannot see where they stand.
 * @param props.rows The rows.
 * @param props.wide Names of more than a few words: they wrap rather than end in dots.
 * @returns The list.
 */
export function CountBars({
  label,
  rows,
  wide = false,
}: {
  label: string;
  rows: readonly (CountBar & { atLimit?: boolean })[];
  wide?: boolean;
}) {
  return (
    <ul className={cn('ops-certs ops-certs--counts', !wide && 'ops-certs--short-names')} aria-label={label}>
      {rows.map((row) => (
        <li
          key={row.id}
          className={cn('ops-certs__row', row.atLimit && 'ops-certs__row--limit')}
          data-row={row.id}
          data-held={row.count === null || undefined}
        >
          <span className={cn('ops-certs__name', wide && 'ops-certs__name--wrap')}>{row.name}</span>
          <span className="ops-certs__bar" aria-hidden>
            {row.count === null ? null : <i style={{ width: `${row.share}%` }} />}
          </span>
          <b className={cn('ops-certs__days', row.count === null && 'ops-certs__days--none')}>{row.text}</b>
        </li>
      ))}
    </ul>
  );
}

/**
 * From sign-up to first value, last 30 days.
 *
 * @param props.title The panel's title.
 * @param props.answer The `sign_up_steps` panel's answer.
 * @param props.now The current time, in epoch milliseconds: the count's age is told from it.
 * @param props.span Grid columns.
 * @param props.testId `data-testid` of the panel.
 * @returns The panel.
 */
export function SignUpSteps({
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
  const steps = React.useMemo(() => signUpSteps(answer), [answer]);
  const loss = signUpLoss(steps);
  return (
    <ChartPanel title={title} source={countedWords(answer, now)} span={span} testId={testId}>
      <CountBars label={`${title}: people, and their share of those who signed up`} rows={steps} wide />
      {loss ? (
        <p className="ops-certs__summary ops-certs__summary--soon" role="status">
          {loss}
        </p>
      ) : null}
    </ChartPanel>
  );
}

/**
 * Free workspaces, by projects used of the plan's limit.
 *
 * @param props.title The panel's title, without the limit.
 * @param props.use The rows, as `freePlanUse` made them: the page draws this panel only with them.
 * @param props.answer The `free_plan_use` panel's answer, for the count's age.
 * @param props.now The current time, in epoch milliseconds.
 * @param props.span Grid columns.
 * @param props.testId `data-testid` of the panel.
 * @returns The panel.
 */
export function FreeWorkspaces({
  title,
  use,
  answer,
  now,
  span = 6,
  testId,
}: {
  title: string;
  use: FreePlanUse;
  answer: PanelAnswer;
  now: number;
  span?: PanelSpan;
  testId?: string;
}) {
  const heading = `${title} of ${use.limit}`;
  return (
    <ChartPanel title={heading} source={countedWords(answer, now)} span={span} testId={testId}>
      <CountBars label={`${heading}: workspaces`} rows={use.rows} />
      {use.note ? (
        <p className="ops-certs__summary ops-certs__summary--soon" role="status">
          {use.note}
        </p>
      ) : null}
    </ChartPanel>
  );
}
