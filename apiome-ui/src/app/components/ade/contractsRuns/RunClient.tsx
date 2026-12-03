'use client';

/**
 * One run of a saved contract — `/ade/dashboard/contracts/runs/[slug]/[number]` (SCT-6.5, #7407).
 *
 * Built to `docs/mockups/contract-testing/run.html`, so a failed run explains itself to someone who did
 * not write the contract:
 *
 * * a banner with the verdict in words, then the stamps — the version and spec stamp checked, the
 *   contract revision, what started it, strictness and reading, how long it took — and the tiles;
 * * the cases worst first (chips All / Failed / Unchecked); the case picked (`?case=` keeps it) opens
 *   in the Check page's result view: the operation, the findings grouped by part, each with the spec
 *   fragment beside what the case has. Schema cases (SCT-9.8) are grouped by their schema and open in
 *   the payload test's result view; a schema the version no longer has says **Schema not in this
 *   version**, with the names it does have;
 * * **Compare with the previous run** lists the cases whose verdict changed;
 * * **Download** (⋯) as JUnit XML, JSON or Markdown; **Run again** against this or another version,
 *   optionally with another strictness — the new run opens when it starts.
 *
 * States: a run still checking (a job) shows its progress and is read again every two seconds; Download
 * and Compare wait for it with the reason. A run that could not run is a danger banner with the reason,
 * never a failed contract. A run removed by retention says so. Loading draws skeleton tiles; a failed
 * read is one banner with **Try again**. A role without `contracts:create` has no **Run again**.
 */

import * as React from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Download, GitCompareArrows, Play } from 'lucide-react';
import { Badge, Button, CommandBlock, EmptyState, ErrorBanner, Skeleton } from '@/app/components/ui';
import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { useMyPermissions } from '@/app/components/ade/access/useMyPermissions';
import { ContractTestingTabs } from '@/app/components/ade/contractsOverview/ContractTestingTabs';
import { EntryResult } from '@/app/components/ade/contractsCheck/ResultCard';
import { SchemaEntryResult } from '@/app/components/ade/dashboard/test-bench/SchemaEntryResult';
import { VERDICT_TEXT } from '@lib/contracts-check';
import type { Json } from '@lib/contracts-check-payload';
import { contractRoute, type ContractDetail, type RunRow } from '@lib/contracts-detail';
import { CONTRACTS_CRUMBS } from '@lib/contracts-overview';
import {
  RUNS_ROUTE,
  RUN_CASE_FILTERS,
  RUN_DOWNLOADS,
  changeSide,
  compareBlocker,
  compareRuns,
  downloadBlocker,
  filterRunCases,
  groupRunCases,
  historyVerdict,
  runBanner,
  runCaseRows,
  runCommandSurfaces,
  runRoute,
  runStamps,
  runTiles,
  type RunAgainProfile,
  type RunCaseFilter,
  type RunComparison,
  type RunDetail,
  type RunDownloadFormat,
} from '@lib/contracts-runs';
import { readRunLive, type CaseLive } from '@lib/contracts-live';
import { missingSchema, schemaEntryOf, type MissingSchema } from '@lib/contracts-schema-case';
import { RunAgainDialog } from './RunAgainDialog';
import {
  failed,
  fetchContract,
  fetchPreviousRun,
  fetchRunDetail,
  fetchSpecDocument,
  fetchVersions,
  runDownloadUrl,
  startRunAgain,
  type CallFailure,
  type VersionChoice,
} from './runsApi';

/**
 * What happened to a case's request in a live run (SCT-8.4): whether it was sent and answered, why
 * not, and — for an answered case — the target's answer beside the response the case stores.
 *
 * @param props - The entry's `live` block, read.
 * @returns The block under the case's findings.
 */
