'use client';

/**
 * One saved contract — `/ade/dashboard/contracts/contracts/[slug]` (SCT-6.4, #7406).
 *
 * Built to `docs/mockups/contract-testing/contract.html`:
 *
 * * the header — **Add a case**, a ⋯ menu (add cases from a source, run against another version,
 *   download, delete) and **Run now** — over a facts line (project, policy, strictness and
 *   reading, owner, revision) and one verdict tile per version the policy covers;
 * * four tabs kept in the address (`?tab=`): **Cases** (the ordered list and the case editor),
 *   **Runs** (the newest runs), **Revisions** (who changed what, with a case diff) and
 *   **Settings** (name, policy, strictness, ignore rules, owner, consumer, delete);
 * * **The same, from anywhere**.
 *
 * Every case write carries the revision the cases were read at. When someone else saved first
 * (REST's 412) nothing is overwritten: a banner names who saved and what was not saved, and
 * **Reload** reads their cases. An open editor keeps what was typed.
 *
 * States: loading draws skeleton tiles and rows; a failed read is one banner with **Try again**; a
 * handle no contract has says so; a deleted project disables **Run now** with the reason; a role
 * without `contracts:edit` sees no switches, drag handles or case menus, without `contracts:create`
 * no **Run now**, and Settings read-only.
 */

import * as React from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Download, FileSearch, GitMerge, History, List, Play, Plus, GitCommitHorizontal, Radio, Settings2, Trash2 } from 'lucide-react';
import { Alert, Badge, Button, CommandBlock, EmptyState, ErrorBanner, Skeleton, Tabs, TabsContent, TabsCount, TabsList, TabsTrigger } from '@/app/components/ui';
import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { useMyPermissions } from '@/app/components/ade/access/useMyPermissions';
import { ContractFromSourceDialog } from '@/app/components/ade/contracts/ContractFromSourceDialog';
import { ContractTestingTabs } from '@/app/components/ade/contractsOverview/ContractTestingTabs';
import { operationsOf, type IgnoreRule, type Mode, type Profile, type SpecOperation } from '@lib/contracts-check';
import { CONTRACTS_LIST_ROUTE } from '@lib/contracts-list';
import { CONTRACTS_CRUMBS } from '@lib/contracts-overview';
import { runRoute } from '@lib/contracts-runs';
import {
  DETAIL_TABS,
  TAB_LABEL,
  addedCaseName,
  boundVersion,
  caseRows,
  conflictText,
  contractFacts,
  contractRoute,
  detailCommandSurfaces,
  duplicateOf,
  projectDeleted,
  revisionName,
  runBlocker,
  runTally,
  runVerdict,
  staleRunNote,
  statusTiles,
  verdictHeading,
  type CaseAdvice,
  type Conflict,
  type ContractDetail,
  type ContractStatus,
  type DetailQuery,
  type DetailTab,
  type RunCases,
  type RunRow,
} from '@lib/contracts-detail';
import { CaseEditor, type CaseSaveRequest } from './CaseEditor';
import { CasesTab } from './CasesTab';
import { DeleteDialog, RunAgainstDialog, RunLiveDialog, type DeleteRequest } from './DetailDialogs';
import { RevisionsTab, RunsTab } from './HistoryTabs';
import { SettingsTab } from './SettingsTab';
import {
  addCase,
  deleteContract,
  downloadUrl,
  failed,
  fetchCases,
  fetchContract,
  fetchLiveTargets,
  fetchRevisions,
  fetchRun,
  fetchSpecDocument,
  fetchStatus,
  fetchVersions,
  isConflict,
  removeCase,
  reorder,
  saveCase,
  startRun,
  type CallFailure,
  type CaseWritten,
  type CasesRead,
  type VersionChoice,
} from './detailApi';
import { couldNotConnect, runLiveMark, type LiveOption, type LiveTarget } from '@lib/contracts-live';

/** How often a run that is still checking is read again. */
export const RUN_POLL_MS = 2000;

/** How a case write's answer joins the cases the page holds. */
type Merge = 'merge' | 'append' | 'replace';

/** The open case editor. */
interface Editing {
  /** A fresh key per open, so the editor starts from the case as stored. */
  key: number;
  /** The case, or `null` for a new one. */
  id: string | null;
  pickOperation: boolean;
}

