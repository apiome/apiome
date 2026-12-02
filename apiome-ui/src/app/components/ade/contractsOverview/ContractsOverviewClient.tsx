'use client';

/**
 * **Contracts** — `/ade/dashboard/contracts`, the landing of the Contracts area (SCT-6.1, #7403).
 *
 * Built to `docs/mockups/contract-testing/overview.html`:
 *
 * * the area's **tab row** ({@link ContractTestingTabs}), shared by every Contracts page;
 * * one **status strip** (DESIGN.md §5.4) for failing contracts, contracts with cases that match no
 *   operation, and contracts never run — one detail row open at a time;
 * * a **facts line**: contracts, cases, passing, projects;
 * * one **contracts table** — contract, project, the versions it is checked against, last run,
 *   verdict, owner — with search, filter chips and the page kept in the address, and a row menu;
 * * **Start something**, by who is asking, and **The same, from anywhere**.
 *
 * The first-run explainer says what Contracts are in two sentences and links the page that tells
 * the two testing areas apart; it stays open on an empty workspace, and once contracts exist
 * it shows (dismissibly) only when the strip is absent, so the page never stacks two banners.
 *
 * States: an empty workspace has no strip and no facts line, and the table is one empty state with
 * **Check a payload**; loading draws skeleton rows; a failed read is one banner with **Try again**.
 * A role without `contracts:create` sees no **New contract**, no "keep it working" entries and no
 * **Run now**; **Check a payload** stays (it stores nothing). Anything in the address that cannot
 * be used is said under the toolbar, never dropped.
 *
 * **Check a payload** opens its page (SCT-6.2, #7404); **New contract** and **Import contract
 * files** open their dialogs on the Contracts list (SCT-6.3, #7405). Until the Runs and Workflows
 * screens ship (SCT-6.5–6.6), each other action opens its `apiome contract` command instead of a
 * page.
 */

import * as React from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { FileUp, Plus, ScanSearch, Search, Workflow } from 'lucide-react';
import {
  Alert,
  Button,
  DismissibleCallout,
  EmptyState,
  ErrorBanner,
  FactsLine,
  StatusStrip,
  type StatusStripItem,
} from '@/app/components/ui';
import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { useMyPermissions } from '@/app/components/ade/access/useMyPermissions';
import { AREA_EXPLAINER_DOC, buildDocsHref } from '@/app/utils/docsLinks';
import {
  CONTRACTS_CRUMBS,
  CONTRACT_FILTERS,
  FILTER_LABEL,
  MAX_SEARCH_LENGTH,
  SUMMARY_MAX_CONTRACTS,
  WAYS_IN,
  overviewRoute,
  overviewStatuses,
  type ContractFilter,
  type ContractPage,
  type ContractsSummary,
  type OverviewQuery,
} from '@lib/contracts-overview';
import { ContractTestingTabs } from './ContractTestingTabs';
import { CommandDialog, ContractsTable, SameFromAnywhere, WaysIn, type CommandRequest } from './OverviewPanels';
import { describeFailure, fetchContracts, fetchSummary } from './overviewApi';

/** The permission every write on this page needs. */
const WRITE_PERMISSION = 'contracts:create';

/** A read of the page: its data, or why it failed. */
type Read<T> = { data: T | null; error: string | null };

/** The entry point of each header action, so the header and "Start something" say the same. */
const WAY = Object.fromEntries(WAYS_IN.flatMap((group) => group.ways).map((way) => [way.id, way]));

/**
 * The command an entry point opens.
 *
 * @param id - The entry point's id in {@link WAYS_IN}.
 * @returns The dialog's request.
 */
function wayCommand(id: string): CommandRequest {
  const way = WAY[id];
  return { title: way.title, description: way.description, command: way.command ?? '' };
}

/**
 * The chip's count from the summary.
 *
 * @param summary - The summary.
 * @param chip - The chip.
 * @returns The number of contracts with that verdict.
 */
function chipCount(summary: ContractsSummary, chip: Exclude<ContractFilter, 'all'>): number {
  return summary.verdicts[chip];
}

/**
 * The Contracts landing.
 *
 * @param props - The address it was opened with.
 * @returns The page.
 */
