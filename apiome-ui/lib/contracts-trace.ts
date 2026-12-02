/**
 * **Check a workflow trace** (SCT-6.6, #7408) — the page's model, to
 * `docs/mockups/contract-testing/workflow-trace.html`.
 *
 * Pure: the address, reading a trace or a HAR capture into calls, what the check call sends, and how
 * apiome-rest's trace report (`apiome.contract.trace-report/v1`) reads as a mapping and a step rail.
 *
 * **What is sent.** With no step fixed by hand the text goes to apiome-rest as it is (`input`), so the
 * server's own readers decide. Once a step is fixed — and when the trace is saved as a case — the calls
 * are sent as a trace document, each fixed call with its `stepId`; {@link harExchange} then reads a HAR
 * entry as the server does (`app/contract_exchange_har.py`; a recorded fixture keeps them the same).
 */

import { shellLines, shellQuote, type CommandSurface } from '@lib/command-block';
import { readReport, specReference, type CheckReport, type Finding, type ReportEntry, type Verdict } from '@lib/contracts-check';
import {
  MAX_EXCHANGES,
  MAX_UPLOAD_BYTES,
  count,
  isJsonMediaType,
  isObject,
  lintJson,
  type Json,
} from '@lib/contracts-check-payload';
import { CONTRACTS_ROUTE } from '@lib/contracts-overview';

/** The page. */
export const WORKFLOWS_ROUTE = `${CONTRACTS_ROUTE}/workflows`;

/** The trace document's format. */
export const TRACE_FORMAT = 'apiome.contract.trace/v1';

/** The most calls a saved trace case holds. */
export const MAX_CASE_CALLS = 500;

/** REST's refusal when the OpenAPI version cannot be told from the workflow's steps. */
export const SPEC_REQUIRED = 'contracts-trace-spec-required';

/** The longest value the address carries. */
const MAX_PARAM = 300;

// --- the address -------------------------------------------------------------------------------------------

/** The page's state, as the address carries it. The trace itself never is. */
export interface TraceQuery {
  /** The handle of the project that stores the workflow, or `''`. */
  project: string;
  version: string;
  /** The `workflowId`, or `''`. */
  workflow: string;
  /** The API's project, when the workflow's steps do not tell which version they call. */
  apiProject: string;
  apiVersion: string;
  /** What in the address could not be used. */
  problems: string[];
}

/**
 * Read the page's address.
 *
 * @param query - The page's search parameters.
 * @returns The state; a repeated or over-long parameter is named in `problems`.
 */
export function readTraceQuery(query: Record<string, string | string[] | undefined>): TraceQuery {
  const problems: string[] = [];
  const one = (key: string): string => {
    const value = query[key];
    const text = (Array.isArray(value) ? value[0] : value) ?? '';
    if (Array.isArray(value)) problems.push(`The ${key} parameter was given more than once; the first one is used.`);
    if (text.length > MAX_PARAM) {
      problems.push(`The ${key} parameter is too long to use.`);
      return '';
    }
    return text.trim();
  };
  return {
    project: one('project'),
    version: one('version'),
    workflow: one('workflow'),
    apiProject: one('apiProject'),
    apiVersion: one('apiVersion'),
    problems,
  };
}

/**
 * The page's address for a state.
 *
 * @param state - The state.
 * @returns The route.
 */
export function traceRoute(state: Partial<Omit<TraceQuery, 'problems'>> = {}): string {
  const query = new URLSearchParams();
  if (state.project) {
    query.set('project', state.project);
    if (state.version) query.set('version', state.version);
    if (state.version && state.workflow) query.set('workflow', state.workflow);
  }
  if (state.apiProject) {
    query.set('apiProject', state.apiProject);
    if (state.apiVersion) query.set('apiVersion', state.apiVersion);
  }
  const text = query.toString();
  return text ? `${WORKFLOWS_ROUTE}?${text}` : WORKFLOWS_ROUTE;
}

// --- reading a HAR entry as apiome-rest does ----------------------------------------------------------------

/** A HAR `[{name, value}]` list as pairs; HTTP/2 pseudo-headers are dropped. */
function harPairs(value: unknown): Json[] {
  return (Array.isArray(value) ? value : []).flatMap((item) =>
    isObject(item) && typeof item.name === 'string' && item.name && !item.name.startsWith(':')
      ? [{ name: item.name, value: item.value === null || item.value === undefined ? '' : String(item.value) }]
      : [],
  );
}

