'use client';

/**
 * **Check a payload** — `/ade/dashboard/contracts/check` (SCT-6.2, #7404): the Contracts area's
 * headline. A user with a payload gets an answer in the browser without saving anything.
 *
 * Built to `docs/mockups/contract-testing/check.html`:
 *
 * 1. **Against** — the project, the version (drafts included) and, optionally, the operation
 *    (*Detect from the request* by default);
 * 2. **Your payload** — *Request and response* (a structured form), *Paste* (raw HTTP, curl,
 *    exchange JSON or event messages, detected) or *Upload* (a HAR capture, exchange files or
 *    event messages, listed and chosen), with the strictness and how the response is read. An
 *    event message (SCT-8.1) is checked against the version's AsyncAPI channels, not an operation;
 * 3. **Result** — the verdict, the resolved operation and the findings grouped by part, each with
 *    the spec fragment beside what was sent; body findings are also marked in the body editor.
 *
 * Beside them: **The same, from anywhere** (the `apiome contract check` command, a curl of the REST
 * call and the GitHub Action step, built from the page's state) and **Keep this check** (save the
 * checked exchange as a case of a contract).
 *
 * **What is kept where.** Project, version, operation, strictness, reading and the payload tab live
 * in the address. Payloads live in this component's state only: they are sent to the check call
 * (`POST /api/contracts/check`) and nowhere else — not the address, not browser storage, not the
 * command block. One exception comes *in*: **Check against the spec** on a mock response leaves its
 * exchange in the tab's session storage; `?from=` names it, and this page takes it, deletes it and
 * drops `from` from the address (SCT-6.7, #7409, `@lib/contracts-handoff`).
 *
 * The address may name the project and version by id (other screens know only those); the page swaps
 * in the handle and the label. It may also name a Catalog item, which is then offered beside the
 * projects and checked as `catalog/…`.
 *
 * A disabled action says why (`title`, and a line beside it). A role without `contracts:edit` does
 * not see **Save as a contract case**; checking needs no write permission.
 */

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { ArrowLeftRight, BookmarkPlus, ClipboardPaste, FileUp, ScanSearch } from 'lucide-react';
import {
  Alert,
  Button,
  CommandBlock,
  ErrorBanner,
  Segmented,
  SegmentedItem,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from '@/app/components/ui';
import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { useMyPermissions } from '@/app/components/ade/access/useMyPermissions';
import {
  MODES,
  MODE_HINT,
  PROFILES,
  SOURCE_LABEL,
  SOURCE_TABS,
  bodyMarkers,
  caseOf,
  checkBody,
  checkCommandSurfaces,
  checkRoute,
  commandFile,
  defaultCaseName,
  operationHint,
  operationProblem,
  operationsOf,
  type CheckQuery,
  type CheckReport,
  type IgnoreRule,
  type Mode,
  type OperationRef,
  type Profile,
  type SourceTab,
} from '@lib/contracts-check';
import {
  EMPTY_FORM,
  MAX_EXCHANGES,
  buildExchange,
  count,
  formHasPayload,
  isObject,
  readPaste,
  readUpload,
  uploadPayload,
  withOperation,
  type CheckPayload,
  type ExchangeForm,
  type Json,
  type OperationHint,
  type Upload,
  type UploadedFile,
} from '@lib/contracts-check-payload';
import { exchangeForm } from '@lib/contracts-detail';
import { takeExchange } from '@lib/contracts-handoff';
import { CONTRACTS_CRUMBS } from '@lib/contracts-overview';
import { ContractTestingTabs } from '../contractsOverview/ContractTestingTabs';
import { failed as settingsFailed, fetchSettings } from '../contractsSettings/settingsApi';
import { IgnoreDialog, SaveCaseDialog, type IgnoreRequest, type SaveRequest } from './CheckDialogs';
import { AgainstCard, FormSource, PasteSource, UploadSource } from './PayloadPanels';
import { ResultCard, firstToShow, type ResultState } from './ResultCard';
import { failed, fetchProjects, fetchSpecDocument, fetchVersions, runCheck, type ProjectChoice, type VersionChoice } from './checkApi';

/** The permission saving a case needs. */
const SAVE_PERMISSION = 'contracts:edit';

/** The glyph of each payload tab, matching the mockup's lucide names. */
const SOURCE_ICON: Record<SourceTab, React.ComponentType<{ className?: string; 'aria-hidden'?: boolean }>> = {
  form: ArrowLeftRight,
  paste: ClipboardPaste,
  upload: FileUp,
};

/** What the last check was made of, so its result can be read against it. */
interface Sent {
  /** The exchanges sent, by the report's index; `null` when raw text was sent. */
  exchanges: Json[] | null;
  /** The form as it was checked (body marks stay only while the body is unchanged). */
  form: ExchangeForm | null;
}

/** What the current state would check, or why it cannot. */
interface Draft {
  payload: CheckPayload | null;
  /** How many exchanges it holds, as far as the page can tell. */
  exchanges: number;
  /** Why it cannot be checked, or `null`. */
  reason: string | null;
}

/**
 * The page.
 *
 * @param props - The address it was opened with.
 * @returns The page.
 */
export default function ContractsCheckClient({ query }: { query: CheckQuery }) {
  const router = useRouter();
  const permissions = useMyPermissions();
  const canSave = permissions.status === 'ready' && permissions.can(SAVE_PERMISSION);

  // --- what the address keeps ---
  const [project, setProject] = React.useState(query.project);
  const [version, setVersion] = React.useState(query.version);
  const [operation, setOperation] = React.useState(query.operation);
  const [profile, setProfile] = React.useState<Profile>(query.profile);
  const [mode, setMode] = React.useState<Mode>(query.mode);
  const [source, setSource] = React.useState<SourceTab>(query.source);
  const [notices, setNotices] = React.useState<string[]>(query.problems);

  // The workspace's defaults (Contracts settings, SCT-6.8) fill the strictness and reading the address
  // leaves out; an address that names them keeps them.
  React.useEffect(() => {
    const named = new URLSearchParams(window.location.search);
    if (named.has('profile') && named.has('mode')) return undefined;
    let live = true;
    void fetchSettings().then((answer) => {
      if (!live || settingsFailed(answer)) return;
      if (!named.has('profile')) setProfile(answer.default_profile);
      if (!named.has('mode')) setMode(answer.default_mode);
    });
    return () => {
      live = false;
    };
  }, []);

  const address = checkRoute({ project, version, operation, profile, mode, source });
  const lastAddress = React.useRef(checkRoute({ ...query, from: undefined }));
  React.useEffect(() => {
    if (address === lastAddress.current) return;
    lastAddress.current = address;
    router.replace(address);
  }, [address, router]);

  // --- what the page keeps to itself: the payloads ---
  const [form, setForm] = React.useState<ExchangeForm>(EMPTY_FORM);
  const [pasteText, setPasteText] = React.useState('');
  const [upload, setUpload] = React.useState<Upload | null>(null);
  const [uploadProblem, setUploadProblem] = React.useState<string | null>(null);
  const [selected, setSelected] = React.useState<ReadonlySet<number>>(new Set());
  const [ignore, setIgnore] = React.useState<IgnoreRule[]>([]);

  // --- reads ---
  const [projects, setProjects] = React.useState<ProjectChoice[] | null>(null);
  const [projectsError, setProjectsError] = React.useState<string | null>(null);
  const [versions, setVersions] = React.useState<VersionChoice[] | null>(null);
  const [document, setDocument] = React.useState<Json | null>(null);
  const [operationsNote, setOperationsNote] = React.useState<string | null>(null);

  // --- the check ---
  const [result, setResult] = React.useState<ResultState>({ phase: 'idle' });
  const [shown, setShown] = React.useState(0);
  const [sent, setSent] = React.useState<Sent>({ exchanges: null, form: null });
  const [ignoreRequest, setIgnoreRequest] = React.useState<IgnoreRequest | null>(null);
  const [saveRequest, setSaveRequest] = React.useState<SaveRequest | null>(null);
  const [saved, setSaved] = React.useState<string | null>(null);
  const run = React.useRef(0);

  const note = React.useCallback((message: string) => setNotices((before) => (before.includes(message) ? before : [...before, message])), []);

  // The exchange another page handed over. Taken once: the ref outlives React's double effect run.
  const taken = React.useRef(false);
  React.useEffect(() => {
    if (!query.from || taken.current) return;
    taken.current = true;
    router.replace(lastAddress.current);
    const text = takeExchange(query.from);
    if (text === null) {
      note('The exchange that was to be filled in is no longer here. Open the check again from where you were.');
      return;
    }
    let parsed: unknown = null;
    try {
      parsed = JSON.parse(text);
    } catch {
      // Shown as it is on the Paste tab, which says what is wrong with it.
    }
    const filled = exchangeForm(isObject(parsed) ? parsed : null);
    if (filled) {
      setForm(filled);
      setSource('form');
    } else {
      setPasteText(text);
      setSource('paste');
    }
  }, [query.from, router, note]);

  const asked = query.project;
  const loadProjects = React.useCallback(async () => {
    setProjectsError(null);
    const answer = await fetchProjects();
    if (failed(answer)) {
      setProjectsError(answer.failure);
      return;
    }
    const named = (item: ProjectChoice) => item.slug === asked || item.id === asked;
    if (asked && !answer.some(named)) {
      // A Catalog item is not in the project list; it is offered only when the address names it.
      const all = await fetchProjects(true);
      const item = failed(all) ? undefined : all.find(named);
      if (item) answer.push(item);
    }
    setProjects(answer);
  }, [asked]);
  React.useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  const chosenProject = projects?.find((item) => item.slug === project) ?? null;
  const chosenVersion = versions?.find((item) => item.label === version) ?? null;
  const projectId = chosenProject?.id ?? null;
  const catalog = chosenProject?.catalog === true;
  const versionId = chosenVersion?.id ?? null;

  // A project in the address that the workspace does not have is said, not silently dropped.
  React.useEffect(() => {
    if (projects === null || !project || chosenProject) return;
    const byId = projects.find((item) => item.id === project);
    if (byId) {
      setProject(byId.slug);
      return;
    }
    note(`There is no project called “${project}” in this workspace.`);
    setProject('');
    setVersion('');
  }, [projects, project, chosenProject, note]);

  React.useEffect(() => {
    setVersions(null);
    if (!projectId) return undefined;
    let live = true;
    void fetchVersions(projectId).then((answer) => {
      if (!live) return;
      if (failed(answer)) {
        note(`The versions could not be read: ${answer.failure}`);
        setVersions([]);
      } else setVersions(answer);
    });
    return () => {
      live = false;
    };
  }, [projectId, note]);

  // The first version is chosen for a project that names none; an unknown one is said.
  React.useEffect(() => {
    if (versions === null || !projectId || chosenVersion) return;
    const byId = versions.find((item) => item.id === version);
    if (byId) {
      setVersion(byId.label);
      return;
    }
    if (version) note(`This project has no version called “${version}”.`);
    setVersion(versions[0]?.label ?? '');
  }, [versions, projectId, version, chosenVersion, note]);

  React.useEffect(() => {
    setDocument(null);
    setOperationsNote(null);
    if (!projectId || !versionId) return undefined;
    const controller = new AbortController();
    fetchSpecDocument(projectId, versionId, controller.signal)
      .then((answer) => {
        if (controller.signal.aborted) return;
        if (failed(answer)) setOperationsNote(`The operations could not be listed (${answer.failure}). You can still type one.`);
        else setDocument(answer);
      })
      .catch(() => undefined);
    return () => controller.abort();
  }, [projectId, versionId]);

  const operations = React.useMemo(() => (document ? operationsOf(document) : null), [document]);
  const hint = React.useMemo(() => operationHint(operation), [operation]);
  const badOperation = operationProblem(operation, operations);
  const pasteReading = React.useMemo(() => readPaste(pasteText), [pasteText]);

  /** What a state would check. */
  const draftFor = React.useCallback(
    (picked: OperationHint | null): Draft => {
      if (source === 'form') {
        if (!formHasPayload(form)) return { payload: null, exchanges: 0, reason: 'Type a request or a response first.' };
        const built = buildExchange(form, picked);
        return built.exchange
          ? { payload: { exchanges: [built.exchange] }, exchanges: 1, reason: null }
          : { payload: null, exchanges: 0, reason: built.problems[0] };
      }
      if (source === 'paste') {
        if (pasteReading.problem) return { payload: null, exchanges: 0, reason: pasteReading.problem };
        if (pasteReading.exchanges) {
          return { payload: { exchanges: withOperation(pasteReading.exchanges, picked) }, exchanges: pasteReading.exchanges.length, reason: null };
        }
        return { payload: { input: pasteText, source: pasteReading.source }, exchanges: 1, reason: null };
      }
      if (!upload) return { payload: null, exchanges: 0, reason: 'Upload a HAR capture or exchange files first.' };
      if (selected.size === 0) return { payload: null, exchanges: 0, reason: 'Pick at least one entry.' };
      if (selected.size > MAX_EXCHANGES) {
        return {
          payload: null,
          exchanges: 0,
          reason: `A check takes at most ${count(MAX_EXCHANGES, 'exchange')}; ${selected.size.toLocaleString('en-US')} are selected.`,
        };
      }
      return { payload: uploadPayload(upload, selected, picked), exchanges: selected.size, reason: null };
    },
    [source, form, pasteReading, pasteText, upload, selected],
  );

  const draft = draftFor(hint);
  // Until the projects are read, an id or a Catalog item in the address is not known for what it is.
  const resolving = project !== '' && projects === null && !projectsError;
  const targetReason = resolving
    ? 'Wait for the project to load.'
    : !project || !version
      ? 'Choose a project and a version first.'
      : badOperation;
  const reason = targetReason ?? draft.reason;
  const checking = result.phase === 'checking';

  /**
   * Run the check with the page's state, or with what a result's action just changed (the state
   * itself updates a render later).
   */
  const check = async (changed: { ignore?: IgnoreRule[]; operation?: string } = {}) => {
    const picked = changed.operation !== undefined ? operationHint(changed.operation) : hint;
    const next = changed.operation !== undefined ? draftFor(picked) : draft;
    if (!project || !version || !next.payload) return;
    const mine = (run.current += 1);
    setSaved(null);
    setResult({ phase: 'checking', exchanges: next.exchanges });
    const answer = await runCheck(checkBody({ project, version, catalog, profile, mode, ignore: changed.ignore ?? ignore }, next.payload));
    if (mine !== run.current) return;
    if (failed(answer)) {
      setResult({ phase: 'failed', failure: answer.failure });
      return;
    }
    setSent({ exchanges: 'exchanges' in next.payload ? next.payload.exchanges : null, form: source === 'form' ? form : null });
    setShown(firstToShow(answer));
    setResult({ phase: 'done', report: answer });
  };

  /** A change of what is checked against makes the result on screen about something else. */
  const forget = () => {
    run.current += 1;
    setResult({ phase: 'idle' });
    setSaved(null);
  };

  const report: CheckReport | null = result.phase === 'done' ? result.report : null;
  const entry = report ? (report.entries.find((item) => item.index === shown) ?? report.entries[0] ?? null) : null;
  const markers = React.useMemo(() => {
    const none = { request: [], response: [] };
    if (!entry || !sent.form) return none;
    return {
      request: sent.form.requestBody === form.requestBody ? bodyMarkers(form.requestBody, entry.findings, 'request') : [],
      response: sent.form.responseBody === form.responseBody ? bodyMarkers(form.responseBody, entry.findings, 'response') : [],
    };
  }, [entry, sent.form, form.requestBody, form.responseBody]);

  const savedExchange = entry && sent.exchanges ? (sent.exchanges[entry.index] ?? null) : null;
  const saveReason = !report
    ? 'Check a payload first.'
    : !savedExchange
      ? 'Only a check built on Request and response, or from exchange JSON, can be saved from this page.'
      : null;
  const openSave = () => {
    if (!savedExchange || !entry) return;
    setSaveRequest({
      project,
      what: 'exchange',
      name: defaultCaseName(entry),
      expect: entry.expect === 'invalid' ? 'invalid' : 'valid',
      build: (name, expect) => caseOf(savedExchange, name, expect),
      message: 'Saved from Check a payload',
    });
  };

  const pickOperation = (candidate: OperationRef) => {
    const known = operations?.find((item) => item.method === candidate.method && item.path === candidate.path);
    const value = known?.value ?? `${candidate.method} ${candidate.path}`;
    setOperation(value);
    void check({ operation: value });
  };

  const pasteSource = source === 'paste' ? pasteReading.source : source === 'upload' && upload?.kind === 'har' ? 'har' : null;
  const surfaces = checkCommandSurfaces({
    project,
    version,
    catalog,
    // `--operation` hints HTTP exchanges; a file of messages has none to hint.
    operation: badOperation || pasteSource === 'message' ? '' : operation.trim(),
    profile,
    mode,
    ignore,
    file: commandFile(pasteSource, source === 'upload' ? (upload?.label ?? null) : null),
    from: pasteSource,
  });

  const saveButton = (testId: string, size?: 'sm') =>
    canSave ? (
      <Button variant="outline" size={size} disabled={saveReason !== null} title={saveReason ?? undefined} onClick={openSave} data-testid={testId}>
        <BookmarkPlus aria-hidden />
        Save as a contract case
      </Button>
    ) : undefined;

  return (
    <Page>
      <PageHeader
        title="Check a payload"
        breadcrumb={[...CONTRACTS_CRUMBS, { label: 'Check' }]}
        description="See whether a request or response fits an operation of your spec."
        tabs={<ContractTestingTabs active="check" />}
        actions={saveButton('ctk-save')}
        primaryAction={
          <Button disabled={reason !== null || checking} title={reason ?? undefined} onClick={() => void check()} data-testid="ctk-check">
            <ScanSearch aria-hidden />
            {checking ? 'Checking…' : 'Check'}
          </Button>
        }
      />
      <PageBody>
        <div className="ppub" data-testid="contracts-check">
          {projectsError ? (
            <ErrorBanner
              title="Could not load the projects."
              description={projectsError}
              onRetry={() => void loadProjects()}
              retryLabel="Try again"
              data-testid="ctk-projects-error"
            />
          ) : null}
          {notices.length > 0 ? (
            <ul className="ctx-problems" data-testid="ctk-notices">
              {notices.map((notice) => (
                <li key={notice}>{notice}</li>
              ))}
            </ul>
          ) : null}
          <div className="ppub__split">
            <div className="ppub__main">
              <AgainstCard
                projects={projectsError ? [] : projects}
                project={chosenProject ? project : ''}
                versions={versions}
                version={chosenVersion ? version : ''}
                operations={operations}
                operation={operation}
                operationProblem={badOperation}
                operationsNote={operationsNote}
                onProject={(slug) => {
                  setProject(slug);
                  setVersion('');
                  setOperation('');
                  forget();
                }}
                onVersion={(label) => {
                  setVersion(label);
                  forget();
                }}
                onOperation={setOperation}
              />

              <section className="ppub-card" aria-labelledby="ctk-payload-h" data-testid="ctk-payload">
                <h2 className="ppub-card__title" id="ctk-payload-h">
                  <span className="ppub-step" aria-hidden>
                    2
                  </span>
                  Your payload
                </h2>
                <Tabs value={source} onValueChange={(value) => setSource(value as SourceTab)}>
                  <TabsList aria-label="Where the payload comes from">
                    {SOURCE_TABS.map((tab) => {
                      const Icon = SOURCE_ICON[tab];
                      return (
                        <TabsTrigger key={tab} value={tab} data-testid={`ctk-source-${tab}`}>
                          <Icon className="ppub-tab__glyph" aria-hidden />
                          {SOURCE_LABEL[tab]}
                        </TabsTrigger>
                      );
                    })}
                  </TabsList>
                  <TabsContent value="form">
                    <FormSource form={form} onChange={(patch) => setForm((before) => ({ ...before, ...patch }))} markers={markers} />
                  </TabsContent>
                  <TabsContent value="paste">
                    <PasteSource text={pasteText} reading={pasteReading} onChange={setPasteText} />
                  </TabsContent>
                  <TabsContent value="upload">
                    <UploadSource
                      upload={upload}
                      problem={uploadProblem}
                      selected={selected}
                      reason={source === 'upload' ? reason : null}
                      busy={checking}
                      onFiles={(files: UploadedFile[]) => {
                        const read = readUpload(files);
                        setUpload(read.upload);
                        setUploadProblem(read.problem);
                        setSelected(new Set());
                      }}
                      onRefused={(problem) => {
                        setUpload(null);
                        setUploadProblem(problem);
                        setSelected(new Set());
                      }}
                      onSelected={setSelected}
                      onCheck={() => void check()}
                    />
                  </TabsContent>
                </Tabs>
                <div className="ctk-options">
                  <div className="ppub-field">
                    <span className="ppub-field__label" id="ctk-profile-label">
                      Strictness
                    </span>
                    <Segmented size="sm" aria-labelledby="ctk-profile-label" value={profile} onValueChange={(value) => setProfile(value as Profile)}>
                      {PROFILES.map((item) => (
                        <SegmentedItem key={item} value={item} data-testid={`ctk-profile-${item}`}>
                          {item[0].toUpperCase() + item.slice(1)}
                        </SegmentedItem>
                      ))}
                    </Segmented>
                  </div>
                  <div className="ppub-field">
                    <span className="ppub-field__label" id="ctk-mode-label">
                      Read the response as
                    </span>
                    <Segmented size="sm" aria-labelledby="ctk-mode-label" value={mode} onValueChange={(value) => setMode(value as Mode)}>
                      {MODES.map((item) => (
                        <SegmentedItem key={item} value={item} title={MODE_HINT[item]} data-testid={`ctk-mode-${item}`}>
                          {item[0].toUpperCase() + item.slice(1)}
                        </SegmentedItem>
                      ))}
                    </Segmented>
                  </div>
                  {reason && source !== 'upload' ? (
                    <p className="ctk-why ctk-why--end" data-testid="ctk-why">
                      {reason}
                    </p>
                  ) : null}
                </div>
              </section>

              {saved ? (
                <Alert role="status" variant="ok" onClose={() => setSaved(null)} data-testid="ctk-saved">
                  {saved}
                </Alert>
              ) : null}

              <ResultCard
                state={result}
                shown={shown}
                onShow={setShown}
                document={document}
                specHref={projectId ? `/ade/dashboard/versions?projectId=${encodeURIComponent(projectId)}` : null}
                ignore={ignore}
                onIgnore={(finding, operationRef) => setIgnoreRequest({ finding, operation: operationRef })}
                onStopIgnoring={(rule) => {
                  const next = ignore.filter((_, index) => index !== rule);
                  setIgnore(next);
                  void check({ ignore: next });
                }}
                onPickOperation={pickOperation}
                onRetry={() => void check()}
              />
            </div>

            <aside className="ppub__aside" aria-label="This check">
              <CommandBlock
                headingLevel={2}
                surfaces={surfaces}
                footnote="The payload is not part of the command: put it in the file the command names. Replace {tenant} with your workspace’s handle."
                data-testid="ctk-cli"
              />
              {canSave ? (
                <section className="ppub-card" aria-labelledby="ctk-keep-h">
                  <h2 className="ctk-caps" id="ctk-keep-h">
                    Keep this check
                  </h2>
                  <p className="ppub-card__lead">Save it as a case of a contract, and it runs again against every version you choose.</p>
                  <div>{saveButton('ctk-keep-save', 'sm')}</div>
                  {saveReason ? (
                    <p className="ctk-why" data-testid="ctk-save-why-line">
                      {saveReason}
                    </p>
                  ) : null}
                </section>
              ) : null}
            </aside>
          </div>
        </div>

        <IgnoreDialog
          request={ignoreRequest}
          onClose={() => setIgnoreRequest(null)}
          onIgnore={(rule) => {
            const next = [...ignore, rule];
            setIgnore(next);
            setIgnoreRequest(null);
            void check({ ignore: next });
          }}
        />
        <SaveCaseDialog
          request={saveRequest}
          onClose={() => setSaveRequest(null)}
          onSaved={(message) => {
            setSaveRequest(null);
            setSaved(message);
          }}
        />
      </PageBody>
    </Page>
  );
}
