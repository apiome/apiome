'use client';

/**
 * **Check a workflow trace** — `/ade/dashboard/contracts/workflows` (SCT-6.6, #7408): does a recorded
 * sequence of calls follow a stored Arazzo workflow?
 *
 * Built to `docs/mockups/contract-testing/workflow-trace.html`:
 *
 * 1. **Workflow and trace** — the project, version and workflow, then a HAR or a trace document,
 *    uploaded or pasted; a HAR's entries are narrowed with a filter and given the workflow's inputs;
 * 2. **Which call is which step** — the mapping, each step changeable by hand (the trace is checked again);
 * 3. **Result** — the step rail, and per step the operation, the success criteria and the data flow.
 *
 * The choices live in the address. The trace lives in this component's state only: it goes to the check
 * call, and to a contract when it is saved as a case. A role without `contracts:edit` does not see
 * **Save as a contract case**; checking needs no write permission.
 */

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { BookmarkPlus, FileUp, Route } from 'lucide-react';
import { Alert, Button, CommandBlock, ErrorBanner, Input, Textarea } from '@/app/components/ui';
import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { useMyPermissions } from '@/app/components/ade/access/useMyPermissions';
import { specReference } from '@lib/contracts-check';
import { MAX_UPLOAD_BYTES, count, filterEntries, type Json } from '@lib/contracts-check-payload';
import { CONTRACTS_CRUMBS } from '@lib/contracts-overview';
import {
  MAX_CASE_CALLS,
  PASTED,
  SPEC_REQUIRED,
  firstStep,
  mappingRows,
  readInputs,
  readTrace,
  stepRail,
  traceBody,
  traceCase,
  traceCommandSurfaces,
  traceDocument,
  traceProblem,
  traceRoute,
  unsupportedReason,
  type StepFixes,
  type TraceQuery,
  type TraceRequest,
  type TraceSource,
} from '@lib/contracts-trace';
import { SaveCaseDialog, type SaveRequest } from '../contractsCheck/CheckDialogs';
import { failed, fetchProjects, fetchSpecDocument, fetchVersions, type ProjectChoice, type VersionChoice } from '../contractsCheck/checkApi';
import { ContractTestingTabs } from '../contractsOverview/ContractTestingTabs';
import type { ArazzoWorkflowView } from '../workflows/arazzoWorkflowModel';
import { MappingCard, TraceResultCard, type TraceResultState } from './TraceResult';
import { fetchWorkflows, runTraceCheck } from './traceApi';

/**
 * A project's versions: `null` until **this** project's are read (a list of the project chosen before
 * is never returned, even for one render). A failure is said through `onProblem`.
 */
function useVersions(projectId: string | null, onProblem: (message: string) => void): VersionChoice[] | null {
  const [read, setRead] = React.useState<{ of: string; items: VersionChoice[] } | null>(null);
  React.useEffect(() => {
    if (!projectId) return undefined;
    let live = true;
    void fetchVersions(projectId).then((answer) => {
      if (!live) return;
      if (failed(answer)) onProblem(`The versions could not be read: ${answer.failure}`);
      setRead({ of: projectId, items: failed(answer) ? [] : answer });
    });
    return () => {
      live = false;
    };
  }, [projectId, onProblem]);
  return read && read.of === projectId ? read.items : null;
}

/** A labelled select. */
function Choice({
  id,
  label,
  value,
  disabled,
  placeholder,
  options,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  disabled?: boolean;
  placeholder: string;
  options: readonly { value: string; label: string }[];
  onChange: (value: string) => void;
}) {
  return (
    <div className="ppub-field">
      <label className="ppub-field__label" htmlFor={id}>
        {label}
      </label>
      <select id={id} className="ppub-select" value={value} disabled={disabled} title={disabled ? placeholder : undefined} onChange={(event) => onChange(event.target.value)} data-testid={id}>
        <option value="">{placeholder}</option>
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </div>
  );
}

const versionOptions = (versions: readonly VersionChoice[] | null) =>
  (versions ?? []).map((item) => ({ value: item.label, label: item.published ? item.label : `${item.label} — draft` }));

/**
 * The page.
 *
 * @param props - The address it was opened with.
 * @returns The page.
 */