/** A HAR `mimeType`; empty and `x-unknown` (Chrome's "none") are `null`. */
function harType(mime: unknown): string | null {
  const text = typeof mime === 'string' ? mime.trim() : '';
  return text && text.toLowerCase() !== 'x-unknown' ? text : null;
}

/** Classify a body: JSON when declared so and it parses, else UTF-8 text, else base64. */
function harBody(text: string, encoding: unknown, contentType: string | null): Json {
  const typed: Json = contentType ? { contentType } : {};
  let decoded: string | null = text;
  let raw = '';
  if (String(encoding ?? '').toLowerCase() === 'base64') {
    raw = text;
    try {
      decoded = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(Uint8Array.from(atob(text), (char) => char.charCodeAt(0)));
    } catch {
      decoded = null;
    }
  }
  if (decoded === null) return { ...typed, base64: raw };
  if (decoded.includes('\u0000')) {
    return { ...typed, base64: raw || btoa(String.fromCharCode(...new TextEncoder().encode(decoded))) };
  }
  if (contentType && isJsonMediaType(contentType)) {
    try {
      return { ...typed, json: JSON.parse(decoded) as unknown };
    } catch {
      // Declared JSON but not JSON: the text is kept, so the check can say so.
    }
  }
  return { ...typed, text: decoded };
}

/** Form-encode one text as Python's `urlencode` does. */
const formEncode = (text: string): string =>
  encodeURIComponent(text)
    .replace(/[!'()*]/g, (char) => `%${char.charCodeAt(0).toString(16).toUpperCase()}`)
    .replace(/%20/g, '+');

/** A form body rebuilt from `postData.params`. */
function harForm(params: Json[], contentType: string | null): Json {
  if (contentType && contentType.split(';')[0].trim().toLowerCase() === 'multipart/form-data') {
    const named = /;\s*boundary="?([^";]+)"?/i.exec(contentType)?.[1];
    const boundary = named ?? 'apiome-exchange-boundary';
    const parts = params.map((param) =>
      [
        `--${boundary}`,
        `Content-Disposition: form-data; name="${String(param.name ?? '')}"${typeof param.fileName === 'string' ? `; filename="${param.fileName}"` : ''}`,
        ...(typeof param.contentType === 'string' && param.contentType ? [`Content-Type: ${param.contentType}`] : []),
        '',
        String(param.value ?? ''),
      ].join('\r\n'),
    );
    const type = named ? contentType : `${contentType.split(';')[0].trim()}; boundary=${boundary}`;
    return { contentType: type, text: `${parts.join('\r\n')}\r\n--${boundary}--\r\n` };
  }
  const text = params.map((param) => `${formEncode(String(param.name ?? ''))}=${formEncode(String(param.value ?? ''))}`).join('&');
  return { contentType: contentType ?? 'application/x-www-form-urlencoded', text };
}

/**
 * One HAR entry as an exchange.
 *
 * @param entry - The entry.
 * @returns The exchange, as apiome-rest's HAR reader makes it.
 */
export function harExchange(entry: Json): Json {
  const from = isObject(entry.request) ? entry.request : {};
  const request: Json = { method: String(from.method ?? '').trim().toUpperCase(), url: String(from.url ?? '').trim(), headers: harPairs(from.headers) };
  if (isObject(from.postData)) {
    const post = from.postData;
    const params = Array.isArray(post.params) ? post.params.filter(isObject) : [];
    if (typeof post.text === 'string' && post.text) request.body = harBody(post.text, post.encoding ?? post._encoding, harType(post.mimeType));
    else if (params.length) request.body = harForm(params, harType(post.mimeType));
  }
  const answer = isObject(entry.response) ? entry.response : {};
  if (typeof answer.status !== 'number' || answer.status <= 0) return { request };
  const response: Json = { status: answer.status, headers: harPairs(answer.headers) };
  const content = isObject(answer.content) ? answer.content : {};
  if (typeof content.text === 'string' && content.text) response.body = harBody(content.text, content.encoding, harType(content.mimeType));
  return { request, response };
}

// --- the trace given --------------------------------------------------------------------------------------------

/** One call, as the page lists it. */
export interface TraceCall {
  method: string | null;
  target: string;
  status: number | null;
}

