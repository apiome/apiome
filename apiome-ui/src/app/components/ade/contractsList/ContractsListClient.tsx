'use client';

/**
 * **All contracts** — `/ade/dashboard/contracts/contracts`, the Contracts area's list (SCT-6.3, #7405).
 *
 * Built to `docs/mockups/contract-testing/contracts.html`:
 *
 * * the area's tab row with **Contracts** active, **Import contract files** and **New contract** in
 *   the header (both dialogs deep-linkable: `/new`, `?import=1`);
 * * one table of every contract — selection, contract (name over handle), project, the versions it
 *   is checked against, cases, last run, verdict, owner and labels — with search, project and owner
 *   filters, the verdict chips, a label filter (a row's label sets it) and the **Deleted** chip, all
 *   kept in the address with the page cursor;
 * * a bulk bar while rows are chosen: **Run against…**, **Label**, **Download files**, **Delete**;
 * * the Deleted view, where a contract is restored;
 * * **The same, from anywhere**.
 *
 * States: an empty workspace says how to start (New contract stays the primary); a filter that
 * matches nothing offers **Clear filters**; loading draws skeleton rows; a failed read is one banner
 * with **Try again** and no bulk bar. A role without `contracts:create`, `contracts:edit` and
 * `contracts:delete` sees no header actions, no selection and no bulk bar, and **Restore** is hidden.
 * Anything in the address that cannot be used is said under the toolbar, never dropped.
 */

import * as React from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { FileUp, Plus, ScanSearch, Search, Trash2, X } from 'lucide-react';
import { Alert, Button, CommandBlock, EmptyState, ErrorBanner } from '@/app/components/ui';
import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { useMyPermissions } from '@/app/components/ade/access/useMyPermissions';
import { ContractFromSourceDialog } from '@/app/components/ade/contracts/ContractFromSourceDialog';
import { ContractTestingTabs } from '@/app/components/ade/contractsOverview/ContractTestingTabs';
import { count } from '@lib/contracts-check-payload';
import { CONTRACTS_CRUMBS, CONTRACT_FILTERS, FILTER_LABEL, MAX_SEARCH_LENGTH, type ContractPage } from '@lib/contracts-overview';
import {
  bulkCommand,
  createdNotice,
  isFiltered,
  listRoute,
  type ListDialog,
  type ListQuery,
  type ListRow,
} from '@lib/contracts-list';
import { BulkDialogs, type BulkRequest } from './BulkDialogs';
import { ImportContractsDialog } from './ImportContractsDialog';
import { BulkBar, DeletedTable, LiveTable, canSelect, type BulkAction, type ListAbilities } from './ListTables';
import { NewContractDialog, type NewContractResult } from './NewContractDialog';
import {
  downloadUrl,
  failed,
  fetchList,
  fetchProjects,
  fetchTeams,
  restoreContract,
  type ProjectChoice,
  type TeamChoice,
} from './listApi';

/** A read of the table: its page, or why it failed. */
type Read = { data: ContractPage | null; error: string | null };

/** The review dialog opened after **New contract** with a review source. */
interface ReviewRequest {
  key: number;
  slug: string;
  name: string;
  project: string;
  source: 'examples' | 'har' | 'capture';
}

/**
 * Start the browser's download of each chosen contract's file, one after another.
 *
 * @param slugs - The handles.
 */
function downloadFiles(slugs: readonly string[]): void {
  for (const slug of slugs) {
    const link = document.createElement('a');
    link.href = downloadUrl(slug);
    link.download = `${slug}.contract.yaml`;
    document.body.appendChild(link);
    link.click();
    link.remove();
  }
}

/**
 * The Contracts list.
 *
 * @param props - The address it was opened with (`/new` opens **New contract**).
 * @returns The page.
 */
