'use client';

/**
 * The Adoption dashboard (OPS-1.25, #8200): who uses Apiome, whether they come back, how deeply
 * they use it, and whether the system behind them is holding up.
 *
 * The monitor site's second page, at `/monitor/adoption`, switched to from Operations. Built like
 * the Adoption dashboard of `docs/mockups/ops-dashboard/index.html`, the design the owner approved
 * on 2026-12-24: seven key figures, then **Retention** (still active by weeks since a first import,
 * and 1, 4 and 8 weeks later; workspaces by when they were last active; gained, back and gone
 * quiet), **Depth of use** (versions imported, versions per project, what active workspaces did,
 * questions over MCP), **Growth** (projects by format, sign-ups, quality scores, the time to first
 * value, the sign-up steps and free workspaces by projects used) and **The system behind it** (the
 * 90-day track record, deploys per week, response time, and the cost to run for each active
 * workspace, where a hosting bill is set).
 *
 * It is the Operations page's own machinery (`../operations/OperationsDashboard.tsx`): the same
 * bar, charts, cursor, zoom and states. What is its own:
 *
 * - **It opens on 30 days**, and keeps its range apart from Operations'.
 * - **Its numbers are counts** the worker makes once an hour (OPS-1.24, #8199): the line under the
 *   key figures says how old the count is and how many workspaces are left out of it.
 * - **No workspace, project or person is named.** Every percentage has its count beside it, and a
 *   group that is too small says "Too few to say".
 * - **With under four weeks of counts** the share still active after four weeks has no number, and
 *   says so.
 * - While PostgreSQL does not answer, the counts wait for it; the range stays as it is.
 */

import * as React from 'react';
import { formatTime } from '@/app/components/ui/opsCharts';
import { buildDocsHref } from '@/app/utils/docsLinks';
import { FigureTiles, MonitorDashboard, type DashboardPage, type FiguresProps } from '../operations/OperationsDashboard';
import { TRACK_RECORD_PANEL, productCountLine, productWaitingLine } from '../operations/operationsModel';
import { ADOPTION, ADOPTION_FIGURES_PANEL, adoptionFigures } from './adoptionModel';

/**
 * The seven key figures, and under them how old the count is and how many workspaces it leaves out.
 *
 * While PostgreSQL does not answer there are no figures: the counts wait for it, and the line says
 * so. A figure is never shown as zero for want of a count.
 *
 * @param props See {@link FiguresProps}.
 * @returns The tiles and the line under them, or the line alone.
 */
function AdoptionFigures({ answers, now, waiting, timeZone }: FiguresProps) {
  const answer = answers[ADOPTION_FIGURES_PANEL];
  // A count older than a day has its date beside its time.
  const clock = (t: number) => formatTime(t, now - t, timeZone);
  if (waiting) {
    return (
      <p className="ops-kpi__coverage" role="status" data-testid="monitor-adoption-waiting">
        {productWaitingLine(answer, clock)}
      </p>
    );
  }
  const line = productCountLine(answer, now, clock);
  return (
    <>
      <FigureTiles
        label="Key figures"
        figures={adoptionFigures(answer, answers[TRACK_RECORD_PANEL])}
        testId="monitor-key-figures"
      />
      {line ? (
        <p className="ops-kpi__coverage" data-testid="monitor-adoption-counted" data-old={answer?.old || undefined}>
          {line}
        </p>
      ) : null}
    </>
  );
}

/** The Adoption dashboard as a page. */
const ADOPTION_PAGE: DashboardPage = {
  dashboard: ADOPTION,
  title: 'Apiome adoption',
  lede: 'Who uses Apiome, whether they come back, how deeply they use it, and whether the system behind them is holding up. Counts only: no workspace, project or person is ever named, and a number that covers too few says so. Point at any chart to read every chart at that moment. Read-only.',
  guideHref: buildDocsHref('apiome-docs/docs/admin/adoption-dashboard.mdx'),
  figures: (props) => <AdoptionFigures {...props} />,
  lastHourOnOutage: false,
  outageWords:
    'The response time comes from the separate metrics database, so it keeps working. Everything else here is counted from Apiome’s own tables: the counts and the track record wait for it, and show what was last counted.',
};

/**
 * The Adoption page.
 *
 * @param props.timeZone IANA zone the times are written in (default the reader's own). The page
 *   never sets it: it is for a drawing that must be the same on every machine, such as the docs
 *   fixture.
 * @returns The page.
 */
export default function AdoptionDashboard({ timeZone }: { timeZone?: string } = {}) {
  return <MonitorDashboard page={ADOPTION_PAGE} timeZone={timeZone} />;
}