/** A trace or a HAR capture, read. */
export interface TraceSource {
  kind: 'har' | 'trace';
  /** The file's name, or `Pasted trace`. */
  label: string;
  calls: TraceCall[];
  /** The HAR's entries, or the trace's steps, in order. */
  items: Json[];
  /** The whole HAR or trace document. */
  document: Json;
  /** The text as given: what is sent while nothing is changed. */
  text: string;
  /** The workflow a trace document names; `null` for a HAR. */
  workflowId: string | null;
}

/** How one HAR entry or trace step reads as a call. */
function callOf(item: Json): TraceCall {
  const request = isObject(item.request) ? item.request : {};
  const response = isObject(item.response) ? item.response : {};
  return {
    method: typeof request.method === 'string' ? request.method.toUpperCase() : null,
    target: String(request.url ?? request.path ?? '') || 'A response on its own',
    status: typeof response.status === 'number' && response.status > 0 ? response.status : null,
  };
}

/**
 * Read a trace document or a HAR capture.
 *
 * @param text - The file's or the box's text.
 * @param label - What to call it.
 * @returns The source, or why it cannot be used (`null` for nothing typed).
 */
export function readTrace(text: string, label: string): { source: TraceSource | null; problem: string | null } {
  const refuse = (problem: string) => ({ source: null, problem });
  if (!text.trim()) return { source: null, problem: null };
  if (new TextEncoder().encode(text).length > MAX_UPLOAD_BYTES) return refuse(`${label} is larger than 20 MiB, the most one check reads.`);
  const clean = text.replace(/^﻿/, '');
  const lint = lintJson(clean);
  if (lint) return refuse(`${label} is not JSON: ${lint.message} (line ${lint.line}, column ${lint.column}).`);
  const document = JSON.parse(clean) as unknown;
  if (!isObject(document)) return refuse(`${label} is neither a HAR capture nor a trace document.`);
  const har = isObject(document.log);
  const items = har ? (document.log as Json).entries : document.steps;
  if (!Array.isArray(items)) return refuse(`${label} is neither a HAR capture nor a trace document (it has no “log” and no “steps”).`);
  if (items.length === 0) return refuse(`${label} holds no calls.`);
  if (!items.every(isObject)) return refuse(`${label} holds a call that is not an object.`);
  const named = isObject(document.workflow) ? document.workflow.id : document.workflow;
  if (!har && (typeof named !== 'string' || !named)) return refuse(`${label} does not name its workflow.`);
  return {
    source: {
      kind: har ? 'har' : 'trace',
      label,
      calls: (items as Json[]).map(callOf),
      items: items as Json[],
      document,
      text: clean,
      workflowId: har ? null : (named as string),
    },
    problem: null,
  };
}

/** A hand-fixed mapping: the step of a call by its position in the source (`''` asks for detection again). */
export type StepFixes = ReadonlyMap<number, string>;

/** What the page checks. */
export interface TraceRequest {
  source: TraceSource;
  /** The calls kept, by their position in the source, in order. */
  kept: readonly number[];
  fixes: StepFixes;
  /** The workflow's inputs, for a HAR. */
  inputs: Json;
  workflowId: string;
  /** `project/{slug}/{version}` of the version that stores the workflow. */
  workflowRef: string;
  /** `project/{slug}/{version}` of the API, or `''` to read it from the workflow's steps. */
  spec: string;
}

/**
 * The trace document of the kept calls, with the fixed steps named.
 *
 * @param request - What the page checks.
 * @returns An `apiome.contract.trace/v1` document.
 */
export function traceDocument(request: TraceRequest): Json {
  const { source, kept, fixes } = request;
  const steps = kept.map((index) => {
    const exchange = source.kind === 'har' ? harExchange(source.items[index]) : source.items[index];
    const { stepId, ...call } = exchange;
    const step = fixes.has(index) ? fixes.get(index) : stepId;
    return step ? { stepId: step, ...call } : call;
  });
  if (source.kind === 'trace') return { ...source.document, steps };
  return { format: TRACE_FORMAT, workflow: request.workflowId, inputs: request.inputs, steps };
}

/**
 * The body of the check call (`POST …/contracts/check-trace`).
 *
 * @param request - What the page checks.
 * @returns The text as given while nothing is fixed by hand, else the trace document.
 */
