'use client';

/**
 * Ship → Agreements — `/ade/dashboard/agreements` (CAG-1.6, #6980): the agreements dashboard.
 *
 * Every agreement of the workspace with its parties, status, dates and compliance score:
 *
 * - a **summary bar** — active agreements, agreements ending this month, agreements in violation;
 * - three **views** as tabs — **All agreements**, **Expiring soon** (in effect, ending within 90
 *   days) and **Violations** (violated, or with an open breach) — each with its count;
 * - a **table** — title (opening the agreement's **Terms**), parties, a status badge (green for an
 *   active agreement in good standing, yellow when it ends within 90 days, red when it is violated,
 *   gray for a draft or an expired one), start and end dates, the compliance score and an action.
 *
 * apiome-rest decides what is in each view and what each count is; the lifecycle engine there
 * expires agreements and flags violations every hour. A view shows the newest 200 agreements.
 * **Templates** opens the template gallery, where a draft is started; the REST API creates one
 * from scratch and reports breaches.
 */

import * as React from 'react';
import Link from 'next/link';
import { CalendarClock, CircleCheck, LayoutTemplate, RefreshCw, ShieldAlert } from 'lucide-react';
import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import {
  Badge,
  Button,
  EmptyState,
  Tabs,
  TabsContent,
  TabsCount,
  TabsList,
  TabsTrigger,
} from '@/app/components/ui';
import { Meter, Stat, StatGrid } from '@/app/components/ui/metrics';
import {
  DASHBOARD_VIEWS,
  DASHBOARD_VIEW_IDS,
  endHint,
  formatDay,
  rowAction,
  scoreText,
  scoreTone,
  statusBadge,
  viewCount,
  type DashboardSummary,
  type DashboardView,
} from '@lib/agreement-dashboard';
import { AGREEMENT_TEMPLATES_ROUTE } from '@lib/agreement-templates';
import { agreementTabHref, partiesLine, type Agreement } from '@lib/agreements';
import { fetchAgreements, fetchDashboardSummary } from './agreementsApi';

/** What one view has read: nothing yet, its agreements, or why it could not. */
type ViewState =
  | { phase: 'loading' }
  | { phase: 'ready'; agreements: Agreement[]; more: boolean }
  | { phase: 'failed'; message: string };

/**
 * The compliance cell: a thin meter with the percentage, or a dash with the reason.
 *
 * @param props.agreement - The row's agreement.
 * @returns The cell's content.
 */
function ComplianceScore({ agreement }: { agreement: Agreement }) {
  const score = agreement.compliance_score;
  if (score === null || score === undefined) {
    return (
      <span className="agd-score agd-score--none" title={scoreText(agreement)}>
        <span aria-hidden>—</span>
        <span className="sr-only">{scoreText(agreement)}</span>
      </span>
    );
  }
  return (
    <span className="agd-score" title={scoreText(agreement)}>
      <Meter
        thin
        warnAt={null}
        label={`Compliance of ${agreement.title}`}
        value={score}
        tone={scoreTone(score)}
        valueText={scoreText(agreement)}
      />
    </span>
  );
}

/**
 * One view's table.
 *
 * @param props.view - The view the rows belong to.
 * @param props.agreements - Its agreements, newest first.
 * @param props.asOf - The day the end-date hints count from.
 * @returns The table.
 */