export default function ContractsOverviewClient({ query }: { query: OverviewQuery }) {
  const router = useRouter();
  const permissions = useMyPermissions();
  const canWrite = permissions.status === 'ready' && permissions.can(WRITE_PERMISSION);
  const [page, setPage] = React.useState<Read<ContractPage>>({ data: null, error: null });
  const [summary, setSummary] = React.useState<Read<ContractsSummary>>({ data: null, error: null });
  const [command, setCommand] = React.useState<CommandRequest | null>(null);
  const [search, setSearch] = React.useState(query.q);

  const { q, filter, cursor } = query;
  const loadPage = React.useCallback(async () => {
    setPage({ data: null, error: null });
    try {
      setPage({ data: await fetchContracts({ q, filter, cursor }), error: null });
    } catch (caught) {
      setPage({ data: null, error: describeFailure(caught, 'Could not load the contracts') });
    }
  }, [q, filter, cursor]);

  const loadSummary = React.useCallback(async () => {
    setSummary({ data: null, error: null });
    try {
      setSummary({ data: await fetchSummary(), error: null });
    } catch (caught) {
      setSummary({ data: null, error: describeFailure(caught, 'Could not load the contracts') });
    }
  }, []);

  React.useEffect(() => {
    void loadPage();
  }, [loadPage]);

  React.useEffect(() => {
    void loadSummary();
  }, [loadSummary]);

  React.useEffect(() => {
    setSearch(q);
  }, [q]);

  const go = (next: Partial<Omit<OverviewQuery, 'problems'>>) =>
    router.replace(overviewRoute({ q, filter, cursor: null, ...next }));

  const totals = summary.data;
  const empty = totals !== null && totals.contracts === 0;
  const error = page.error ?? summary.error;
  const rows = page.data?.items ?? null;
  const filtered = q !== '' || filter !== 'all';

  const stripItems: StatusStripItem[] = totals
    ? overviewStatuses(totals).map((status) => ({
        id: status.id,
        tone: status.tone,
        label: status.label,
        title: status.title,
        body: status.body,
        actions: (
          <Button size="sm" variant="outline" onClick={() => go({ filter: status.filter, q: '' })}>
            List them
          </Button>
        ),
      }))
    : [];

  return (
    <Page>
      <PageHeader
        title="Contracts"
        breadcrumb={[CONTRACTS_CRUMBS[0], { label: 'Contracts' }]}
        description="Check the requests and responses you rely on against your project’s spec."
        tabs={<ContractTestingTabs active="overview" />}
        actions={
          canWrite ? (
            <Button asChild variant="outline" data-testid="ctl-new">
              <Link href={WAY.new.route ?? CONTRACTS_CRUMBS[1].href}>
                <Plus aria-hidden />
                New contract
              </Link>
            </Button>
          ) : undefined
        }
        overflow={{
          items: [
            ...(canWrite
              ? [{ id: 'import', label: 'Import contract files', icon: FileUp, onSelect: () => router.push(WAY.import.route ?? CONTRACTS_CRUMBS[1].href) }]
              : []),
            { id: 'trace', label: 'Check a workflow trace', icon: Workflow, onSelect: () => setCommand(wayCommand('trace')) },
          ],
        }}
        primaryAction={
          <Button asChild data-testid="ctl-check">
            <Link href={WAY.check.route ?? CONTRACTS_CRUMBS[1].href}>
              <ScanSearch aria-hidden />
              Check a payload
            </Link>
          </Button>
        }
      />
      <PageBody>
        <div className="ctx" data-testid="contracts-overview">
          {error ? (
            <ErrorBanner
              title="Could not load contracts."
              description={error}
              onRetry={() => {
                if (page.error) void loadPage();
                if (summary.error) void loadSummary();
              }}
              retryLabel="Try again"
              data-testid="ctl-error"
            />
          ) : stripItems.length > 0 ? (
            <StatusStrip aria-label="Contract status" caption="Needs you" storageKey="contracts:overview" items={stripItems} />
          ) : empty ? (
            <ExplainerCallout />
          ) : totals ? (
            // One banner under the header (DESIGN.md §5.4): the explainer only when nothing needs you.
            <DismissibleCallout id="contracts-explainer" reopenFrom="The Contracts guide in Help">
              <ExplainerText />
            </DismissibleCallout>
          ) : null}

          {totals && !empty && !error ? (
            <FactsLine
              page="contracts"
              aria-label="Contracts summary"
              facts={[
                { id: 'contracts', value: totals.contracts, label: totals.contracts === 1 ? 'contract' : 'contracts' },
                { id: 'cases', value: totals.cases, label: totals.cases === 1 ? 'case' : 'cases' },
                { id: 'passing', value: totals.verdicts.passed, label: 'passing' },
                { id: 'projects', value: totals.projects, label: totals.projects === 1 ? 'project' : 'projects' },
                ...(totals.truncated
                  ? [{ id: 'truncated', label: `counted over the first ${SUMMARY_MAX_CONTRACTS.toLocaleString('en-US')}`, muted: true }]
                  : []),
              ]}
            />
          ) : null}

          <section className="ctx-table-wrap" aria-label="Contracts">
            {empty ? null : (
              <div className="ctx-toolbar">
                <form
                  className="ctx-search"
                  role="search"
                  onSubmit={(event) => {
                    event.preventDefault();
                    go({ q: search.trim() });
                  }}
                >
                  <Search className="ctx-search__glyph" aria-hidden />
                  <input
                    className="ctx-search__input"
                    type="search"
                    value={search}
                    maxLength={MAX_SEARCH_LENGTH}
                    placeholder="Search contracts…"
                    aria-label="Search contracts"
                    onChange={(event) => setSearch(event.target.value)}
                    data-testid="ctl-search"
                  />
                </form>
                <div className="ctx-chips" role="group" aria-label="Filter">
                  {CONTRACT_FILTERS.map((chip) => (
                    <button
                      key={chip}
                      type="button"
                      className="ctx-chip"
                      aria-pressed={chip === filter}
                      onClick={() => go({ filter: chip })}
                      data-testid={`ctl-chip-${chip}`}
                    >
                      {FILTER_LABEL[chip]}
                      {totals && chip !== 'all' ? <span className="ctx-chip__count">{chipCount(totals, chip)}</span> : null}
                    </button>
                  ))}
                </div>
              </div>
            )}

            {query.problems.length > 0 ? (
              <ul className="ctx-problems" data-testid="ctl-problems">
                {query.problems.map((problem) => (
                  <li key={problem}>{problem}</li>
                ))}
              </ul>
            ) : null}

            {error ? null : empty ? (
              <EmptyState
                variant="compact"
                titleAs="h2"
                title="No contracts yet"
                description="Check a payload, or start a contract."
                action={
                  <Button asChild data-testid="ctl-empty-check">
                    <Link href={WAY.check.route ?? CONTRACTS_CRUMBS[1].href}>
                      <ScanSearch aria-hidden />
                      Check a payload
                    </Link>
                  </Button>
                }
                data-testid="ctl-empty"
              />
            ) : rows !== null && rows.length === 0 ? (
              <EmptyState
                variant="compact"
                titleAs="h2"
                title="No contract matches"
                description={`Nothing matches ${q ? `“${q}”` : 'this filter'}. Clear the search or choose All.`}
                action={
                  <Button variant="outline" onClick={() => router.replace(overviewRoute())}>
                    Show every contract
                  </Button>
                }
                data-testid="ctl-no-match"
              />
            ) : (
              <ContractsTable rows={rows} canWrite={canWrite} onCommand={setCommand} />
            )}

            {!error && rows !== null && rows.length > 0 ? (
              <div className="ctx-table-foot">
                <span className="ppx__meta" data-testid="ctl-count">
                  {rows.length} {rows.length === 1 ? 'contract' : 'contracts'}
                  {cursor ? ' on this page' : ''}
                  {!filtered && totals && !cursor && !page.data?.next_cursor ? ` of ${totals.contracts}` : ''}
                </span>
                <div className="ctx-pager">
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={!cursor}
                    title={!cursor ? 'This is the first page' : undefined}
                    onClick={() => go({ cursor: null })}
                  >
                    First page
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={!page.data?.next_cursor}
                    title={!page.data?.next_cursor ? 'This is the last page' : undefined}
                    onClick={() => go({ cursor: page.data?.next_cursor ?? null })}
                  >
                    Next
                  </Button>
                </div>
              </div>
            ) : null}
          </section>

          <section className="ctx-start" aria-labelledby="ctl-start-h">
            <div className="ctx-start__head">
              <h2 className="ctx-start__title" id="ctl-start-h">
                Start something
              </h2>
            </div>
            <WaysIn canWrite={canWrite} onCommand={setCommand} />
          </section>

          <SameFromAnywhere />
        </div>
        <CommandDialog request={command} onClose={() => setCommand(null)} />
      </PageBody>
    </Page>
  );
}

/**
 * The two sentences that say what Contracts are, and the link to the page that tells them from the
 * other testing area ({@link AREA_EXPLAINER_DOC}).
 *
 * @returns The explainer's text.
 */
function ExplainerText() {
  return (
    <>
      <strong>A contract is a set of requests and responses you expect to keep working.</strong> Apiome
      checks each one against an operation of your spec and shows what differs.{' '}
      <a
        className="ctl-explainer__link"
        href={buildDocsHref(AREA_EXPLAINER_DOC.page)}
        target="_blank"
        rel="noreferrer"
        data-testid="ctl-explainer-link"
      >
        {AREA_EXPLAINER_DOC.title}
      </a>
    </>
  );
}

/**
 * The first-run explainer on an empty workspace: it cannot be dismissed, because it is the page's
 * only description of the area until a contract exists.
 *
 * @returns The callout.
 */
function ExplainerCallout() {
  return (
    <Alert role="note" variant="info" data-testid="ctl-first-run">
      <ExplainerText />
    </Alert>
  );
}