export function traceBody(request: TraceRequest): Json {
  const { source, kept } = request;
  const target: Json = { workflow: request.workflowRef, workflow_id: request.workflowId, ...(request.spec ? { spec: request.spec } : {}) };
  if (request.fixes.size > 0) return { ...target, trace: traceDocument(request) };
  if (source.kind === 'trace') return { ...target, input: source.text };
  const log = source.document.log as Json;
  const text = kept.length === source.items.length ? source.text : JSON.stringify({ log: { ...log, entries: kept.map((index) => source.items[index]) } });
  return { ...target, input: text, inputs: request.inputs };
}

/**
 * Read the **Workflow inputs** box.
 *
 * @param text - The box as typed.
 * @returns The inputs (`{}` when empty), or why they cannot be used.
 */
export function readInputs(text: string): { inputs: Json; problem: string | null } {
  if (!text.trim()) return { inputs: {}, problem: null };
  const lint = lintJson(text);
  if (lint) return { inputs: {}, problem: `The workflow inputs are not JSON: ${lint.message} (line ${lint.line}).` };
  const value = JSON.parse(text) as unknown;
  return isObject(value) ? { inputs: value, problem: null } : { inputs: {}, problem: 'The workflow inputs must be a JSON object.' };
}

/** What stops the check, in the order the page is filled in. */
export function traceProblem(state: {
  workflow: string;
  source: TraceSource | null;
  kept: readonly number[];
  inputsProblem: string | null;
}): string | null {
  const { workflow, source, kept } = state;
  if (!workflow || !source) return 'Pick a workflow and add a trace.';
  if (source.workflowId && source.workflowId !== workflow) return `This trace ran “${source.workflowId}”. Pick that workflow.`;
  if (kept.length === 0) return 'Keep at least one call.';
  if (kept.length > MAX_EXCHANGES) return `A check takes at most ${count(MAX_EXCHANGES, 'call')}.`;
  return source.kind === 'har' ? state.inputsProblem : null;
}

// --- the stored workflow --------------------------------------------------------------------------------------------

/** What the page reads of a stored workflow's step. */
export interface WorkflowStep {
  stepId: string;
  targetKind: 'operation' | 'workflow' | 'none';
  targetWorkflowId: string | null;
}

/**
 * Why a step cannot be checked.
 *
 * @param step - The stored step.
 * @returns One sentence, or `null` for a step that calls an operation.
 */
export function unsupportedReason(step: WorkflowStep): string | null {
  if (step.targetKind === 'workflow') {
    return `${step.stepId} calls another workflow${step.targetWorkflowId ? ` (${step.targetWorkflowId})` : ''}.`;
  }
  return step.targetKind === 'none' ? `${step.stepId} names no operation.` : null;
}

// --- the report ----------------------------------------------------------------------------------------------------------

/** One success criterion of a step. */
export interface Criterion {
  condition: string;
  outcome: Verdict;
  expected: string;
  actual: string | null;
  message: string | null;
  /** The implicit 2XX check of a step that declares none. */
  implicit: boolean;
}

/** One value the workflow passes to a step. */
export interface FlowRow {
  target: string;
  expression: string;
  outcome: Verdict;
  /** Whether anything was sent in that place. */
  sent: boolean;
  /** The values are a credential, and are never shown. */
  credential: boolean;
  expected?: unknown;
  actual?: unknown;
  message: string | null;
}

/** One call mapped to a step. */
export interface TraceStep {
  /** The call's position among the calls sent. */
  exchange: number;
  stepId: string;
  attempt: number;
  superseded: boolean;
  verdict: Verdict;
  criteria: Criterion[];
  dataflow: FlowRow[];
  /** Findings about the operation, as a Check result; `null` when the operation was not checked. */
  operation: ReportEntry | null;
  /** Findings no table shows: another operation than the step's, an output that cannot be read. */
  findings: Finding[];
  /** What was not checked outside the operation and the two tables. */
  unchecked: string[];
}

/** A call that is no step. */
export interface UnmappedCall {
  exchange: number;
  reason: string;
  message: string;
  candidates: string[];
}

/** A trace report, read. */
export interface TraceReport {
  verdict: Verdict;
  specRef: string;
  /** The API's project handle and revision, when it is a project. */
  specProject: string | null;
  specRevision: string | null;
  specVersion: string | null;
  workflowRef: string;
  steps: TraceStep[];
  order: { verdict: Verdict; findings: Finding[]; unmapped: UnmappedCall[]; missing: string[]; unsupported: string[] };
}