const TAB_ICON: Record<DetailTab, React.ComponentType<{ 'aria-hidden'?: boolean; className?: string }>> = {
  cases: List,
  runs: History,
  revisions: GitCommitHorizontal,
  settings: Settings2,
};

/**
 * A contract's page.
 *
 * @param props - The contract's handle and the address it was opened with.
 * @returns The page.
 */
export default function ContractDetailClient({ slug, query }: { slug: string; query: DetailQuery }) {
  const router = useRouter();
  const permissions = useMyPermissions();
  const ready = permissions.status === 'ready';
  const canEdit = ready && permissions.can('contracts:edit');
  const canRun = ready && permissions.can('contracts:create');
  const canDelete = ready && permissions.can('contracts:delete');

  const [contract, setContract] = React.useState<ContractDetail | null>(null);
  const [loadError, setLoadError] = React.useState<CallFailure | null>(null);
  const [cases, setCases] = React.useState<CasesRead | null>(null);
  const [casesError, setCasesError] = React.useState<string | null>(null);
  const [status, setStatus] = React.useState<ContractStatus | null>(null);
  const [run, setRun] = React.useState<RunCases | null>(null);
  const [advice, setAdvice] = React.useState<Map<string, CaseAdvice>>(new Map());
  const [tab, setTab] = React.useState<DetailTab>(query.tab);
  const [history, setHistory] = React.useState(0);
  const [revisionShown, setRevisionShown] = React.useState<number | null>(null);

  const [editing, setEditing] = React.useState<Editing | null>(null);
  const [saving, setSaving] = React.useState(false);
  const [editorError, setEditorError] = React.useState<string | null>(null);
  const [busyCase, setBusyCase] = React.useState<string | null>(null);
  const [conflict, setConflict] = React.useState<Conflict | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  /** The run the notice is about, so it links to the run's page (SCT-6.5). */
  const [noticeRun, setNoticeRun] = React.useState<number | null>(null);
  /** Say something that is not about a run. */
  const say = (text: string) => {
    setNoticeRun(null);
    setNotice(text);
  };
  const [problem, setProblem] = React.useState<string | null>(null);
  const [running, setRunning] = React.useState<RunRow | 'starting' | null>(null);
  const [runDialog, setRunDialog] = React.useState(false);
  const [liveDialog, setLiveDialog] = React.useState(false);
  const [liveTargets, setLiveTargets] = React.useState<LiveTarget[] | null | { failure: string }>(null);
  const [liveError, setLiveError] = React.useState<string | null>(null);
  const [sourceDialog, setSourceDialog] = React.useState<number | null>(null);
  const [deleting, setDeleting] = React.useState<DeleteRequest | null>(null);
  const [deleteBusy, setDeleteBusy] = React.useState(false);
  const [deleteError, setDeleteError] = React.useState<string | null>(null);
  const [versions, setVersions] = React.useState<VersionChoice[]>([]);
  const [operations, setOperations] = React.useState<SpecOperation[] | null>(null);
  /** The version the policy names, whose schemas a schema case picks from; `''` until it is read. */
  const [bound, setBound] = React.useState('');
  const specAsked = React.useRef(false);
  const alive = React.useRef(true);

  React.useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const load = React.useCallback(async () => {
    setLoadError(null);
    setCasesError(null);
    const [read, list, verdicts] = await Promise.all([fetchContract(slug), fetchCases(slug), fetchStatus(slug)]);
    if (!alive.current) return;
    if (failed(read)) {
      setContract(null);
      setLoadError(read);
      return;
    }
    setContract(read);
    if (failed(list)) setCasesError(list.failure);
    else setCases(list);
    setStatus(failed(verdicts) ? { verdict: 'never-run', targets: [] } : verdicts);
    setAdvice(new Map());
    setConflict(null);
    setHistory((value) => value + 1);
    const newest = read.latest_run ? await fetchRun(slug, read.latest_run.number) : null;
    if (alive.current) setRun(newest && !failed(newest) ? newest : null);
  }, [slug]);

  React.useEffect(() => {
    void load();
  }, [load]);

  /** The bound version's operations and the project's versions, read the first time they are needed. */
  const loadSpec = React.useCallback(async () => {
    const projectId = contract?.project?.id;
    if (specAsked.current || !contract || !projectId || projectDeleted(contract)) return;
    specAsked.current = true;
    const found = await fetchVersions(projectId);
    if (failed(found) || !alive.current) return;
    setVersions(found);
    const named = boundVersion(contract.version_policy, found);
    if (!named) return;
    setBound(named.label);
    const document = await fetchSpecDocument(projectId, named.id);
    if (!failed(document) && alive.current) setOperations(operationsOf(document));
  }, [contract]);

  const showTab = (next: DetailTab) => {
    setTab(next);
    window.history.replaceState(null, '', contractRoute(slug, next));
  };

  const items = cases?.items ?? null;
  const rows = React.useMemo(() => (items ? caseRows(items, run, advice) : null), [items, run, advice]);
  const nameOf = (id: string) => items?.find((item) => item.id === id)?.name ?? 'the case';

  /** Join a case write's answer to what the page holds. */
  const applyWritten = (written: CaseWritten, merge: Merge) => {
    setContract(written.contract);
    setCases((current) => {
      const before = current?.items ?? [];
      const next =
        merge === 'replace'
          ? written.cases
          : merge === 'append'
            ? [...before, ...written.cases]
            : before.map((item) => written.cases.find((changed) => changed.id === item.id) ?? item);
      return { items: next, revision: written.contract.revision };
    });
    if (written.advice.length) {
      setAdvice(new Map(written.advice.flatMap((entry) => (entry.id ? [[entry.id, entry] as [string, CaseAdvice]] : []))));
    }
    setConflict(null);
    setHistory((value) => value + 1);
  };

  /** Say who saved in between, and what of the viewer's was not saved. */
  const raiseConflict = async (what: string) => {
    const newest = await fetchRevisions(slug, 1);
    const head = failed(newest) ? null : (newest.items[0] ?? null);
    setConflict({ what, by: head?.author_label ?? null, revision: head?.number ?? null });
  };

  /** Run one case write against the revision the cases were read at. */
  const write = async (
    what: string,
    caseId: string | null,
    call: (hash: string | null) => Promise<CaseWritten | CallFailure>,
    merge: Merge,
  ): Promise<CaseWritten | CallFailure> => {
    setBusyCase(caseId);
    setProblem(null);
    const answer = await call(cases?.revision.content_hash ?? null);
    setBusyCase(null);
    if (failed(answer)) {
      if (isConflict(answer)) await raiseConflict(what);
      return answer;
    }
    applyWritten(answer, merge);
    return answer;
  };

  /** A table action: its failure is said above the tabs. */
  const act = async (what: string, caseId: string | null, call: (hash: string | null) => Promise<CaseWritten | CallFailure>, merge: Merge, done?: string) => {
    const answer = await write(what, caseId, call, merge);
    if (failed(answer)) {
      if (!isConflict(answer)) setProblem(answer.failure);
      return false;
    }
    if (done) say(done);
    return true;
  };

  const toggle = (id: string, enabled: boolean) => {
    const name = nameOf(id);
    void act(`Your change to “${name}”`, id, (hash) => saveCase(slug, id, { enabled }, hash, `${enabled ? 'Enabled' : 'Disabled'} “${name}”`), 'merge');
  };

  const duplicate = async (id: string) => {
    const item = items?.find((candidate) => candidate.id === id);
    if (!item || !items) return;
    const copy = duplicateOf(item, items.map((candidate) => candidate.name));
    const added = await act(
      `Your copy of “${item.name}”`,
      id,
      (hash) => addCase(slug, copy, hash, `Duplicated “${item.name}”`),
      'append',
      `Added “${addedCaseName(copy)}” at the end.`,
    );
    if (added) setEditing(null);
  };

  const saveOrder = (order: string[], movedId: string) => {
    const name = nameOf(movedId);
    void act(`Your move of “${name}”`, movedId, (hash) => reorder(slug, order, hash, `Moved “${name}”`), 'replace');
  };

  const saveEditor = async (request: CaseSaveRequest) => {
    setSaving(true);
    setEditorError(null);
    const answer =
      request.kind === 'new'
        ? await write(`Your new case “${request.name}”`, null, (hash) => addCase(slug, request.body, hash, `Added “${request.name}”`), 'append')
        : await write(
            `Your change to “${request.name}”`,
            request.id,
            (hash) => saveCase(slug, request.id, request.changes, hash, `Edited “${request.name}”`),
            'merge',
          );
    setSaving(false);
    if (failed(answer)) {
      setEditorError(isConflict(answer) ? 'Not saved: someone else saved this contract first. Close this, reload, then apply your change again.' : answer.failure);
      return;
    }
    setEditing(null);
    say(`Saved “${request.name}” as revision ${revisionName(answer.contract.revision.number)}.`);
  };

  const confirmDelete = async (request: DeleteRequest) => {
    setDeleteBusy(true);
    setDeleteError(null);
    if (request.kind === 'contract') {
      const answer = await deleteContract(slug);
      setDeleteBusy(false);
      if (failed(answer)) setDeleteError(answer.failure);
      else router.push(CONTRACTS_LIST_ROUTE);
      return;
    }
    const id = request.id as string;
    const answer = await write(`Your delete of “${request.name}”`, id, (hash) => removeCase(slug, id, hash, `Deleted “${request.name}”`), 'replace');
    setDeleteBusy(false);
    if (failed(answer) && !isConflict(answer)) {
      setDeleteError(answer.failure);
      return;
    }
    setDeleting(null);
    if (!failed(answer)) say(`Deleted “${request.name}”.`);
  };

  /** Open **Run live…** and read the targets it offers. */
  const openLive = async () => {
    setLiveError(null);
    setLiveTargets(null);
    setLiveDialog(true);
    const answer = await fetchLiveTargets();
    if (alive.current) setLiveTargets(failed(answer) ? { failure: answer.failure } : answer);
  };

  /** Start a run — live when a target is given —, follow it while it checks, then read the page again. */
  const runNow = async (version = '', live: LiveOption | null = null) => {
    setRunning('starting');
    setProblem(null);
    setLiveError(null);
    const started = await startRun(slug, version, live);
    if (failed(started)) {
      setRunning(null);
      setRunDialog(false);
      // A refused live run (no such target, production, a credential) is said in the dialog, to try again.
      if (live) setLiveError(started.failure);
      else setProblem(started.failure);
      return;
    }
    setRunDialog(false);
    setLiveDialog(false);
    let current = started;
    setRunning(current);
    while (current.state === 'running' && alive.current) {
      await new Promise((resolve) => setTimeout(resolve, RUN_POLL_MS));
      const next = await fetchRun(slug, current.number);
      if (failed(next)) break;
      current = next.run;
      if (alive.current) setRunning(current);
    }
    if (!alive.current) return;
    setRunning(null);
    const mark = runLiveMark(current);
    setNotice(
      current.state === 'running'
        ? `Run #${current.number} is still checking.`
        : couldNotConnect(current)
          ? `Run #${current.number} could not connect to its target, so no case was checked.`
          : `${mark ? `${mark} — run` : 'Run'} #${current.number}${current.version_label ? ` on ${current.version_label}` : ''}: ${runVerdict(current).label} — ${runTally(current)}.`,
    );
    setNoticeRun(current.number);
    await load();
  };

  const download = () => {
    const link = document.createElement('a');
    link.href = downloadUrl(slug);
    link.download = `${slug}.contract.yaml`;
    document.body.appendChild(link);
    link.click();
    link.remove();
  };

  const openEditor = (id: string | null, pickOperation = false) => {
    setEditorError(null);
    setEditing({ key: Date.now(), id, pickOperation });
    void loadSpec();
  };

  const openSourceDialog = () => {
    setSourceDialog(Date.now());
    void loadSpec();
  };

  const crumbs = [CONTRACTS_CRUMBS[0], CONTRACTS_CRUMBS[1], { label: 'All contracts', href: CONTRACTS_LIST_ROUTE }];

  if (!contract) {
    const missing = loadError?.status === 404;
    return (
      <Page>
        <PageHeader
          title={missing ? 'Contract not found' : 'Contract'}
          breadcrumb={[...crumbs, { label: slug }]}
          tabs={<ContractTestingTabs active="contracts" />}
        />
        <PageBody>
          <div className="ctx" data-testid="contract-detail">
            {missing ? (
              <EmptyState
                variant="compact"
                titleAs="h2"
                title={`No contract has the handle ${slug}.`}
                description="It may have been deleted: a deleted contract waits in the Deleted view of All contracts."
                action={
                  <Button asChild variant="outline" data-testid="ctd-back">
                    <Link href={CONTRACTS_LIST_ROUTE}>All contracts</Link>
                  </Button>
                }
                data-testid="ctd-missing"
              />
            ) : loadError ? (
              <ErrorBanner
                title="Could not load the contract."
                description={loadError.failure}
                onRetry={() => void load()}
                retryLabel="Try again"
                data-testid="ctd-error"
              />
            ) : (
              <div className="ctd-tiles" role="status" aria-label="Loading the contract" data-testid="ctd-loading">
                {[0, 1, 2].map((tile) => (
                  <Skeleton key={tile} className="ctd-tile__skeleton" />
                ))}
              </div>
            )}
          </div>
        </PageBody>
      </Page>
    );
  }

  const blocker = runBlocker(contract, items);
  const isRunning = running !== null;
  const tiles = statusTiles(status);
  const boundLabel = run?.run.version_label ?? null;
  const editingItem = editing?.id ? (items?.find((item) => item.id === editing.id) ?? null) : null;
  const editingRow = editing?.id ? (rows?.find((row) => row.item.id === editing.id) ?? null) : null;
  const total = items?.length ?? 0;
  const editorSubtitle = editingRow
    ? `Case ${(items?.indexOf(editingRow.item) ?? 0) + 1} of ${total} · last verdict${boundLabel ? ` on ${boundLabel}` : ''}: ${editingRow.verdict.label}`
    : `Case ${total + 1} of ${total + 1} · added at the end`;
  const conflictWords = conflict ? conflictText(conflict) : null;

  return (
    <Page>
      <PageHeader
        title={contract.name}
        breadcrumb={[...crumbs, { label: contract.name }]}
        description={contract.description ?? undefined}
        tabs={<ContractTestingTabs active="contracts" />}
        actions={
          canEdit ? (
            <Button variant="outline" onClick={() => openEditor(null)} data-testid="ctd-add">
              <Plus aria-hidden />
              Add a case
            </Button>
          ) : undefined
        }
        overflow={{
          items: [
            ...(canEdit
              ? [{ id: 'from-source', label: 'Add cases from a source…', icon: FileSearch, onSelect: openSourceDialog }]
              : []),
            ...(canRun
              ? [
                  {
                    id: 'run-against',
                    label: 'Run against another version…',
                    icon: Play,
                    disabledReason: blocker ?? (isRunning ? 'A run is in progress.' : undefined),
                    onSelect: () => {
                      void loadSpec();
                      setRunDialog(true);
                    },
                  },
                  {
                    id: 'run-live',
                    label: 'Run live…',
                    icon: Radio,
                    disabledReason: blocker ?? (isRunning ? 'A run is in progress.' : undefined),
                    onSelect: () => void openLive(),
                  },
                ]
              : []),
            { id: 'download', label: 'Download as a file', icon: Download, onSelect: download },
            ...(canDelete
              ? [
                  {
                    id: 'delete',
                    label: 'Delete contract',
                    icon: Trash2,
                    separatorBefore: true,
                    onSelect: () => {
                      setDeleteError(null);
                      setDeleting({ kind: 'contract', name: contract.name });
                    },
                  },
                ]
              : []),
          ],
        }}
        primaryAction={
          canRun ? (
            <Button
              disabled={blocker !== null || isRunning}
              title={blocker ?? undefined}
              aria-describedby={blocker ? 'ctd-run-blocker' : undefined}
              onClick={() => void runNow()}
              data-testid="ctd-run"
            >
              <Play aria-hidden />
              {running === 'starting' ? 'Starting…' : running ? runTally(running) : 'Run now'}
            </Button>
          ) : undefined
        }
      />
      <PageBody>
        <div className="ctx" data-testid="contract-detail">
          <p className="ctd-facts" data-testid="ctd-facts">
            {contractFacts(contract).map((fact) => (
              <span key={fact.id} className="ctd-fact" data-testid={`ctd-fact-${fact.id}`}>
                {fact.label}
                {fact.value ? <b> {fact.value}</b> : null}
              </span>
            ))}
            {contract.revision.number && contract.updated_by_label ? (
              <span className="ctd-fact">last saved by {contract.updated_by_label}</span>
            ) : null}
          </p>

          {status === null ? (
            <div className="ctd-tiles" role="status" aria-label="Loading the verdicts" data-testid="ctd-tiles-loading">
              {[0, 1, 2].map((tile) => (
                <Skeleton key={tile} className="ctd-tile__skeleton" />
              ))}
            </div>
          ) : tiles.length > 0 ? (
            <section className="ctd-tiles" aria-label="Latest verdict per version" data-testid="ctd-tiles">
              {tiles.map((tile) => (
                <div key={tile.key} className="ctd-tile" data-testid={`ctd-tile-${tile.title}`}>
                  <div className="ctd-tile__head">
                    <span className="ppub-caps">{tile.title}</span>
                    <Badge status={tile.badge.status} dot>
                      {tile.badge.label}
                    </Badge>
                  </div>
                  <span className="ctd-tile__detail">
                    {tile.detail}
                    {tile.run !== null ? (
                      <>
                        {' · '}
                        <Link className="ctk-link" href={runRoute(slug, tile.run)} data-testid={`ctd-tile-run-${tile.run}`}>
                          Run #{tile.run}
                        </Link>
                      </>
                    ) : null}
                  </span>
                </div>
              ))}
            </section>
          ) : (
            <p className="ctd-never" data-testid="ctd-never-run">
              This contract has not run yet.{blocker ? ` ${blocker}` : canRun ? ' Run now checks every enabled case.' : ''}
            </p>
          )}
          {blocker && !projectDeleted(contract) ? (
            <span className="sr-only" id="ctd-run-blocker">
              {blocker}
            </span>
          ) : null}

          {projectDeleted(contract) ? (
            <Alert variant="danger" role="alert" data-testid="ctd-project-deleted">
              <span id="ctd-run-blocker">{blocker}</span>
            </Alert>
          ) : null}

          {conflictWords ? (
            <Alert
              variant="warn"
              role="alert"
              icon={<GitMerge className="mt-px size-4 shrink-0" aria-hidden />}
              actions={
                <>
                  {conflict?.revision ? (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => {
                        setRevisionShown(conflict.revision);
                        showTab('revisions');
                      }}
                      data-testid="ctd-conflict-show"
                    >
                      Show their change
                    </Button>
                  ) : null}
                  <Button size="sm" variant="outline" onClick={() => void load()} data-testid="ctd-conflict-reload">
                    Reload
                  </Button>
                </>
              }
              data-testid="ctd-conflict"
            >
              <b>{conflictWords.title}</b> {conflictWords.body}
            </Alert>
          ) : null}

          {problem ? (
            <Alert variant="warn" role="alert" onClose={() => setProblem(null)} data-testid="ctd-problem">
              {problem}
            </Alert>
          ) : null}

          {notice ? (
            <Alert
              variant="info"
              role="status"
              onClose={() => {
                setNotice(null);
                setNoticeRun(null);
              }}
              data-testid="ctd-notice"
            >
              {notice}
              {noticeRun !== null ? (
                <>
                  {' '}
                  <Link className="ctk-link" href={runRoute(slug, noticeRun)} data-testid="ctd-notice-run">
                    Open run #{noticeRun}
                  </Link>
                </>
              ) : null}
            </Alert>
          ) : null}

          {query.problems.length > 0 ? (
            <ul className="ctx-problems" data-testid="ctd-problems">
              {query.problems.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          ) : null}

          <Tabs value={tab} onValueChange={(value) => showTab(value as DetailTab)}>
            <TabsList aria-label="This contract">
              {DETAIL_TABS.map((id) => {
                const Icon = TAB_ICON[id];
                return (
                  <TabsTrigger key={id} value={id} data-testid={`ctd-tab-${id}`}>
                    <Icon aria-hidden className="ctx-tab__glyph" />
                    {TAB_LABEL[id]}
                    {id === 'cases' && items ? <TabsCount>{items.length}</TabsCount> : null}
                  </TabsTrigger>
                );
              })}
            </TabsList>
            <TabsContent value="cases">
              {casesError ? (
                <ErrorBanner
                  title="Could not load the cases."
                  description={casesError}
                  onRetry={() => void load()}
                  retryLabel="Try again"
                  data-testid="ctd-cases-error"
                />
              ) : (
                <CasesTab
                  rows={rows}
                  verdictHeading={verdictHeading(run)}
                  staleNote={staleRunNote(run, contract.revision.number)}
                  boundVersion={boundLabel}
                  canEdit={canEdit}
                  busyCase={busyCase}
                  onOpen={openEditor}
                  onAdd={() => openEditor(null)}
                  onToggle={toggle}
                  onDuplicate={(id) => void duplicate(id)}
                  onDelete={(id) => {
                    setDeleteError(null);
                    setDeleting({ kind: 'case', id, name: nameOf(id) });
                  }}
                  onReorder={saveOrder}
                />
              )}
            </TabsContent>
            <TabsContent value="runs">
              <RunsTab slug={slug} version={history} />
            </TabsContent>
            <TabsContent value="revisions">
              <RevisionsTab slug={slug} version={history} initial={revisionShown} />
            </TabsContent>
            <TabsContent value="settings">
              <SettingsTab
                contract={contract}
                canEdit={canEdit}
                canDelete={canDelete}
                onSaved={(saved) => {
                  setContract(saved);
                  // The policy or the project may name another version now: read the verdicts again.
                  void load();
                }}
                onDelete={() => {
                  setDeleteError(null);
                  setDeleting({ kind: 'contract', name: contract.name });
                }}
              />
            </TabsContent>
          </Tabs>

          <CommandBlock
            title="The same, from anywhere"
            headingLevel={2}
            data-testid="ctd-cli"
            footnote="Replace {tenant} with your workspace’s handle. The CLI reads it from apiome login."
            surfaces={detailCommandSurfaces(slug, boundLabel ?? '')}
          />
        </div>

        {editing && (editing.id === null || editingItem) ? (
          <CaseEditor
            key={editing.key}
            open
            onClose={() => setEditing(null)}
            item={editingItem}
            subtitle={editorSubtitle}
            operations={operations}
            target={{
              project: projectDeleted(contract) ? '' : (contract.project?.slug ?? contract.project?.id ?? ''),
              version: bound,
              profile: contract.profile as Profile,
              mode: contract.mode as Mode,
              // The rules as the contract stores them: what a run ignores, the editor's check ignores.
              ignore: contract.ignore as IgnoreRule[],
            }}
            canEdit={canEdit}
            pickOperation={editing.pickOperation}
            saving={saving}
            error={editorError}
            onSave={(request) => void saveEditor(request)}
            onDuplicate={(id) => void duplicate(id)}
          />
        ) : null}
        <RunLiveDialog
          open={liveDialog}
          slug={slug}
          targets={liveTargets}
          busy={running === 'starting'}
          error={liveError}
          onClose={() => setLiveDialog(false)}
          onRun={(live) => void runNow('', live)}
        />
        <RunAgainstDialog
          open={runDialog}
          slug={slug}
          versions={versions.map((version) => version.label)}
          busy={running === 'starting'}
          onClose={() => setRunDialog(false)}
          onRun={(version) => void runNow(version)}
        />
        <DeleteDialog
          request={deleting}
          slug={slug}
          busy={deleteBusy}
          error={deleteError}
          onClose={() => setDeleting(null)}
          onConfirm={(request) => void confirmDelete(request)}
        />
        {sourceDialog !== null && contract.project?.slug ? (
          <ContractFromSourceDialog
            key={sourceDialog}
            open
            onOpenChange={(open) => !open && setSourceDialog(null)}
            contractSlug={slug}
            contractName={contract.name}
            projectSlug={contract.project.slug}
            versionLabel={bound || undefined}
            onSaved={() => {
              say(`Added the cases you kept to ${contract.name}.`);
              void load();
            }}
          />
        ) : null}
      </PageBody>
    </Page>
  );
}