export default function ContractsListClient({ query, initialProject = '' }: { query: ListQuery; initialProject?: string }) {
  const router = useRouter();
  const permissions = useMyPermissions();
  const ready = permissions.status === 'ready';
  const can: ListAbilities = {
    create: ready && permissions.can('contracts:create'),
    edit: ready && permissions.can('contracts:edit'),
    remove: ready && permissions.can('contracts:delete'),
  };
  const selectable = canSelect(can);
  const { q, project, owner, label, filter, view, cursor } = query;

  const [page, setPage] = React.useState<Read>({ data: null, error: null });
  const [projects, setProjects] = React.useState<ProjectChoice[] | null>(null);
  const [teams, setTeams] = React.useState<TeamChoice[] | string | null>(null);
  const [search, setSearch] = React.useState(q);
  const [selected, setSelected] = React.useState<Set<string>>(new Set());
  const [dialog, setDialog] = React.useState<ListDialog>(query.dialog);
  const [bulk, setBulk] = React.useState<BulkRequest | null>(null);
  const [review, setReview] = React.useState<ReviewRequest | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [restoring, setRestoring] = React.useState<string | null>(null);
  const [restoreError, setRestoreError] = React.useState<string | null>(null);

  const load = React.useCallback(async () => {
    setPage({ data: null, error: null });
    setSelected(new Set());
    const answer = await fetchList({ q, project, owner, label, filter, view, cursor });
    setPage(failed(answer) ? { data: null, error: answer.failure } : { data: answer, error: null });
  }, [q, project, owner, label, filter, view, cursor]);

  React.useEffect(() => {
    void load();
  }, [load]);

  React.useEffect(() => {
    setSearch(q);
  }, [q]);

  React.useEffect(() => {
    let live = true;
    void fetchProjects().then((answer) => live && setProjects(failed(answer) ? [] : answer));
    void fetchTeams().then((answer) => live && setTeams(failed(answer) ? answer.failure : answer));
    return () => {
      live = false;
    };
  }, []);

  const state = { q, project, owner, label, filter, view, cursor: null as string | null };
  const go = (next: Partial<Omit<ListQuery, 'problems' | 'dialog'>>) => router.replace(listRoute({ ...state, ...next }));

  /** Open or close a dialog, keeping the address in step without reloading the page. */
  const showDialog = (next: ListDialog) => {
    setDialog(next);
    window.history.replaceState(null, '', listRoute({ ...state, cursor, dialog: next }));
  };

  const rows = (page.data?.items ?? null) as ListRow[] | null;
  const chosen = (rows ?? []).filter((row) => selected.has(row.slug));
  const filtered = isFiltered(query);
  const deleted = view === 'deleted';

  const onBulk = (action: BulkAction) => {
    if (action === 'download') {
      downloadFiles(chosen.map((row) => row.slug));
      setNotice(`Downloading ${count(chosen.length, 'contract file')}.`);
      return;
    }
    setBulk({ action, rows: chosen });
  };

  const onCreated = ({ created, project: projectSlug, review: source }: NewContractResult) => {
    showDialog(null);
    setNotice(createdNotice(created));
    if (source) {
      setReview({ key: Date.now(), slug: created.contract.slug, name: created.contract.name, project: projectSlug, source });
    }
    void load();
  };

  const restore = async (row: ListRow) => {
    setRestoring(row.id);
    setRestoreError(null);
    const answer = await restoreContract(row.id);
    setRestoring(null);
    if (failed(answer)) setRestoreError(`${row.name}: ${answer.failure}`);
    else {
      setNotice(`Restored ${row.name}.`);
      void load();
    }
  };

  const projectName = (slug: string) => projects?.find((item) => item.slug === slug)?.name ?? slug;
  const teamList = Array.isArray(teams) ? teams : [];

  return (
    <Page>
      <PageHeader
        title="All contracts"
        breadcrumb={[CONTRACTS_CRUMBS[0], CONTRACTS_CRUMBS[1], { label: 'All contracts' }]}
        description="The exchanges each team expects your spec to keep accepting."
        tabs={<ContractTestingTabs active="contracts" />}
        actions={
          can.edit ? (
            <Button variant="outline" onClick={() => showDialog('import')} data-testid="ctc-import">
              <FileUp aria-hidden />
              Import contract files
            </Button>
          ) : undefined
        }
        primaryAction={
          can.create ? (
            <Button onClick={() => showDialog('new')} data-testid="ctc-new">
              <Plus aria-hidden />
              New contract
            </Button>
          ) : undefined
        }
      />
      <PageBody>
        <div className="ctx" data-testid="contracts-list">
          {notice ? (
            <Alert variant="info" role="status" onClose={() => setNotice(null)} data-testid="ctc-notice">
              {notice}
            </Alert>
          ) : null}

          <section className="ctx-table-wrap" aria-label={deleted ? 'Deleted contracts' : 'Contracts'}>
            <div className="ctx-toolbar ctc-toolbar">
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
                  data-testid="ctc-search"
                />
              </form>
              <select
                className="ppub-select ctc-filter"
                aria-label="Project"
                value={project}
                onChange={(event) => go({ project: event.target.value })}
                data-testid="ctc-project"
              >
                <option value="">All projects</option>
                {project && !projects?.some((item) => item.slug === project) ? <option value={project}>{project}</option> : null}
                {(projects ?? []).map((item) => (
                  <option key={item.id} value={item.slug}>
                    {item.name}
                  </option>
                ))}
              </select>
              {deleted ? null : (
                <select
                  className="ppub-select ctc-filter"
                  aria-label="Owner"
                  value={owner}
                  onChange={(event) => go({ owner: event.target.value })}
                  data-testid="ctc-owner"
                >
                  <option value="">Any owner</option>
                  {owner && !teamList.some((team) => team.slug === owner) ? <option value={owner}>{owner}</option> : null}
                  {teamList.map((team) => (
                    <option key={team.id} value={team.slug}>
                      {team.name}
                    </option>
                  ))}
                </select>
              )}
              <div className="ctx-chips" role="group" aria-label="Filter">
                {deleted
                  ? null
                  : CONTRACT_FILTERS.map((chip) => (
                      <button
                        key={chip}
                        type="button"
                        className="ctx-chip"
                        aria-pressed={chip === filter}
                        onClick={() => go({ filter: chip })}
                        data-testid={`ctc-chip-${chip}`}
                      >
                        {FILTER_LABEL[chip]}
                      </button>
                    ))}
                {label && !deleted ? (
                  <button
                    type="button"
                    className="ctx-chip"
                    aria-pressed
                    title="Show every label"
                    onClick={() => go({ label: '' })}
                    data-testid="ctc-chip-label"
                  >
                    label: {label}
                    <X className="ctc-chip__clear" aria-label="Clear the label filter" />
                  </button>
                ) : null}
                <button
                  type="button"
                  className="ctx-chip"
                  aria-pressed={deleted}
                  onClick={() => go({ view: deleted ? 'live' : 'deleted' })}
                  data-testid="ctc-chip-deleted"
                >
                  <Trash2 className="ctc-chip__glyph" aria-hidden />
                  Deleted
                </button>
              </div>
            </div>

            {query.problems.length > 0 ? (
              <ul className="ctx-problems" data-testid="ctc-problems">
                {query.problems.map((problem) => (
                  <li key={problem}>{problem}</li>
                ))}
              </ul>
            ) : null}

            {deleted ? (
              <p className="ctc-view-note" data-testid="ctc-deleted-note">
                Deleted contracts keep their cases, revisions and runs until restored.
              </p>
            ) : null}

            {!deleted && !page.error && selectable && chosen.length > 0 ? (
              <BulkBar count={chosen.length} can={can} onAction={onBulk} onClear={() => setSelected(new Set())} />
            ) : null}

            {restoreError ? (
              <Alert variant="warn" role="alert" onClose={() => setRestoreError(null)} data-testid="ctc-restore-error">
                {restoreError}
              </Alert>
            ) : null}

            {page.error ? (
              <ErrorBanner
                title="Could not load contracts."
                description={page.error}
                onRetry={() => void load()}
                retryLabel="Try again"
                data-testid="ctc-error"
              />
            ) : rows !== null && rows.length === 0 ? (
              <ListEmpty
                deleted={deleted}
                filtered={filtered || cursor !== null}
                canCreate={can.create}
                onNew={() => showDialog('new')}
                onClear={() => router.replace(listRoute({ view }))}
              />
            ) : deleted ? (
              <DeletedTable rows={rows} canRestore={can.remove} restoring={restoring} onRestore={(row) => void restore(row)} />
            ) : (
              <LiveTable
                rows={rows}
                selected={selected}
                onSelected={setSelected}
                selectable={selectable}
                onLabel={(value) => go({ label: value })}
              />
            )}

            {!page.error && rows !== null && rows.length > 0 ? (
              <div className="ctx-table-foot">
                <span className="ppx__meta" data-testid="ctc-count">
                  {count(rows.length, deleted ? 'deleted contract' : 'contract')}
                  {cursor ? ' on this page' : ''}
                  {project ? ` in ${projectName(project)}` : ''}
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

          <SameFromAnywhere slugs={chosen.length ? chosen.map((row) => row.slug) : (rows ?? []).slice(0, 2).map((row) => row.slug)} />
        </div>

        <NewContractDialog
          open={dialog === 'new'}
          initialProject={initialProject || project}
          teams={teams}
          onClose={() => showDialog(null)}
          onCreated={onCreated}
        />
        <ImportContractsDialog
          open={dialog === 'import'}
          canCreate={can.create}
          onClose={() => showDialog(null)}
          onImported={(text) => {
            setNotice(text);
            void load();
          }}
        />
        <BulkDialogs
          request={bulk}
          onClose={() => setBulk(null)}
          onDone={(outcome) => {
            setNotice(outcome.notice);
            if (outcome.changed) void load();
          }}
        />
        {review ? (
          <ContractFromSourceDialog
            key={review.key}
            open
            onOpenChange={(open) => !open && setReview(null)}
            contractSlug={review.slug}
            contractName={review.name}
            projectSlug={review.project}
            initialSource={review.source}
            onSaved={() => {
              setNotice(`Added the cases you kept to ${review.name}.`);
              void load();
            }}
          />
        ) : null}
      </PageBody>
    </Page>
  );
}

/**
 * The table's empty states: an empty workspace, a filter that matches nothing, an empty Deleted view.
 *
 * @param props - Which view, whether a filter narrows it, whether the viewer may create, and what
 *   the actions do.
 * @returns The empty state.
 */
function ListEmpty({
  deleted,
  filtered,
  canCreate,
  onNew,
  onClear,
}: {
  deleted: boolean;
  filtered: boolean;
  canCreate: boolean;
  onNew: () => void;
  onClear: () => void;
}) {
  if (filtered) {
    return (
      <EmptyState
        variant="compact"
        titleAs="h2"
        title="No contract matches these filters."
        description="Clear the filters to see every contract."
        action={
          <Button variant="outline" onClick={onClear} data-testid="ctc-clear">
            Clear filters
          </Button>
        }
        data-testid="ctc-no-match"
      />
    );
  }
  if (deleted) {
    return (
      <EmptyState
        variant="compact"
        titleAs="h2"
        title="No deleted contracts"
        description="A contract you delete waits here, with its cases and runs, until you restore it."
        data-testid="ctc-deleted-empty"
      />
    );
  }
  return (
    <EmptyState
      variant="compact"
      titleAs="h2"
      title="No contracts yet"
      description="Save a case from the Check page, or import contract files."
      action={
        canCreate ? (
          <Button onClick={onNew} data-testid="ctc-empty-new">
            <Plus aria-hidden />
            New contract
          </Button>
        ) : (
          <Button asChild variant="outline" data-testid="ctc-empty-check">
            <Link href={`${CONTRACTS_CRUMBS[1].href}/check`}>
              <ScanSearch aria-hidden />
              Check a payload
            </Link>
          </Button>
        )
      }
      data-testid="ctc-empty"
    />
  );
}

/**
 * **The same, from anywhere**: the list's actions as `apiome contract` commands and REST calls.
 *
 * @param props - The handles the examples name (the chosen contracts, else the first two rows).
 * @returns The command block.
 */
function SameFromAnywhere({ slugs }: { slugs: string[] }) {
  const named = slugs.length ? slugs : ['checkout'];
  return (
    <CommandBlock
      title="The same, from anywhere"
      headingLevel={2}
      data-testid="ctc-cli"
      footnote="Replace {tenant} with your workspace’s handle. The CLI reads it from apiome login."
      surfaces={[
        {
          id: 'apiome',
          label: 'apiome',
          text: [
            'apiome contract list --verdict failed',
            bulkCommand('run', named, '3.1.0'),
            bulkCommand('download', named),
            `${bulkCommand('delete', named.slice(0, 1))}        # apiome contract restore ${named[0]}`,
          ].join('\n'),
        },
        {
          id: 'rest',
          label: 'REST',
          text: [
            'GET    /v1/tenants/{tenant}/contracts?verdict=failed',
            'POST   /v1/tenants/{tenant}/contracts/{slug}/runs',
            'PUT    /v1/tenants/{tenant}/contracts/{slug}/file?dry_run=true',
            'DELETE /v1/tenants/{tenant}/contracts/{slug}',
          ].join('\n'),
        },
      ]}
    />
  );
}