const VERDICTS: readonly string[] = ['passed', 'failed', 'unchecked'];
const verdictOf = (value: unknown): Verdict => (VERDICTS.includes(value as string) ? (value as Verdict) : 'unchecked');
const textOf = (value: unknown): string | null => (typeof value === 'string' && value ? value : null);
const listOf = (value: unknown): Json[] => (Array.isArray(value) ? value.filter(isObject) : []);

/** Read report entries with the Check page's reader. */
const entriesOf = (exchanges: Json[]): CheckReport | null => readReport({ verdict: 'unchecked', exchanges });

/** Read one step of the report. */
function readStep(raw: Json, calls: readonly TraceCall[]): TraceStep {
  const exchange = typeof raw.exchange === 'number' ? raw.exchange : 0;
  const call = calls[exchange];
  const checks = isObject(raw.checks) ? raw.checks : {};
  const all = listOf(raw.findings);
  const mine = (item: Json) => !String(item.code ?? '').startsWith('workflow.');
  const own = (item: Json) => ['step', 'criteria', 'dataflow', 'outputs', 'operation'].includes(String(item.part ?? ''));
  const unchecked = listOf(raw.unchecked);
  const entry = { index: exchange, request: { method: call?.method, target: call?.target }, resolution: raw.resolution };
  const operation = entriesOf([{ ...entry, verdict: checks.operation, findings: all.filter(mine), unchecked: unchecked.filter((item) => !own(item)) }]);
  const rest = entriesOf([
    { ...entry, verdict: raw.verdict, findings: all.filter((item) => !mine(item) && !['workflow.criteria.failed', 'workflow.dataflow.mismatch'].includes(String(item.code))) },
  ]);
  const criteria = listOf(raw.criteria).map(
    (item): Criterion => ({
      condition: textOf(item.condition) ?? '',
      outcome: verdictOf(item.outcome),
      expected: textOf(item.expected) ?? textOf(item.condition) ?? '',
      actual: 'actual' in item && item.actual !== null ? (typeof item.actual === 'string' ? item.actual : JSON.stringify(item.actual)) : null,
      message: textOf(item.message),
      implicit: item.implicit === true,
    }),
  );
  const dataflow = listOf(raw.dataflow).map(
    (item): FlowRow => ({
      target: textOf(item.target) ?? '',
      expression: textOf(item.expression) ?? '',
      outcome: verdictOf(item.outcome),
      sent: item.sent === true,
      credential: item.credential === true,
      ...('expected' in item ? { expected: item.expected } : {}),
      ...('actual' in item ? { actual: item.actual } : {}),
      message: textOf(item.message),
    }),
  );
  // A reason a table's row already gives is not said twice.
  const said = new Set(dataflow.map((row) => row.message));
  return {
    exchange,
    stepId: textOf(raw.stepId) ?? '',
    attempt: typeof raw.attempt === 'number' ? raw.attempt : 1,
    superseded: raw.superseded === true,
    verdict: verdictOf(raw.verdict),
    criteria,
    dataflow,
    operation: 'operation' in checks ? (operation?.entries[0] ?? null) : null,
    findings: rest?.entries[0]?.findings ?? [],
    unchecked: unchecked
      .filter((item) => own(item) && item.part !== 'criteria')
      .flatMap((item) => textOf(item.reason) ?? [])
      .filter((reason) => !said.has(reason)),
  };
}

/**
 * Read apiome-rest's trace report.
 *
 * @param body - The parsed response.
 * @param calls - The calls that were sent, in order.
 * @returns The report, or `null` when the answer is not one.
 */
export function readTraceReport(body: unknown, calls: readonly TraceCall[]): TraceReport | null {
  if (!isObject(body) || !Array.isArray(body.steps) || !isObject(body.order) || !VERDICTS.includes(body.verdict as string)) return null;
  const spec = isObject(body.spec) ? body.spec : {};
  const order = body.order;
  return {
    verdict: verdictOf(body.verdict),
    specRef: textOf(spec.ref) ?? '',
    specProject: spec.kind === 'project' ? textOf(spec.artifactSlug) : null,
    specRevision: textOf(spec.revisionId),
    specVersion: textOf(spec.versionLabel),
    workflowRef: (isObject(body.workflow) && textOf(body.workflow.ref)) || '',
    steps: listOf(body.steps).map((step) => readStep(step, calls)),
    order: {
      verdict: verdictOf(order.verdict),
      findings: entriesOf([{ findings: order.findings }])?.entries[0]?.findings ?? [],
      unmapped: listOf(order.unmapped).map((item) => ({
        exchange: typeof item.exchange === 'number' ? item.exchange : 0,
        reason: textOf(item.reason) ?? '',
        message: textOf(item.message) ?? '',
        candidates: Array.isArray(item.candidates) ? item.candidates.filter((one): one is string => typeof one === 'string') : [],
      })),
      missing: listOf(order.missing).flatMap((item) => textOf(item.stepId) ?? []),
      unsupported: listOf(order.unsupported).flatMap((item) => textOf(item.stepId) ?? []),
    },
  };
}