export default function WorkflowTraceClient({ query }: { query: TraceQuery }) {
  const router = useRouter();
  const permissions = useMyPermissions();
  const canSave = permissions.status === 'ready' && permissions.can('contracts:edit');

  // --- what the address keeps ---
  const [project, setProject] = React.useState(query.project);
  const [version, setVersion] = React.useState(query.version);
  const [workflow, setWorkflow] = React.useState(query.workflow);
  const [apiProject, setApiProject] = React.useState(query.apiProject);
  const [apiVersion, setApiVersion] = React.useState(query.apiVersion);
  const [notices, setNotices] = React.useState<string[]>(query.problems);
  const address = traceRoute({ project, version, workflow, apiProject, apiVersion });
  const lastAddress = React.useRef(traceRoute(query));
  React.useEffect(() => {
    if (address === lastAddress.current) return;
    lastAddress.current = address;
    router.replace(address);
  }, [address, router]);

  // --- what the page keeps to itself ---
  const [source, setSource] = React.useState<TraceSource | null>(null);
  const [sourceProblem, setSourceProblem] = React.useState<string | null>(null);
  const [pasted, setPasted] = React.useState('');
  const [filter, setFilter] = React.useState('');
  const [inputsText, setInputsText] = React.useState('');
  const [fixes, setFixes] = React.useState<StepFixes>(new Map());

  // --- reads ---
  const [projects, setProjects] = React.useState<ProjectChoice[] | null>(null);
  const [projectsError, setProjectsError] = React.useState<string | null>(null);
  const [workflowsRead, setWorkflowsRead] = React.useState<{ of: string; items: ArazzoWorkflowView[] } | null>(null);
  const [workflowsError, setWorkflowsError] = React.useState<string | null>(null);
  const [document, setDocument] = React.useState<Json | null>(null);

  // --- the check ---
  const [result, setResult] = React.useState<TraceResultState>({ phase: 'idle' });
  const [sent, setSent] = React.useState<TraceRequest | null>(null);
  const [shown, setShown] = React.useState('');
  const [saveRequest, setSaveRequest] = React.useState<SaveRequest | null>(null);
  const [saved, setSaved] = React.useState<string | null>(null);
  const run = React.useRef(0);

  const note = React.useCallback((message: string) => setNotices((before) => (before.includes(message) ? before : [...before, message])), []);
  const loadProjects = React.useCallback(async () => {
    setProjectsError(null);
    const answer = await fetchProjects();
    if (failed(answer)) setProjectsError(answer.failure);
    else setProjects(answer);
  }, []);
  React.useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  const projectId = projects?.find((item) => item.slug === project)?.id ?? null;
  const versions = useVersions(projectId, note);
  const apiProjectId = projects?.find((item) => item.slug === apiProject)?.id ?? null;
  const apiVersions = useVersions(apiProjectId, note);
  const versionId = versions?.find((item) => item.label === version)?.id ?? null;

  React.useEffect(() => {
    if (projects === null) return;
    for (const [slug, clear] of [
      [project, () => setProject('')],
      [apiProject, () => setApiProject('')],
    ] as const) {
      if (!slug || projects.some((item) => item.slug === slug)) continue;
      note(`There is no project called “${slug}” in this workspace.`);
      clear();
    }
  }, [projects, project, apiProject, note]);
  React.useEffect(() => {
    if (versions === null || versionId) return;
    if (version) note(`This project has no version called “${version}”.`);
    setVersion(versions[0]?.label ?? '');
  }, [versions, version, versionId, note]);

  const workflows = workflowsRead && workflowsRead.of === versionId ? workflowsRead.items : null;
  const loadWorkflows = React.useCallback(async (id: string, live: () => boolean) => {
    setWorkflowsError(null);
    const answer = await fetchWorkflows(id);
    if (!live()) return;
    if (failed(answer)) setWorkflowsError(answer.failure);
    else setWorkflowsRead({ of: id, items: answer });
  }, []);
  React.useEffect(() => {
    setWorkflowsError(null);
    if (!versionId) return undefined;
    let live = true;
    void loadWorkflows(versionId, () => live);
    return () => {
      live = false;
    };
  }, [versionId, loadWorkflows]);

  // The only workflow is chosen; one the version does not store is said.
  React.useEffect(() => {
    if (workflows === null || workflows.some((item) => item.workflowId === workflow)) return;
    if (workflow) note(`This version stores no workflow called “${workflow}”.`);
    setWorkflow(workflows.length === 1 ? workflows[0].workflowId : '');
  }, [workflows, workflow, note]);

  const stored = workflows?.find((item) => item.workflowId === workflow) ?? null;
  const steps = React.useMemo(() => stored?.steps ?? [], [stored]);
  const unsupported = steps.flatMap((step) => unsupportedReason(step) ?? []);
  const spec = apiProject && apiVersion ? specReference(apiProject, apiVersion) : '';
  const asksSpec = apiProject !== '' || (result.phase === 'failed' && result.code === SPEC_REQUIRED);

  const kept = React.useMemo(() => {
    if (!source) return [];
    if (source.kind === 'trace') return source.items.map((_, index) => index);
    return filterEntries(
      source.calls.map((call, index) => ({ ...call, index })),
      filter,
    ).map((entry) => entry.index);
  }, [source, filter]);
  const inputs = React.useMemo(() => readInputs(inputsText), [inputsText]);
  const reason =
    traceProblem({ workflow: stored ? workflow : '', source, kept, inputsProblem: inputs.problem }) ??
    (apiProject && !apiVersion ? 'Pick the version of the API project.' : null);
  const checking = result.phase === 'checking';

  /** A change of what is checked makes the result on screen about something else. */
  const forget = () => {
    run.current += 1;
    setResult({ phase: 'idle' });
    setSent(null);
    setSaved(null);
  };
  const changeWorkflow = (next: { project?: string; version?: string; workflow?: string }) => {
    if (next.project !== undefined) setProject(next.project);
    if (next.project !== undefined || next.version !== undefined) setVersion(next.version ?? '');
    setWorkflow(next.workflow ?? '');
    setFixes(new Map());
    forget();
  };
  const changeSource = (text: string, label: string) => {
    const read = readTrace(text, label);
    setSource(read.source);
    setSourceProblem(read.problem);
    setFilter('');
    setFixes(new Map());
    forget();
  };
  const upload = async (file: File | undefined) => {
    if (!file) return;
    setPasted('');
    // The size is known before anything is read: a file too large for one check is never loaded.
    if (file.size > MAX_UPLOAD_BYTES) {
      changeSource('', '');
      setSourceProblem(`${file.name} is larger than 20 MiB, the most one check reads.`);
      return;
    }
    changeSource(await file.text(), file.name);
  };

  const check = async (changed: StepFixes = fixes) => {
    if (reason || !source) return;
    const mine = (run.current += 1);
    const request: TraceRequest = { source, kept, fixes: changed, inputs: inputs.inputs, workflowId: workflow, workflowRef: specReference(project, version), spec };
    setSaved(null);
    setResult({ phase: 'checking' });
    const answer = await runTraceCheck(
      traceBody(request),
      kept.map((index) => source.calls[index]),
    );
    if (mine !== run.current) return;
    if (failed(answer)) {
      setResult({ phase: 'failed', failure: answer.failure, code: answer.code });
      return;
    }
    setSent(request);
    setResult({ phase: 'done', report: answer });
    setShown(firstStep(stepRail(steps, answer)));
  };

  const report = result.phase === 'done' ? result.report : null;
  const rail = React.useMemo(() => (report ? stepRail(steps, report) : []), [report, steps]);

  // The API's document, for the spec fragments beside an operation's findings.
  const specProjectId = projects?.find((item) => item.slug === report?.specProject)?.id ?? null;
  const specRevision = report?.specRevision ?? null;
  React.useEffect(() => {
    setDocument(null);
    if (!specProjectId || !specRevision) return undefined;
    const controller = new AbortController();
    fetchSpecDocument(specProjectId, specRevision, controller.signal)
      .then((answer) => {
        if (!controller.signal.aborted && !failed(answer)) setDocument(answer);
      })
      .catch(() => undefined);
    return () => controller.abort();
  }, [specProjectId, specRevision]);

  /** The step a call is named as: by hand, else by the trace document. */
  const namedAs = (exchange: number): string => {
    if (!sent) return '';
    const index = sent.kept[exchange];
    const own = sent.source.kind === 'trace' ? sent.source.items[index].stepId : undefined;
    return sent.fixes.get(index) ?? (typeof own === 'string' ? own : '');
  };
  const fixStep = (exchange: number, stepId: string) => {
    if (!sent) return;
    const index = sent.kept[exchange];
    const next = new Map(fixes);
    const own = sent.source.kind === 'trace' && typeof sent.source.items[index].stepId === 'string';
    if (stepId || own) next.set(index, stepId);
    else next.delete(index);
    setFixes(next);
    void check(next);
  };

  const saveReason = !report || !sent
    ? 'Check a trace first.'
    : !report.specProject
      ? 'A contract tests a project’s versions; this trace was checked against a catalog item.'
      : sent.kept.length > MAX_CASE_CALLS
        ? `A trace case holds at most ${count(MAX_CASE_CALLS, 'call')}.`
        : null;
  const openSave = () => {
    if (saveReason || !report?.specProject || !sent) return;
    setSaveRequest({
      project: report.specProject,
      what: 'trace',
      name: `${sent.workflowId} — ${sent.source.label}`,
      expect: null,
      build: (name) => traceCase(traceDocument(sent), sent.workflowId, sent.workflowRef, name),
      message: 'Saved from Check a workflow trace',
    });
  };
  const rows = report && sent ? mappingRows(report, sent.kept.map((index) => sent.source.calls[index]), new Set(sent.kept.flatMap((_, exchange) => (namedAs(exchange) ? [exchange] : [])))) : [];

  return (
    <Page>
      <PageHeader
        title="Check a workflow trace"
        breadcrumb={[...CONTRACTS_CRUMBS, { label: 'Workflows' }]}
        description="See whether a recorded sequence of calls follows an Arazzo workflow."
        tabs={<ContractTestingTabs active="workflows" />}
        actions={
          canSave ? (
            <Button variant="outline" disabled={saveReason !== null} title={saveReason ?? undefined} onClick={openSave} data-testid="ctt-save">
              <BookmarkPlus aria-hidden />
              Save as a contract case
            </Button>
          ) : undefined
        }
        primaryAction={
          <Button disabled={reason !== null || checking} title={reason ?? undefined} aria-describedby={reason ? 'ctt-why' : undefined} onClick={() => void check()} data-testid="ctt-check">
            <Route aria-hidden />
            {checking ? 'Checking…' : 'Check trace'}
          </Button>
        }
      />
      <PageBody>
        <div className="ppub" data-testid="contracts-trace">
          {projectsError ? (
            <ErrorBanner title="Could not load the projects." description={projectsError} onRetry={() => void loadProjects()} retryLabel="Try again" data-testid="ctt-projects-error" />
          ) : null}
          {notices.length > 0 ? (
            <ul className="ctx-problems" data-testid="ctt-notices">
              {notices.map((notice) => (
                <li key={notice}>{notice}</li>
              ))}
            </ul>
          ) : null}
          <div className="ppub__split">
            <div className="ppub__main">
              <section className="ppub-card" aria-labelledby="ctt-given-h">
                <h2 className="ppub-card__title" id="ctt-given-h">
                  <span className="ppub-step" aria-hidden>
                    1
                  </span>
                  Workflow and trace
                </h2>
                <div className="ctk-grid3">
                  <Choice
                    id="ctt-project"
                    label="Project"
                    value={projectId ? project : ''}
                    disabled={projects === null}
                    placeholder={projects === null && !projectsError ? 'Loading…' : 'Choose a project'}
                    options={(projects ?? []).map((item) => ({ value: item.slug, label: item.name }))}
                    onChange={(value) => changeWorkflow({ project: value })}
                  />
                  <Choice
                    id="ctt-version"
                    label="Version"
                    value={versionId ? version : ''}
                    disabled={!projectId || versions === null}
                    placeholder={!projectId ? 'Choose a project first' : versions === null ? 'Loading…' : 'Choose a version'}
                    options={versionOptions(versions)}
                    onChange={(value) => changeWorkflow({ version: value })}
                  />
                  <Choice
                    id="ctt-workflow"
                    label="Workflow"
                    value={stored ? workflow : ''}
                    disabled={!workflows?.length}
                    placeholder={!versionId ? 'Choose a version first' : workflows === null && !workflowsError ? 'Loading…' : workflows?.length ? 'Choose a workflow' : 'No workflow'}
                    options={(workflows ?? []).map((item) => ({ value: item.workflowId, label: item.summary ? `${item.workflowId} — ${item.summary}` : item.workflowId }))}
                    onChange={(value) => changeWorkflow({ workflow: value, version })}
                  />
                </div>
                {workflowsError ? (
                  <ErrorBanner
                    title="Could not load the workflows."
                    description={workflowsError}
                    onRetry={() => versionId && void loadWorkflows(versionId, () => true)}
                    retryLabel="Try again"
                    data-testid="ctt-workflows-error"
                  />
                ) : workflows?.length === 0 ? (
                  <p className="ppub-hint" data-testid="ctt-no-workflow">
                    This version has no Arazzo workflow. Import one with the spec.
                  </p>
                ) : null}
                {unsupported.length > 0 ? (
                  <Alert variant="warn" role="note" data-testid="ctt-unsupported">
                    {unsupported.join(' ')} Steps like it are not supported yet and are left out of the verdict.
                  </Alert>
                ) : null}
                {asksSpec ? (
                  <div className="ctk-grid3" data-testid="ctt-spec">
                    <Choice
                      id="ctt-api-project"
                      label="API project"
                      value={apiProjectId ? apiProject : ''}
                      placeholder="From the workflow’s steps"
                      options={(projects ?? []).map((item) => ({ value: item.slug, label: item.name }))}
                      onChange={(value) => {
                        setApiProject(value);
                        setApiVersion('');
                        forget();
                      }}
                    />
                    <Choice
                      id="ctt-api-version"
                      label="API version"
                      value={apiVersion}
                      disabled={!apiProjectId || apiVersions === null}
                      placeholder={!apiProjectId ? 'Choose an API project first' : 'Choose a version'}
                      options={versionOptions(apiVersions)}
                      onChange={(value) => {
                        setApiVersion(value);
                        forget();
                      }}
                    />
                  </div>
                ) : null}

                <label
                  className="ppub-drop"
                  onDragOver={(event) => event.preventDefault()}
                  onDrop={(event) => {
                    event.preventDefault();
                    void upload(event.dataTransfer.files[0]);
                  }}
                >
                  <FileUp className="ppub-drop__glyph" aria-hidden />
                  <span className="ppub-drop__title">{source && source.label !== PASTED ? `Replace ${source.label}` : 'Drop a HAR or a trace file, or browse'}</span>
                  <span className="ppub-drop__hint">Read in this page: nothing is sent until you check.</span>
                  <input
                    className="sr-only"
                    type="file"
                    accept=".har,.json,application/json"
                    aria-label="HAR or trace file"
                    onChange={(event) => {
                      const file = event.target.files?.[0];
                      void upload(file);
                      event.target.value = '';
                    }}
                    data-testid="ctt-file"
                  />
                </label>
                <div className="ppub-field">
                  <label className="ppub-field__label" htmlFor="ctt-paste">
                    Or paste a HAR or a trace document
                  </label>
                  <Textarea
                    id="ctt-paste"
                    className="ctk-mono"
                    rows={3}
                    spellCheck={false}
                    value={pasted}
                    placeholder='{"format": "apiome.contract.trace/v1", "workflow": "checkout", "steps": […]}'
                    onChange={(event) => {
                      setPasted(event.target.value);
                      changeSource(event.target.value, PASTED);
                    }}
                    data-testid="ctt-paste"
                  />
                </div>
                {sourceProblem ? (
                  <p className="ppub-hint ppub-hint--danger" role="alert" data-testid="ctt-source-problem">
                    {sourceProblem}
                  </p>
                ) : null}
                {source ? (
                  <p className="ppub-hint" data-testid="ctt-source">
                    <strong>{source.label}</strong> · {count(source.calls.length, 'call')}
                    {source.kind === 'har' && filter.trim() ? `, ${kept.length.toLocaleString('en-US')} kept by the filter` : ''}
                  </p>
                ) : null}
                {source?.kind === 'har' ? (
                  <div className="ctt-har">
                    <div className="ppub-field">
                      <label className="ppub-field__label" htmlFor="ctt-filter">
                        Keep only calls matching
                      </label>
                      <Input
                        id="ctt-filter"
                        type="search"
                        value={filter}
                        placeholder="URL, method or status"
                        onChange={(event) => {
                          setFilter(event.target.value);
                          forget();
                        }}
                        data-testid="ctt-filter"
                      />
                    </div>
                    <div className="ppub-field">
                      <label className="ppub-field__label" htmlFor="ctt-inputs">
                        Workflow inputs (JSON, optional)
                      </label>
                      <Textarea
                        id="ctt-inputs"
                        className="ctk-mono"
                        rows={2}
                        spellCheck={false}
                        value={inputsText}
                        placeholder='{"sku": "A-1"}'
                        onChange={(event) => {
                          setInputsText(event.target.value);
                          forget();
                        }}
                        data-testid="ctt-inputs"
                      />
                    </div>
                  </div>
                ) : null}
                {reason ? (
                  <p className="ctk-why ctk-why--end" id="ctt-why" data-testid="ctt-why">
                    {reason}
                  </p>
                ) : null}
              </section>

              {report && sent ? <MappingCard rows={rows} missing={report.order.missing} steps={steps} namedAs={namedAs} busy={checking} onStep={fixStep} /> : null}
              {saved ? (
                <Alert role="status" variant="ok" onClose={() => setSaved(null)} data-testid="ctt-saved">
                  {saved}
                </Alert>
              ) : null}
              <TraceResultCard state={result} rail={rail} steps={steps} shown={shown} onShow={setShown} document={document} onRetry={() => void check()} />
            </div>
            <aside className="ppub__aside" aria-label="This check">
              <CommandBlock
                headingLevel={2}
                surfaces={traceCommandSurfaces({ project, version, workflow, spec, source, hasInputs: inputsText.trim() !== '' })}
                footnote="The trace is not part of the command: put it in the file the command names. Replace {tenant} with your workspace’s handle."
                data-testid="ctt-cli"
              />
            </aside>
          </div>
        </div>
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
