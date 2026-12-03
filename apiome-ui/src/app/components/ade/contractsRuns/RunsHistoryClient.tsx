'use client';

/**
 * Every contract run of the workspace — `/ade/dashboard/contracts/runs` (SCT-6.5, #7407).
 *
 * Built to `docs/mockups/contract-testing/runs.html`: runs from the page, the CLI and CI, newest
 * first, filtered by contract, project, version, trigger, date and verdict — every filter and the page
 * kept in the address. A row opens the run's page. A row still running is read again every few seconds
 * until it ends.
 *
 * States: loading draws skeleton rows; a failed read is one banner with **Try again**; no runs at all
 * offers **Run a contract**; no run matching the filters offers **Clear filters**. A role without
 * `contracts:create` does not see **Run a contract**.
 */

import * as React from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { History, Play } from 'lucide-react';
import { Badge, Button, CommandBlock, EmptyState, ErrorBanner, SkeletonTableRows } from '@/app/components/ui';
import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { useMyPermissions } from '@/app/components/ade/access/useMyPermissions';
import { ContractTestingTabs } from '@/app/components/ade/contractsOverview/ContractTestingTabs';
import { runTrigger } from '@lib/contracts-detail';
import { CONTRACTS_LIST_ROUTE } from '@lib/contracts-list';
import { CONTRACTS_CRUMBS, formatRunWhen } from '@lib/contracts-overview';
import {
  DATE_FILTER_LABEL,
  RUN_DATE_FILTERS,
  RUN_TRIGGERS,
  RUN_VERDICT_FILTERS,
  RUN_VERDICT_LABEL,
  TRIGGER_FILTER_LABEL,
  durationText,
  hasFilters,
  historyVerdict,
  runCasesCell,
  runRoute,
  runsCommandSurfaces,
  runsRoute,
  workspaceRunsQuery,
  type RunDateFilter,
  type RunTriggerFilter,
  type RunsQuery,
  type WorkspaceRun,
} from '@lib/contracts-runs';
import { retentionText, type ContractsSettings } from '@lib/contracts-settings';
import { fetchSettings } from '../contractsSettings/settingsApi';
import { failed, fetchContractChoices, fetchProjects, fetchRunDetail, fetchWorkspaceRuns, type ContractChoice, type ProjectChoice } from './runsApi';
import { runLiveMark } from '@lib/contracts-live';

/** How often a running row is read again. */
export const ROW_POLL_MS = 2500;

/** Props for {@link RunsHistoryClient}. */
export interface RunsHistoryClientProps {
  query: RunsQuery;
  /** The current time, for the date filter (tests pass a fixed one). */
  now?: () => Date;
}

/**
 * The Runs page.
 *
 * @param props - The address, read.
 * @returns The page.
 */