// --- the mapping --------------------------------------------------------------------------------------------------------------

/** One row of **Which call is which step**. */
export interface MappingRow {
  /** The call's position among the calls sent. */
  exchange: number;
  call: TraceCall;
  /** The step it is, or `null`. */
  stepId: string | null;
  /** How it was mapped, or why it was not. */
  how: string;
  mapped: boolean;
}

/**
 * Every call sent and the step it is.
 *
 * @param report - The report.
 * @param calls - The calls sent, in order.
 * @param named - The calls sent with a `stepId`, by position (fixed by hand, or by the trace).
 * @returns One row per call.
 */
export function mappingRows(report: TraceReport, calls: readonly TraceCall[], named: ReadonlySet<number>): MappingRow[] {
  const steps = new Map(report.steps.map((step) => [step.exchange, step]));
  const unmapped = new Map(report.order.unmapped.map((item) => [item.exchange, item]));
  return calls.map((call, exchange) => {
    const step = steps.get(exchange);
    if (step) {
      const how = named.has(exchange) ? 'named' : step.attempt > 1 ? 'retry action' : 'by operation';
      return { exchange, call, stepId: step.stepId, how: step.attempt > 1 && named.has(exchange) ? `named, attempt ${step.attempt}` : how, mapped: true };
    }
    const why = unmapped.get(exchange);
    return { exchange, call, stepId: null, how: why ? unmappedText(why) : 'No step expects this call here.', mapped: false };
  });
}

/** Why a call is no step, in the page's words. */
function unmappedText(item: UnmappedCall): string {
  if (item.candidates.length) return `It fits ${item.candidates.join(' and ')}; pick one.`;
  return `No step expects this call here. ${item.message}${/[.!?]$/.test(item.message) ? '' : '.'}`;
}

// --- the rail -------------------------------------------------------------------------------------------------------------------

/** One step of the rail. */
export interface RailStep {
  stepId: string;
  badge: { label: string; status: string };
  /** E.g. `calls 2–3 · retried once`. */
  detail: string;
  /** Its calls in the report, the one that counts last. */
  attempts: TraceStep[];
}

const VERDICT_BADGE: Record<Verdict, { label: string; status: string }> = {
  passed: { label: 'Passed', status: 'passed' },
  failed: { label: 'Failed', status: 'failed' },
  unchecked: { label: 'Unchecked', status: 'warn' },
};

/**
 * The step rail: the stored workflow's steps in order, each with how it went. A step visited more
 * than once (a `goto` back) is failed when any visit that counts failed.
 *
 * @param steps - The stored workflow's steps.
 * @param report - The report.
 * @returns One entry per step.
 */
export function stepRail(steps: readonly WorkflowStep[], report: TraceReport): RailStep[] {
  return steps.map((step) => {
    const attempts = report.steps.filter((item) => item.stepId === step.stepId);
    const rail = (badge: RailStep['badge'], detail: string): RailStep => ({ stepId: step.stepId, badge, detail, attempts });
    if (report.order.missing.includes(step.stepId)) return rail(VERDICT_BADGE.failed, 'missing: no call reached it');
    if (attempts.length === 0) {
      const why = unsupportedReason(step);
      if (why || report.order.unsupported.includes(step.stepId)) {
        return rail({ label: 'Not supported', status: 'warn' }, step.targetKind === 'workflow' ? 'calls another workflow' : 'names no operation');
      }
      return rail({ label: 'Not taken', status: 'unknown' }, 'another branch was taken');
    }
    const counting = attempts.filter((item) => !item.superseded);
    const verdict = (['failed', 'passed', 'unchecked'] as const).find((one) => counting.some((item) => item.verdict === one)) ?? 'unchecked';
    const numbers = attempts.map((item) => item.exchange + 1);
    const retried = attempts.length - counting.length;
    const contiguous = numbers[numbers.length - 1] - numbers[0] === numbers.length - 1;
    const calls = numbers.length === 1 ? `call ${numbers[0]}` : `calls ${contiguous ? `${numbers[0]}–${numbers[numbers.length - 1]}` : numbers.join(', ')}`;
    const failing = counting.flatMap((item) => [
      ...(item.operation?.verdict === 'failed' ? ['operation'] : []),
      ...(item.criteria.some((one) => one.outcome === 'failed') ? ['success criteria'] : []),
      ...(item.dataflow.some((one) => one.outcome === 'failed') ? ['data flow'] : []),
    ]);
    return rail(
      VERDICT_BADGE[verdict],
      [calls, retried ? `retried ${retried === 1 ? 'once' : `${retried} times`}` : '', ...new Set(failing)].filter(Boolean).join(' · '),
    );
  });
}