function AgreementsTable({
  view,
  agreements,
  asOf,
}: {
  view: DashboardView;
  agreements: Agreement[];
  asOf: string | null;
}) {
  return (
    <div className="agr-table-wrap">
      <table className="agr-table" data-testid="agr-list" data-view={view}>
        <caption className="sr-only">{DASHBOARD_VIEWS[view].caption}</caption>
        <thead>
          <tr>
            <th scope="col">Agreement</th>
            <th scope="col">Parties</th>
            <th scope="col">Status</th>
            <th scope="col">Start</th>
            <th scope="col">End</th>
            <th scope="col">Compliance</th>
            <th scope="col">
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {agreements.map((agreement) => {
            const badge = statusBadge(agreement);
            const hint = endHint(agreement, asOf);
            const action = rowAction(agreement.status);
            const breaches = agreement.open_breaches ?? 0;
            return (
              <tr key={agreement.id} data-testid={`agr-row-${agreement.id}`}>
                <td>
                  <Link className="agr-name" href={agreementTabHref(agreement.id, 'terms')}>
                    {agreement.title}
                  </Link>
                </td>
                <td>{partiesLine(agreement.parties)}</td>
                <td>
                  <span className="agd-status">
                    <Badge status={badge.word} dot>
                      {badge.label}
                    </Badge>
                    {breaches > 0 ? (
                      <span className="agr-note">
                        {breaches} open {breaches === 1 ? 'breach' : 'breaches'}
                      </span>
                    ) : null}
                  </span>
                </td>
                <td className="agr-num">{formatDay(agreement.effective_start)}</td>
                <td className="agr-num">
                  <span className="agd-end">
                    {formatDay(agreement.effective_end)}
                    {hint ? <span className="agr-note">{hint}</span> : null}
                  </span>
                </td>
                <td>
                  <ComplianceScore agreement={agreement} />
                </td>
                <td className="agd-actions">
                  <Button asChild variant="ghost" size="sm">
                    <Link
                      href={agreementTabHref(agreement.id, action.tab)}
                      aria-label={`${action.label}: ${agreement.title}`}
                    >
                      {action.label}
                    </Link>
                  </Button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/**
 * The agreements dashboard.
 *
 * @returns The page.
 */
export function AgreementsDashboard() {
  const [view, setView] = React.useState<DashboardView>('all');
  const [summary, setSummary] = React.useState<DashboardSummary | null>(null);
  const [views, setViews] = React.useState<Partial<Record<DashboardView, ViewState>>>({});

  const loadView = React.useCallback(async (which: DashboardView) => {
    setViews((before) => ({ ...before, [which]: { phase: 'loading' } }));
    const answer = await fetchAgreements(which);
    setViews((before) => ({
      ...before,
      [which]: answer.ok
        ? { phase: 'ready', agreements: answer.agreements, more: answer.more }
        : { phase: 'failed', message: answer.message },
    }));
  }, []);

  const loadSummary = React.useCallback(async () => {
    const answer = await fetchDashboardSummary();
    // The counts are an aid: without them the bar shows dashes and the list still works.
    setSummary(answer.ok ? answer.summary : null);
  }, []);

  React.useEffect(() => {
    void loadSummary();
  }, [loadSummary]);

  // A view is read every time it is opened, so its rows are never older than the last visit.
  React.useEffect(() => {
    void loadView(view);
  }, [view, loadView]);

  const reload = React.useCallback(() => {
    void loadSummary();
    void loadView(view);
  }, [loadSummary, loadView, view]);

  const figure = (value: number | undefined) => (value === undefined ? '—' : value);

  return (
    <Page>
      <PageHeader
        breadcrumb={[
          { label: 'Home', href: '/ade/dashboard' },
          { label: 'Ship' },
          { label: 'Agreements' },
        ]}
        title="Agreements"
        description="Every SLA agreement with its status, dates and compliance."
        actions={
          <Button asChild variant="primary" data-testid="agr-open-templates">
            <Link href={AGREEMENT_TEMPLATES_ROUTE}>
              <LayoutTemplate aria-hidden />
              Templates
            </Link>
          </Button>
        }
      />
      <PageBody>
        <div className="agd-page">
          <StatGrid
            columns={3}
            role="group"
            data-testid="agr-summary"
            aria-label="Agreement summary"
          >
            <Stat
              data-testid="agr-stat-active"
              label="Active"
              icon={<CircleCheck aria-hidden />}
              value={figure(summary?.active)}
              footnote="Agreements in effect and in good standing"
            />
            <Stat
              data-testid="agr-stat-expiring"
              label="Expiring this month"
              icon={<CalendarClock aria-hidden />}
              value={figure(summary?.expiring_this_month)}
              footnote="End date on or before the last day of this month"
            />
            <Stat
              data-testid="agr-stat-violations"
              label="Violations"
              icon={<ShieldAlert aria-hidden />}
              value={figure(summary?.violations)}
              footnote="Agreements with an open breach"
            />
          </StatGrid>

          <Tabs value={view} onValueChange={(next) => setView(next as DashboardView)}>
            <TabsList aria-label="Agreement views">
              {DASHBOARD_VIEW_IDS.map((id) => {
                const count = viewCount(summary, id);
                return (
                  <TabsTrigger key={id} value={id} data-testid={`agr-view-${id}`}>
                    {DASHBOARD_VIEWS[id].label}
                    {count === null ? null : <TabsCount>{count}</TabsCount>}
                  </TabsTrigger>
                );
              })}
            </TabsList>
            {DASHBOARD_VIEW_IDS.map((id) => {
              const state = views[id] ?? { phase: 'loading' };
              return (
                <TabsContent key={id} value={id}>
                  {state.phase === 'failed' ? (
                    <EmptyState
                      variant="compact"
                      surface={false}
                      tone="danger"
                      title="The agreements could not be read"
                      description={state.message}
                      action={
                        <Button variant="soft" onClick={reload}>
                          <RefreshCw aria-hidden />
                          Try again
                        </Button>
                      }
                    />
                  ) : state.phase === 'loading' ? (
                    <p className="agr-note" data-testid="agr-list-loading">
                      Reading your agreements…
                    </p>
                  ) : state.agreements.length === 0 ? (
                    <EmptyState
                      variant="compact"
                      surface={false}
                      title={DASHBOARD_VIEWS[id].empty}
                      description={DASHBOARD_VIEWS[id].emptyHint}
                      action={
                        id === 'all' ? (
                          <Button asChild variant="soft">
                            <Link href={AGREEMENT_TEMPLATES_ROUTE}>
                              <LayoutTemplate aria-hidden />
                              Browse templates
                            </Link>
                          </Button>
                        ) : undefined
                      }
                      data-testid="agr-list-empty"
                    />
                  ) : (
                    <div className="agd-list">
                      <AgreementsTable
                        view={id}
                        agreements={state.agreements}
                        asOf={summary?.as_of ?? null}
                      />
                      {state.more ? (
                        <p className="agr-note" data-testid="agr-list-more">
                          Showing the newest 200 agreements of this view.
                        </p>
                      ) : null}
                    </div>
                  )}
                </TabsContent>
              );
            })}
          </Tabs>
        </div>
      </PageBody>
    </Page>
  );
}
