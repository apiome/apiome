'use client';

/**
 * **Check a payload** — `/ade/dashboard/contracts/check` (SCT-6.2, #7404): the Contracts area's
 * headline. A user with a payload gets an answer in the browser without saving anything.
 *
 * Built to `docs/mockups/contract-testing/check.html`:
 *
 * 1. **Against** — **An operation** or **A schema** (SCT-9.5, #7480), the project, the version
 *    (drafts included) and, for an operation, optionally which one (*Detect from the request* by
 *    default); for a schema, which one;
 * 2. **Your payload** — *Request and response* (a structured form), *Paste* (raw HTTP, curl,
 *    exchange JSON or event messages, detected) or *Upload* (a HAR capture, exchange files or
 *    event messages, listed and chosen), with the strictness and how the response is read. An
 *    event message (SCT-8.1) is checked against the version's AsyncAPI channels, not an operation;
 * 3. **Result** — the verdict, the resolved operation and the findings grouped by part, each with
 *    the spec fragment beside what was sent; body findings are also marked in the body editor.
 *
 * **A schema** checks a payload on its own. It is the Test bench's payload test
 * (`useSchemaPayloadTest` and its parts, laid out by `./SchemaCheck`), not a second one: the same
 * picker, editor, validate call, **Generate** and findings list, so the same payload gets the same
 * result here and in the Test bench tab. The page adds several files, **Ignore with a reason** and
 * the command card (`apiome schema test`), and **Suggest a schema** for a payload whose schema is not
 * known (SCT-9.12, #7487, `./SchemaSuggestions`). A version with no HTTP operations opens on it.
 *
 * Beside them: **The same, from anywhere** (the `apiome contract check` command, a curl of the REST
 * call and the GitHub Action step, built from the page's state) and **Keep this check** (save the
 * checked exchange, or the checked payload with its schema, as a case of a contract of the project; a
 * Catalog item is checked only).
 *
 * **What is kept where.** Project, version, what it is checked against, the operation or the schema,
 * strictness, reading and the payload tab live in the address. Payloads live in this component's state only: they are sent to the check call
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
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from '@/app/components/ui';
import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { useMyPermissions } from '@/app/components/ade/access/useMyPermissions';
import {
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
  type Against,
  type CheckQuery,
  type CheckReport,
  type Finding,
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
import { PAYLOAD_MODE_HINT, schemaCommandSurfaces, schemaParam, schemaRefCandidates, schemaSaveBlock } from '@lib/contracts-check-schema';
import { exchangeForm } from '@lib/contracts-detail';
import { takeExchange } from '@lib/contracts-handoff';
import { CONTRACTS_CRUMBS } from '@lib/contracts-overview';
import { ContractTestingTabs } from '../contractsOverview/ContractTestingTabs';
import { failed as settingsFailed, fetchSettings } from '../contractsSettings/settingsApi';
import { selectionForRef, selectionForName, type BenchSchemaSelection } from '@/app/utils/schema-test-bench';
import { payloadBody, schemaCaseOf } from '@lib/contracts-schema-case';
import type { BenchPayloadEditorHandle } from '../dashboard/test-bench/BenchPayloadEditor';
import { useSchemaPayloadTest } from '../dashboard/test-bench/useSchemaPayloadTest';
import { IgnoreDialog, SaveCaseDialog, type IgnoreRequest, type SaveRequest } from './CheckDialogs';
import { CheckOptions } from './CheckOptions';
import { SchemaDetail, SchemaPayloadPanel, SchemaPicker, SchemaResultCard, useSchemaFiles } from './SchemaCheck';
import { SchemaSuggestions } from './SchemaSuggestions';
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
  // What the payload is checked against. `null` leaves it to the page: an operation, or a schema for
  // a version that has none. An address that names an operation, a tab or a handed-over exchange was
  // made for an operation, and opens as it always did.
  const [againstChoice, setAgainstChoice] = React.useState<Against | null>(
    query.against || (query.operation || query.from || query.source !== 'form' ? 'operation' : null),
  );
  const [schema, setSchema] = React.useState(query.schema);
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

  const lastAddress = React.useRef(checkRoute({ ...query, from: undefined }));

  // --- what the page keeps to itself: the payloads ---
  const [form, setForm] = React.useState<ExchangeForm>(EMPTY_FORM);
  const [pasteText, setPasteText] = React.useState('');
  const [upload, setUpload] = React.useState<Upload | null>(null);
  const [uploadProblem, setUploadProblem] = React.useState<string | null>(null);
  const [selected, setSelected] = React.useState<ReadonlySet<number>>(new Set());
  const [ignore, setIgnore] = React.useState<IgnoreRule[]>([]);
  // A schema check's ignore rules are its own: an exchange's pointers mean nothing in a payload.
  const [schemaIgnore, setSchemaIgnore] = React.useState<IgnoreRule[]>([]);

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

  // --- against a schema (SCT-9.5): the Test bench's payload test, behind this page's pickers ---
  const noOperations = operations !== null && operations.length === 0;
  const against: Against = againstChoice ?? (noOperations ? 'schema' : 'operation');
  const onSchema = against === 'schema';
  const schemaEditor = React.useRef<BenchPayloadEditorHandle | null>(null);
  const test = useSchemaPayloadTest({
    surface: catalog ? 'catalog' : 'project',
    artifact: chosenProject ? project : '',
    version: chosenVersion ? version : '',
    active: onSchema,
    profile,
    mode,
    ignore: schemaIgnore,
    editorRef: schemaEditor,
  });
  const files = useSchemaFiles(test);
  const { select: selectSchema, selection, options: schemaOptions, revisionRef, targets, targetsLoading, registryRead } = test;

  // What another page handed over. Taken once: the ref outlives React's double effect run. An address
  // against a schema hands over a payload's text (SCT-9.9); any other, an exchange.
  const { show: showPayload } = test;
  const taken = React.useRef(false);
  React.useEffect(() => {
    if (!query.from || taken.current) return;
    taken.current = true;
    router.replace(lastAddress.current);
    const text = takeExchange(query.from);
    const toSchema = query.against === 'schema';
    if (text === null) {
      note(`The ${toSchema ? 'payload' : 'exchange'} that was to be filled in is no longer here. Open the check again from where you were.`);
      return;
    }
    if (toSchema) {
      showPayload(text);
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
      setAgainstChoice('operation');
    } else {
      setPasteText(text);
      setSource('paste');
      setAgainstChoice('operation');
    }
  }, [query.from, query.against, router, note, showPayload]);

  // The schema the address names is picked once this version's schemas are read; the same name is
  // looked for again in each version chosen after it.
  React.useEffect(() => {
    if (!onSchema || !schema || !revisionRef || targets === null || targetsLoading) return;
    if (selection && schemaParam(selection.ref, revisionRef) === schema) return;
    if (schema.startsWith('registry/') && !registryRead) return;
    // A link from a spec names the schema as the document does, which need not be its key here.
    const found =
      schemaRefCandidates(schema, revisionRef)
        .map((ref) => selectionForRef(schemaOptions, ref))
        .find((item) => item !== null) ?? selectionForName(schemaOptions, schema);
    if (found) {
      selectSchema(found);
      setSchema(schemaParam(found.ref, revisionRef));
      return;
    }
    note(`This version has no schema called “${schema}”.`);
    setSchema('');
  }, [onSchema, schema, revisionRef, targets, targetsLoading, registryRead, selection, schemaOptions, selectSchema, note]);

  const address = checkRoute({
    project,
    version,
    // An operation is the default, so it is named only where the page would otherwise choose a schema.
    against: onSchema ? 'schema' : againstChoice === 'operation' && noOperations ? 'operation' : '',
    schema,
    operation,
    profile,
    mode,
    source,
  });
  React.useEffect(() => {
    if (address === lastAddress.current) return;
    lastAddress.current = address;
    router.replace(address);
  }, [address, router]);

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
  const schemaReason = resolving
    ? 'Wait for the project to load.'
    : !project || !version
      ? 'Choose a project and a version first.'
      : !selection
        ? 'Choose a schema first.'
        : files.files.length === 0 && test.payloadText.trim() === ''
          ? 'Type, paste or upload a payload first.'
          : null;
  const reason = onSchema ? schemaReason : (targetReason ?? draft.reason);
  const checking = onSchema ? test.validating || files.checking !== null : result.phase === 'checking';

  /** Pick a schema: in the list, or from the suggested ones. */
  const pickSchema = (next: BenchSchemaSelection | null) => {
    selectSchema(next);
    setSchema(next ? schemaParam(next.ref, revisionRef) : '');
    files.forget();
  };
  const schemaWaitsFor = !chosenProject || !chosenVersion ? 'Choose a project and a version first.' : null;

  /** Check the payload — or each uploaded file — against the picked schema. */
  const checkSchema = (changed: { ignore?: IgnoreRule[] } = {}) => {
    setSaved(null);
    const rules = changed.ignore ?? schemaIgnore;
    if (files.files.length > 0) void files.check({ profile, mode, ignore: rules });
    else void test.validate({ ignore: rules });
  };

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
  // A schema check that can be kept: the payload as it was checked, and the schema the spec holds (SCT-9.8).
  const checkedEntry = onSchema ? test.entry : null;
  const checkedSchema = checkedEntry?.target.name ?? checkedEntry?.target.pointer ?? null;
  const checkedBody = checkedEntry && test.checkedText !== null ? payloadBody(test.checkedText) : null;
  // A registry type, or a type that is not a schema of the version's OpenAPI document (SCT-9.10).
  const schemaBlock = test.validation ? schemaSaveBlock(test.validation) : null;
  const schemaSaveReason = !test.validation
    ? 'Check a payload first.'
    : schemaBlock
      ? schemaBlock
      : !checkedSchema
        ? 'Only a payload checked against a schema of the version’s OpenAPI document can be saved.'
        : test.checkedText !== test.payloadText
          ? 'The payload changed since it was checked. Check it again.'
          : (checkedBody?.problem ?? null);
  const saveReason = catalog
    ? 'A contract belongs to a project. A Catalog item can be checked, not saved as a case.'
    : onSchema
      ? schemaSaveReason
      : !report
        ? 'Check a payload first.'
        : !savedExchange
          ? 'Only a check built on Request and response, or from exchange JSON, can be saved from this page.'
          : null;
  const openSave = () => {
    if (checkedSchema && checkedBody?.body) {
      const body = checkedBody.body;
      setSaveRequest({
        project,
        what: 'payload',
        name: `Payload for ${checkedSchema}`,
        expect: 'valid',
        build: (name, expect) => schemaCaseOf({ schema: checkedSchema, body, name, expect }),
        message: 'Saved from Check a payload',
      });
      return;
    }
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
  const surfaces = onSchema
    ? schemaCommandSurfaces({ ref: selection?.ref ?? '', profile, mode, ignore: schemaIgnore, files: files.files.map((file) => file.name) })
    : checkCommandSurfaces({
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
        description="See whether a request, a response or a payload on its own fits your spec."
        tabs={<ContractTestingTabs active="check" />}
        actions={saveButton('ctk-save')}
        primaryAction={
          <Button
            disabled={reason !== null || checking}
            title={reason ?? undefined}
            onClick={() => (onSchema ? checkSchema() : void check())}
            data-testid="ctk-check"
          >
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
                  setSchema('');
                  forget();
                  files.forget();
                }}
                onVersion={(label) => {
                  setVersion(label);
                  forget();
                  files.forget();
                }}
                onOperation={setOperation}
                against={against}
                onAgainst={(next) => {
                  setAgainstChoice(next);
                  setSaved(null);
                }}
                againstNote={
                  againstChoice === null && noOperations ? 'This version has no HTTP operations, so the payload is checked against a schema.' : null
                }
                schemaPicker={
                  <SchemaPicker
                    test={test}
                    waitingFor={schemaWaitsFor}
                    onSelect={pickSchema}
                  />
                }
                schemaDetail={
                  <>
                    <SchemaDetail test={test} document={document} />
                    <SchemaSuggestions test={test} profile={profile} mode={mode} ignore={schemaIgnore} waitingFor={schemaWaitsFor} onPick={pickSchema} />
                  </>
                }
              />

              <section className="ppub-card" aria-labelledby="ctk-payload-h" data-testid="ctk-payload">
                <h2 className="ppub-card__title" id="ctk-payload-h">
                  <span className="ppub-step" aria-hidden>
                    2
                  </span>
                  Your payload
                </h2>
                {onSchema ? (
                  <SchemaPayloadPanel test={test} files={files} editorRef={schemaEditor} />
                ) : (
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
                )}
                <CheckOptions
                  profile={profile}
                  mode={mode}
                  onProfile={setProfile}
                  onMode={setMode}
                  modeLabel={onSchema ? 'Read the payload as' : 'Read the response as'}
                  modeHint={onSchema ? PAYLOAD_MODE_HINT : undefined}
                >
                  {reason && (onSchema || source !== 'upload') ? (
                    <p className="ctk-why ctk-why--end" data-testid="ctk-why">
                      {reason}
                    </p>
                  ) : null}
                </CheckOptions>
                {/* Screen-reader-audible progress of the payload test. */}
                {onSchema ? (
                  <p aria-live="polite" className="sr-only" data-testid="ctk-schema-status">
                    {test.status}
                  </p>
                ) : null}
              </section>

              {saved ? (
                <Alert role="status" variant="ok" onClose={() => setSaved(null)} data-testid="ctk-saved">
                  {saved}
                </Alert>
              ) : null}

              {onSchema ? (
                <SchemaResultCard
                  test={test}
                  files={files}
                  ignore={schemaIgnore}
                  onIgnore={(finding: Finding) => setIgnoreRequest({ finding, operation: null, schema: test.entry?.target.name ?? null })}
                  onStopIgnoring={(rule) => {
                    const next = schemaIgnore.filter((_, index) => index !== rule);
                    setSchemaIgnore(next);
                    checkSchema({ ignore: next });
                  }}
                  onRetry={() => checkSchema()}
                />
              ) : (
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
              )}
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
            setIgnoreRequest(null);
            if (onSchema) {
              const next = [...schemaIgnore, rule];
              setSchemaIgnore(next);
              checkSchema({ ignore: next });
              return;
            }
            const next = [...ignore, rule];
            setIgnore(next);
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