/**
 * The step the result opens on: the first failed one, else the first with a call.
 *
 * @param rail - The rail.
 * @returns The step's id, or `''`.
 */
export function firstStep(rail: readonly RailStep[]): string {
  return (rail.find((step) => step.badge.status === 'failed') ?? rail.find((step) => step.attempts.length > 0) ?? rail[0])?.stepId ?? '';
}

/**
 * The result's heading beside **Result**.
 *
 * @param report - The report.
 * @param rail - The rail.
 * @returns E.g. `Failed — 2 of 5 steps`.
 */
export function resultHeading(report: TraceReport, rail: readonly RailStep[]): { label: string; status: string } {
  const failing = rail.filter((step) => step.badge.status === 'failed').length;
  const badge = VERDICT_BADGE[report.verdict];
  if (report.verdict !== 'failed') return badge;
  return { ...badge, label: failing ? `Failed — ${failing} of ${count(rail.length, 'step')}` : 'Failed — order of the calls' };
}

// --- keeping and repeating ---------------------------------------------------------------------------------------------------------

/**
 * The trace as a contract case. `workflow.revision` pins the version the workflow was read from.
 *
 * @param document - The trace document that was checked.
 * @param workflowId - The workflow.
 * @param workflowRef - The version that stores it.
 * @param name - The case's name.
 * @returns The case for `POST …/contracts/{slug}/cases`.
 */
export function traceCase(document: Json, workflowId: string, workflowRef: string, name: string): Json {
  return { kind: 'trace', name: name.trim(), trace: { ...document, workflow: { id: workflowId, revision: workflowRef } } };
}

/**
 * The command block: the same check from a terminal and from REST.
 *
 * @param state - What the page is set to.
 * @returns The surfaces.
 */
export function traceCommandSurfaces(state: {
  project: string;
  version: string;
  workflow: string;
  spec: string;
  source: TraceSource | null;
  hasInputs: boolean;
}): CommandSurface[] {
  const project = state.project || '<project>';
  const version = state.version || '<version>';
  const workflow = state.workflow || '<workflow>';
  const pasted = !state.source || state.source.label === PASTED;
  const har = !state.source || state.source.kind === 'har';
  const file = pasted ? (har ? 'trace.har' : 'trace.json') : (state.source as TraceSource).label;
  const q = shellQuote;
  const args = [
    `--project ${q(project)} --version ${q(version)} --workflow ${q(workflow)}`,
    ...(state.spec ? [`--spec ${q(state.spec)}`] : []),
    ...(state.source?.kind === 'har' && state.hasInputs ? ['--inputs inputs.json'] : []),
    `--from ${har ? 'har' : 'trace'} --format junit --out trace.xml`,
  ];
  return [
    {
      id: 'apiome',
      label: 'apiome',
      text: shellLines(`apiome contract trace ${q(file)}`, args),
      notes: ['apiome arazzo run executes a workflow against a target; apiome contract trace checks calls you already made.'],
    },
    {
      id: 'rest',
      label: 'REST',
      text: `POST /v1/tenants/{tenant}/contracts/check-trace\n${JSON.stringify(
        {
          workflow: specReference(project, version),
          workflow_id: workflow,
          ...(state.spec ? { spec: state.spec } : {}),
          input: `<the text of ${file}>`,
        },
        null,
        2,
      )}`,
      notes: [],
    },
  ];
}

/** What a pasted trace is called. */
export const PASTED = 'Pasted trace';