function LiveCase({ live }: { live: CaseLive }) {
  const sides = [
    { id: 'stored', title: 'The case stores', response: live.stored, none: 'The case stores no response, so only the spec was checked.' },
    { id: 'answer', title: 'The target answered', response: live.response, none: live.omitted ?? 'The answer was not kept.' },
  ];
  return (
    <div className="crn-live" data-testid="crn-live">
      <div className="crn-live__head">
        <h3 className="ctk-caps">Live</h3>
        <Badge status={live.outcome === 'answered' ? 'ok' : 'warn'} data-testid="crn-live-outcome">
          {live.label}
        </Badge>
        {live.durationMs !== null && live.sent ? <span className="ppx__meta">{live.durationMs} ms</span> : null}
      </div>
      {live.outcome !== 'answered' ? (
        <p className="ppub-hint" data-testid="crn-live-reason">
          {live.reason ?? 'The request was not sent.'}
        </p>
      ) : (
        <div className="crn-live__pair">
          {sides.map((side) => (
            <div key={side.id} data-testid={`crn-live-${side.id}`}>
              <span className="ctk-caps">
                {side.title}
                {side.response?.status ? ` · ${side.response.status}` : ''}
              </span>
              {side.response?.body ? (
                <pre className="ctk-pre crn-live__body" tabIndex={0} aria-label={`${side.title}: body`}>
                  {side.response.body}
                </pre>
              ) : (
                <p className="ppub-hint">{side.response ? (side.response.note ?? 'No body.') : side.none}</p>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** The most schema names **Schema not in this version** lists; the rest are counted. */
export const MAX_SCHEMA_NAMES = 30;

/**
 * A schema case whose schema the checked version does not have: what it has instead.
 *
 * @param props - What the report says, and the version.
 * @returns The note over the case's findings.
 */
function MissingSchemaNote({ missing, version }: { missing: MissingSchema; version: string | null }) {
  const shown = missing.names.slice(0, MAX_SCHEMA_NAMES);
  const more = missing.names.length - shown.length;
  return (
    <div className="crn-missing-schema" data-testid="crn-missing-schema">
      <h3 className="ctk-caps">Schema not in this version</h3>
      {shown.length > 0 ? (
        <>
          <p className="ppub-hint">{version ?? 'The version'} has these schemas:</p>
          <ul className="crn-missing-schema__names">
            {shown.map((name) => (
              <li key={name}>
                <code className="ctk-code">{name}</code>
              </li>
            ))}
          </ul>
          {more > 0 ? <p className="ppub-hint">and {more} more.</p> : null}
        </>
      ) : (
        <p className="ppub-hint">Change the schema on the contract to one the version has.</p>
      )}
    </div>
  );
}

/** How often a running run is read again. */
export const RUN_POLL_MS = 2000;

/** Cases per page of the cases table. */
export const RUN_CASES_PAGE = 25;

/** How each case chip reads. */
const CASE_CHIP_LABEL: Record<RunCaseFilter, string> = { all: 'All', failed: 'Failed', unchecked: 'Unchecked' };

/** Props for {@link RunClient}. */
export interface RunClientProps {
  slug: string;
  number: number;
  /** The case to open (`?case=`), or `null` for the worst one. */
  caseIndex: number | null;
}

/**
 * The run page.
 *
 * @param props - The contract's handle, the run number and the case to open.
 * @returns The page.
 */
export function RunClient({ slug, number, caseIndex }: RunClientProps) {
  const router = useRouter();
  const permissions = useMyPermissions();
  const canRun = permissions.status === 'ready' && permissions.can('contracts:create');
  const [detail, setDetail] = React.useState<RunDetail | null>(null);
  const [loadError, setLoadError] = React.useState<CallFailure | null>(null);
  const [contract, setContract] = React.useState<ContractDetail | null>(null);
  const [previous, setPrevious] = React.useState<RunRow | null | undefined>(undefined);
  const [comparison, setComparison] = React.useState<RunComparison | 'loading' | CallFailure | null>(null);
  const [document, setDocument] = React.useState<Json | null>(null);
  const [filter, setFilter] = React.useState<RunCaseFilter>('all');
  const [page, setPage] = React.useState(0);
  const [againOpen, setAgainOpen] = React.useState(false);
  const [versions, setVersions] = React.useState<VersionChoice[]>([]);
  const [starting, setStarting] = React.useState(false);
  const [againError, setAgainError] = React.useState<string | null>(null);
  const alive = React.useRef(true);
  React.useEffect(() => {
    // Set on every mount: Strict Mode runs the cleanup once and mounts again.
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const load = React.useCallback(async () => {
    setLoadError(null);
    setDetail(null);
    const [run, owner, before] = await Promise.all([fetchRunDetail(slug, number), fetchContract(slug), fetchPreviousRun(slug, number)]);
    if (!alive.current) return;
    if (failed(run)) {
      setLoadError(run);
      return;
    }
    setDetail(run);
    setContract(failed(owner) ? null : owner);
    setPrevious(failed(before) ? undefined : before);
  }, [slug, number]);

  React.useEffect(() => {
    void load();
  }, [load]);

  // Follow a run that is still checking.
  const isRunning = detail?.run.state === 'running';
  React.useEffect(() => {
    if (!isRunning) return undefined;
    const timer = setTimeout(async () => {
      const next = await fetchRunDetail(slug, number);
      if (alive.current && !failed(next)) setDetail(next);
    }, RUN_POLL_MS);
    return () => clearTimeout(timer);
  }, [isRunning, detail, slug, number]);

  // The version's document, for each finding's spec fragment.
  const projectId = contract?.project.id ?? null;
  const versionId = detail?.run.version_id ?? null;
  React.useEffect(() => {
    if (!projectId || !versionId) return undefined;
    const controller = new AbortController();
    void fetchSpecDocument(projectId, versionId, controller.signal).then((answer) => {
      if (alive.current && !failed(answer)) setDocument(answer);
    });
    return () => controller.abort();
  }, [projectId, versionId]);

  const openComparison = async () => {
    if (!detail || !previous) return;
    setComparison('loading');
    const before = await fetchRunDetail(slug, previous.number);
    if (!alive.current) return;
    setComparison(failed(before) ? before : compareRuns(detail, before));
  };

  const openRunAgain = () => {
    setAgainError(null);
    setAgainOpen(true);
    if (projectId) void fetchVersions(projectId).then((answer) => alive.current && !failed(answer) && setVersions(answer));
  };

  const runAgain = async (version: string, profile: RunAgainProfile) => {
    setStarting(true);
    setAgainError(null);
    const started = await startRunAgain(slug, version, profile);
    if (!alive.current) return;
    setStarting(false);
    if (failed(started)) {
      setAgainError(started.failure);
      return;
    }
    setAgainOpen(false);
    router.push(runRoute(slug, started.number));
  };

  const download = (format: RunDownloadFormat) => {
    const link = window.document.createElement('a');
    link.href = runDownloadUrl(slug, number, format);
    link.download = `${slug}-run-${number}.${RUN_DOWNLOADS.find((item) => item.id === format)?.extension ?? 'txt'}`;
    window.document.body.appendChild(link);
    link.click();
    link.remove();
  };

  const name = contract?.name ?? slug;
  const crumbs = [CONTRACTS_CRUMBS[0], CONTRACTS_CRUMBS[1], { label: 'Runs', href: RUNS_ROUTE }];

  if (!detail) {
    const missing = loadError?.status === 404;
    return (
      <Page>
        <PageHeader title={missing ? 'Run not found' : `Run #${number}`} breadcrumb={[...crumbs, { label: `#${number}` }]} tabs={<ContractTestingTabs active="runs" />} />
        <PageBody>
          <div className="ctx" data-testid="contract-run">
            {missing ? (
              <EmptyState
                variant="compact"
                titleAs="h2"
                title={loadError.code === 'contracts-run-pruned' ? 'This run was removed.' : `No run #${number} of ${slug}.`}
                description={loadError.failure}
                action={
                  <Button asChild variant="outline">
                    <Link href={`${RUNS_ROUTE}?contract=${encodeURIComponent(slug)}`}>Runs of this contract</Link>
                  </Button>
                }
                data-testid="crn-missing"
              />
            ) : loadError ? (
              <ErrorBanner title="Could not load the run." description={loadError.failure} onRetry={() => void load()} retryLabel="Try again" data-testid="crn-error" />
            ) : (
              <div className="ctk-tiles" role="status" aria-label="Loading the run" data-testid="crn-loading">
                {[0, 1, 2, 3].map((tile) => (
                  <Skeleton key={tile} className="ctk-tile__skeleton" />
                ))}
              </div>
            )}
          </div>
        </PageBody>
      </Page>
    );
  }

  const { run, report } = detail;
  const banner = runBanner(run, report, previous ?? null);
  const rows = report ? runCaseRows(report) : [];
  const groups = groupRunCases(filterRunCases(rows, filter));
  const grouped = groups.some((group) => group.schema !== null);
  const shownRows = groups.flatMap((group) => group.rows);
  const pages = Math.max(1, Math.ceil(shownRows.length / RUN_CASES_PAGE));
  const pageRows = shownRows.slice(page * RUN_CASES_PAGE, (page + 1) * RUN_CASES_PAGE);
  const picked = caseIndex !== null && rows.some((row) => row.index === caseIndex) ? caseIndex : (rows[0]?.index ?? null);
  const entry = report && picked !== null ? (report.entries.find((item) => item.index === picked) ?? null) : null;
  const schemaEntry = entry ? schemaEntryOf(entry, run) : null;
  const missing = schemaEntry ? missingSchema(schemaEntry.findings) : null;
  // A live run's entry also says what happened to the case's request, and holds both responses.
  const liveCase = entry && report ? (detail.live[report.entries.indexOf(entry)] ?? null) : null;
  const liveRun = readRunLive(run.live);
  const compareWhy = liveRun ? 'A live run checks what a target answers, so it is not compared with the run before it.' : compareBlocker(run, previous);
  const downloadWhy = downloadBlocker(run);
  const verdict = historyVerdict(run);

  return (
    <Page>
      <PageHeader
        title={`${name} · run #${run.number}`}
        description={`Each case of the contract, checked against ${contract?.project.name ?? 'its project'} ${run.version_label ?? ''}.`.replace(' .', '.')}
        breadcrumb={[...crumbs, { label: `#${run.number}` }]}
        tabs={<ContractTestingTabs active="runs" />}
        actions={
          <Button
            variant="outline"
            disabled={compareWhy !== null || comparison === 'loading'}
            title={compareWhy ?? undefined}
            aria-describedby={compareWhy ? 'crn-compare-why' : undefined}
            aria-expanded={comparison !== null}
            onClick={() => (comparison ? setComparison(null) : void openComparison())}
            data-testid="crn-compare"
          >
            <GitCompareArrows aria-hidden />
            {comparison && comparison !== 'loading' ? 'Hide the comparison' : 'Compare with the previous run'}
          </Button>
        }
        overflow={{
          items: [
            ...RUN_DOWNLOADS.map((format) => ({
              id: `download-${format.id}`,
              label: `Download as ${format.label}`,
              icon: Download,
              disabledReason: downloadWhy ?? undefined,
              onSelect: () => download(format.id),
            })),
            { id: 'contract', label: 'Open the contract', href: contractRoute(slug), separatorBefore: true },
          ],
        }}
        primaryAction={
          canRun ? (
            <Button onClick={openRunAgain} disabled={isRunning} title={isRunning ? 'Available when the run ends.' : undefined} data-testid="crn-run-again">
              <Play aria-hidden />
              Run again
            </Button>
          ) : undefined
        }
      />
      <PageBody>
        <div className="ctx" data-testid="contract-run">
          {compareWhy ? (
            <span className="sr-only" id="crn-compare-why">
              {compareWhy}
            </span>
          ) : null}

          <section className={`crn-banner crn-banner--${banner.tone}`} role="status" aria-live="polite" data-testid="crn-banner">
            <div className="crn-banner__title">
              <Badge status={verdict.status} dot>
                {verdict.label}
              </Badge>
              <span>{banner.title}</span>
            </div>
            {banner.body ? <p className="crn-banner__body">{banner.body}</p> : null}
            {run.state === 'running' ? (
              <progress className="crn-progress" value={run.cases_done} max={Math.max(run.case_count, 1)} aria-label="Cases checked" data-testid="crn-progress" />
            ) : null}
          </section>

          <p className="ctd-facts" data-testid="crn-stamps">
            {runStamps(run).map((stamp) => (
              <span key={stamp.id} className="ctd-fact" data-testid={`crn-stamp-${stamp.id}`}>
                {stamp.label}
                <b> {stamp.value}</b>
              </span>
            ))}
            {run.message ? <span className="ctd-fact">“{run.message}”</span> : null}
          </p>

          <div className="ctk-tiles" data-testid="crn-tiles">
            {runTiles(run).map((tile) => (
              <div key={tile.id} className="ctk-tile" data-testid={`crn-tile-${tile.id}`}>
                <span className="ctk-caps">{tile.label}</span>
                {tile.value === null ? <Skeleton className="ctk-tile__skeleton" /> : <span className="ctk-tile__value">{tile.value}</span>}
              </div>
            ))}
          </div>

          {comparison ? (
            <section className="ppub-card crn-compare" aria-labelledby="crn-compare-h" data-testid="crn-comparison">
              {comparison === 'loading' ? (
                <p className="ppub-hint" role="status">
                  Reading the previous run…
                </p>
              ) : failed(comparison) ? (
                <ErrorBanner title="Could not read the previous run." description={comparison.failure} onRetry={() => void openComparison()} retryLabel="Try again" />
              ) : (
                <>
                  <div className="ppub-card__head">
                    <h2 className="ppub-card__title" id="crn-compare-h">
                      {comparison.title}
                    </h2>
                    <span className="ppub-hint">{comparison.subtitle}</span>
                  </div>
                  {comparison.changed.length === 0 ? (
                    <p className="ppub-hint" data-testid="crn-compare-same">
                      Every case kept its verdict.
                    </p>
                  ) : (
                    <>
                      <h3 className="ctk-caps">Cases whose verdict changed</h3>
                      <ul className="crn-changes">
                        {comparison.changed.map((change) => (
                          <li key={`${change.name}-${change.index}`} className="crn-change" data-testid="crn-change">
                            {change.index !== null ? (
                              <Link className="ctk-link" href={runRoute(slug, run.number, change.index)}>
                                {change.name}
                              </Link>
                            ) : (
                              <span>{change.name}</span>
                            )}
                            <span className="crn-change__verdicts">
                              <Badge status={change.from === 'absent' ? 'unknown' : VERDICT_TEXT[change.from].status}>{changeSide(change.from)}</Badge>
                              <span aria-label="became">→</span>
                              <Badge status={change.to === 'absent' ? 'unknown' : VERDICT_TEXT[change.to].status}>{changeSide(change.to)}</Badge>
                            </span>
                          </li>
                        ))}
                      </ul>
                      <p className="ppub-hint" data-testid="crn-compare-kept">
                        {comparison.kept === 1 ? '1 case kept its verdict.' : `${comparison.kept} cases kept their verdict.`}
                      </p>
                    </>
                  )}
                </>
              )}
            </section>
          ) : null}

          {report ? (
            <div className="crn-split">
              <section className="ctx-table-wrap" aria-labelledby="crn-cases-h" data-testid="crn-cases">
                <div className="ctx-toolbar">
                  <h2 className="ppub-card__title" id="crn-cases-h">
                    Cases, worst first
                  </h2>
                  <div className="ctx-chips" role="group" aria-label="Show">
                    {RUN_CASE_FILTERS.map((chip) => (
                      <button
                        key={chip}
                        type="button"
                        className="ctx-chip"
                        aria-pressed={chip === filter}
                        onClick={() => {
                          setFilter(chip);
                          setPage(0);
                        }}
                        data-testid={`crn-chip-${chip}`}
                      >
                        {CASE_CHIP_LABEL[chip]}
                      </button>
                    ))}
                  </div>
                </div>
                {shownRows.length === 0 ? (
                  <p className="ppub-hint" data-testid="crn-cases-none">
                    No case of this run is {filter}.
                  </p>
                ) : (
                  <div className="ppx__table-wrap">
                    <table className="ppx__table ctx-table">
                      <caption className="sr-only">The run’s cases, worst first</caption>
                      <thead>
                        <tr>
                          <th scope="col">Case</th>
                          <th scope="col">Operation or schema</th>
                          <th scope="col">Verdict</th>
                          <th scope="col">Findings</th>
                        </tr>
                      </thead>
                      {groups.map((group) => {
                        const inPage = group.rows.filter((row) => pageRows.includes(row));
                        return inPage.length === 0 ? null : (
                          <tbody key={group.title}>
                            {grouped ? (
                              <tr className="crn-group" data-testid="crn-group">
                                <th scope="rowgroup" colSpan={4}>
                                  {group.title} <span className="ppx__meta">· {group.tally}</span>
                                  {group.missing ? <span className="crn-group__missing"> · Schema not in this version</span> : null}
                                </th>
                              </tr>
                            ) : null}
                            {inPage.map((row) => (
                              <tr key={row.index} aria-current={row.index === picked ? 'true' : undefined} data-testid={`crn-case-${row.index}`}>
                                <th scope="row">
                                  <button type="button" className="ctk-rows__open crn-case__open" onClick={() => router.replace(runRoute(slug, run.number, row.index), { scroll: false })}>
                                    {row.name}
                                    <span className="sr-only"> — show its findings</span>
                                  </button>
                                </th>
                                <td className="ppx__mono">{row.operation}</td>
                                <td>
                                  <Badge status={VERDICT_TEXT[row.verdict].status} dot>
                                    {VERDICT_TEXT[row.verdict].label}
                                  </Badge>
                                </td>
                                <td>{row.findings}</td>
                              </tr>
                            ))}
                          </tbody>
                        );
                      })}
                    </table>
                  </div>
                )}
                <div className="ctx-table-foot">
                  <span className="ppx__meta" data-testid="crn-cases-count">
                    {shownRows.length > RUN_CASES_PAGE ? `${pageRows.length} of ${shownRows.length}` : `${shownRows.length} of ${rows.length}`} cases
                    {run.counts?.disabled ? ` · ${run.counts.disabled} disabled, not checked` : ''}
                  </span>
                  {pages > 1 ? (
                    <div className="ctx-pager">
                      <Button size="sm" variant="outline" disabled={page === 0} title={page === 0 ? 'Already on the first page' : undefined} onClick={() => setPage(page - 1)}>
                        Previous
                      </Button>
                      <Button size="sm" variant="outline" disabled={page >= pages - 1} title={page >= pages - 1 ? 'Already on the last page' : undefined} onClick={() => setPage(page + 1)}>
                        Next
                      </Button>
                    </div>
                  ) : null}
                </div>
              </section>

              {entry ? (
                <section className="ppub-card crn-case" aria-labelledby="crn-case-h" data-testid="crn-case-result">
                  <div className="ppub-card__head">
                    <div className="ctk-result-title">
                      <h2 className="ppub-card__title" id="crn-case-h">
                        {entry.name ?? `Case ${entry.index + 1}`}
                      </h2>
                      <Badge status={VERDICT_TEXT[entry.verdict].status} dot>
                        {VERDICT_TEXT[entry.verdict].label}
                      </Badge>
                    </div>
                    {entry.expect === 'invalid' ? <span className="ppub-hint">The spec must refuse this case.</span> : null}
                  </div>
                  {missing ? <MissingSchemaNote missing={missing} version={run.version_label} /> : null}
                  {schemaEntry ? (
                    <SchemaEntryResult entry={schemaEntry} sentLabel="Case has" />
                  ) : (
                    <EntryResult
                      entry={entry}
                      props={{ document, specHref: null, ignore: [], sentLabel: liveCase?.outcome === 'answered' ? 'Target answered' : 'Case has' }}
                    />
                  )}
                  {liveCase ? <LiveCase live={liveCase} /> : null}
                  <p className="ppub-hint">
                    <Link className="ctk-link" href={contractRoute(slug)}>
                      Edit the case on the contract
                    </Link>
                  </p>
                </section>
              ) : null}
            </div>
          ) : run.state === 'running' ? (
            <p className="ppub-hint" data-testid="crn-cases-wait">
              The cases and their findings appear when the run ends.
            </p>
          ) : null}

          <CommandBlock title="The same, from anywhere" headingLevel={2} surfaces={runCommandSurfaces(slug, run.number, run.version_label ?? '', liveRun?.target.slug ?? '')} data-testid="crn-commands" />

          <RunAgainDialog
            open={againOpen}
            slug={slug}
            current={run.version_label ?? ''}
            profile={run.profile}
            versions={versions}
            busy={starting}
            error={againError}
            onClose={() => setAgainOpen(false)}
            onRun={(version, profile) => void runAgain(version, profile)}
          />
        </div>
      </PageBody>
    </Page>
  );
}

export default RunClient;