export function RunsHistoryClient({ query, now = () => new Date() }: RunsHistoryClientProps) {
  const router = useRouter();
  const permissions = useMyPermissions();
  const canRun = permissions.status === 'ready' && permissions.can('contracts:create');
  const [runs, setRuns] = React.useState<WorkspaceRun[] | null>(null);
  const [next, setNext] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [contracts, setContracts] = React.useState<ContractChoice[]>([]);
  const [projects, setProjects] = React.useState<ProjectChoice[]>([]);
  const [version, setVersion] = React.useState(query.version);
  const [retention, setRetention] = React.useState<ContractsSettings | null>(null);
  const alive = React.useRef(true);
  React.useEffect(() => {
    // Set on every mount: Strict Mode runs the cleanup once and mounts again.
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const state = React.useMemo(
    () => ({
      contract: query.contract,
      project: query.project,
      version: query.version,
      verdict: query.verdict,
      trigger: query.trigger,
      date: query.date,
      cursor: query.cursor,
    }),
    [query.contract, query.project, query.version, query.verdict, query.trigger, query.date, query.cursor],
  );
  const go = (change: Partial<typeof state>) => router.push(runsRoute({ ...state, cursor: '', ...change }));
  // `now` is read once per load, so a re-render never refetches.
  const nowRef = React.useRef(now);

  const load = React.useCallback(async () => {
    setRuns(null);
    setError(null);
    const answer = await fetchWorkspaceRuns(workspaceRunsQuery(state, nowRef.current()));
    if (!alive.current) return;
    if (failed(answer)) setError(answer.failure);
    else {
      setRuns(answer.items);
      setNext(answer.next_cursor);
    }
  }, [state]);

  React.useEffect(() => {
    void load();
    setVersion(state.version);
  }, [load, state.version]);

  React.useEffect(() => {
    void fetchContractChoices().then((answer) => alive.current && !failed(answer) && setContracts(answer));
    void fetchProjects().then((answer) => alive.current && !failed(answer) && setProjects(answer));
    void fetchSettings().then((answer) => alive.current && !failed(answer) && setRetention(answer));
  }, []);

  // Read each running row again until it ends.
  const running = (runs ?? []).filter((run) => run.state === 'running').map((run) => `${run.contract_slug}/${run.number}`);
  const runningKey = running.join(',');
  React.useEffect(() => {
    if (!runningKey) return undefined;
    const timer = setTimeout(async () => {
      for (const key of runningKey.split(',')) {
        const [slug, number] = key.split('/');
        const answer = await fetchRunDetail(slug, Number(number));
        if (!alive.current || failed(answer)) continue;
        setRuns((rows) => (rows ?? []).map((row) => (row.contract_slug === slug && row.number === answer.run.number ? { ...row, ...answer.run } : row)));
      }
    }, ROW_POLL_MS);
    return () => clearTimeout(timer);
  }, [runningKey, runs]);

  const filtered = hasFilters(state);
  const versions = [...new Set((runs ?? []).map((run) => run.version_label).filter((label): label is string => Boolean(label)))];

  return (
    <Page>
      <PageHeader
        title="Runs"
        description="Every contract run in this workspace, from the page, the CLI and CI."
        breadcrumb={[CONTRACTS_CRUMBS[0], CONTRACTS_CRUMBS[1], { label: 'Runs' }]}
        tabs={<ContractTestingTabs active="runs" />}
        primaryAction={
          canRun ? (
            <Button asChild data-testid="crs-run-contract">
              <Link href={CONTRACTS_LIST_ROUTE}>
                <Play aria-hidden />
                Run a contract
              </Link>
            </Button>
          ) : undefined
        }
      />
      <PageBody>
        <div className="ctx" data-testid="contract-runs">
          <section className="ctx-table-wrap" aria-label="Runs">
            <div className="ctx-toolbar crs-toolbar">
              <select
                className="ppub-select crs-filter"
                aria-label="Contract"
                value={state.contract}
                onChange={(event) => go({ contract: event.target.value })}
                data-testid="crs-contract"
              >
                <option value="">All contracts</option>
                {state.contract && !contracts.some((item) => item.slug === state.contract) ? <option value={state.contract}>{state.contract}</option> : null}
                {contracts.map((item) => (
                  <option key={item.slug} value={item.slug}>
                    {item.name}
                  </option>
                ))}
              </select>
              <select
                className="ppub-select crs-filter"
                aria-label="Project"
                value={state.project}
                onChange={(event) => go({ project: event.target.value })}
                data-testid="crs-project"
              >
                <option value="">All projects</option>
                {state.project && !projects.some((item) => item.slug === state.project) ? <option value={state.project}>{state.project}</option> : null}
                {projects.map((item) => (
                  <option key={item.id} value={item.slug}>
                    {item.name}
                  </option>
                ))}
              </select>
              <form
                className="crs-version"
                onSubmit={(event) => {
                  event.preventDefault();
                  go({ version: version.trim() });
                }}
              >
                <input
                  className="ppub-select crs-filter"
                  list="crs-versions"
                  value={version}
                  maxLength={255}
                  placeholder="Any version"
                  aria-label="Version"
                  onChange={(event) => setVersion(event.target.value)}
                  onBlur={() => version.trim() !== state.version && go({ version: version.trim() })}
                  data-testid="crs-version"
                />
                <datalist id="crs-versions">
                  {versions.map((label) => (
                    <option key={label} value={label} />
                  ))}
                </datalist>
              </form>
              <select
                className="ppub-select crs-filter"
                aria-label="Trigger"
                value={state.trigger}
                onChange={(event) => go({ trigger: event.target.value as RunTriggerFilter })}
                data-testid="crs-trigger"
              >
                {(['all', ...RUN_TRIGGERS] as RunTriggerFilter[]).map((trigger) => (
                  <option key={trigger} value={trigger}>
                    {TRIGGER_FILTER_LABEL[trigger]}
                  </option>
                ))}
              </select>
              <select
                className="ppub-select crs-filter"
                aria-label="When"
                value={state.date}
                onChange={(event) => go({ date: event.target.value as RunDateFilter })}
                data-testid="crs-date"
              >
                {RUN_DATE_FILTERS.map((date) => (
                  <option key={date} value={date}>
                    {DATE_FILTER_LABEL[date]}
                  </option>
                ))}
              </select>
              <div className="ctx-chips" role="group" aria-label="Verdict">
                {RUN_VERDICT_FILTERS.map((chip) => (
                  <button
                    key={chip}
                    type="button"
                    className="ctx-chip"
                    aria-pressed={chip === state.verdict}
                    onClick={() => go({ verdict: chip })}
                    data-testid={`crs-chip-${chip}`}
                  >
                    {RUN_VERDICT_LABEL[chip]}
                  </button>
                ))}
              </div>
            </div>

            {query.problems.length > 0 ? (
              <ul className="ctx-problems" data-testid="crs-problems">
                {query.problems.map((problem) => (
                  <li key={problem}>{problem}</li>
                ))}
              </ul>
            ) : null}

            {error ? (
              <ErrorBanner title="Could not load the runs." description={error} onRetry={() => void load()} retryLabel="Try again" data-testid="crs-error" />
            ) : runs !== null && runs.length === 0 ? (
              filtered || state.cursor ? (
                <EmptyState
                  variant="compact"
                  titleAs="h2"
                  title="No run matches these filters."
                  action={
                    <Button variant="outline" onClick={() => router.push(runsRoute({ date: 'any' }))} data-testid="crs-clear">
                      Clear filters
                    </Button>
                  }
                  data-testid="crs-no-match"
                />
              ) : (
                <EmptyState
                  variant="compact"
                  titleAs="h2"
                  icon={<History aria-hidden />}
                  title="No runs yet"
                  description="Run a contract, or record one from CI."
                  action={
                    canRun ? (
                      <Button asChild variant="outline">
                        <Link href={CONTRACTS_LIST_ROUTE}>Run a contract</Link>
                      </Button>
                    ) : undefined
                  }
                  data-testid="crs-empty"
                />
              )
            ) : (
              <div className="ppx__table-wrap">
                <table className="ppx__table ctx-table" data-testid="crs-table">
                  <caption className="sr-only">Contract runs, newest first</caption>
                  <thead>
                    <tr>
                      <th scope="col">Run</th>
                      <th scope="col">Contract</th>
                      <th scope="col">Version</th>
                      <th scope="col">Trigger</th>
                      <th scope="col">Verdict</th>
                      <th scope="col">Cases</th>
                      <th scope="col">Duration</th>
                      <th scope="col">When</th>
                    </tr>
                  </thead>
                  {runs === null ? (
                    <SkeletonTableRows columns={['3rem', '30%', '6rem', '20%', '8rem', '4rem', '4rem', '9rem']} data-testid="crs-skeleton" />
                  ) : (
                    <tbody>
                      {runs.map((run) => {
                        const verdict = historyVerdict(run);
                        return (
                          <tr key={`${run.contract_slug}/${run.number}`} data-testid={`crs-row-${run.contract_slug}-${run.number}`}>
                            <th scope="row" className="ctc-num">
                              <Link className="ctk-link" href={runRoute(run.contract_slug, run.number)}>
                                #{run.number}
                                <span className="sr-only"> of {run.contract_name}</span>
                              </Link>
                            </th>
                            <td>
                              <span className="crs-contract">{run.contract_name}</span>
                              <span className="ppx__meta">{run.project_name ?? 'Project deleted'}</span>
                            </td>
                            <td className="ppx__mono">{run.version_label ?? '—'}</td>
                            <td>
                              {runTrigger(run)}
                              {runLiveMark(run) ? (
                                <span className="crn-live-mark" data-testid={`crs-live-${run.contract_slug}-${run.number}`}>
                                  {runLiveMark(run)}
                                </span>
                              ) : null}
                            </td>
                            <td>
                              <Badge status={verdict.status} dot>
                                {verdict.label}
                              </Badge>
                            </td>
                            <td className="ctc-num">{runCasesCell(run)}</td>
                            <td className="ctc-num">{durationText(run.duration_ms)}</td>
                            <td className="ppx__when">{run.state === 'running' ? 'now' : formatRunWhen(run.started_at)}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  )}
                </table>
              </div>
            )}

            {!error && runs !== null && runs.length > 0 ? (
              <div className="ctx-table-foot">
                <span className="ppx__meta" data-testid="crs-count">
                  {runs.length === 1 ? '1 run' : `${runs.length} runs`}
                  {state.cursor || next ? ' on this page' : ''} · {retentionText(retention)}
                </span>
                <div className="ctx-pager">
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={!state.cursor}
                    title={!state.cursor ? 'This is the first page' : undefined}
                    onClick={() => go({})}
                    data-testid="crs-first"
                  >
                    First page
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={!next}
                    title={!next ? 'This is the last page' : undefined}
                    onClick={() => router.push(runsRoute({ ...state, cursor: next ?? '' }))}
                    data-testid="crs-next"
                  >
                    Next
                  </Button>
                </div>
              </div>
            ) : null}
          </section>

          <CommandBlock title="The same, from anywhere" headingLevel={2} surfaces={runsCommandSurfaces(state)} data-testid="crs-commands" />
        </div>
      </PageBody>
    </Page>
  );
}

export default RunsHistoryClient;
