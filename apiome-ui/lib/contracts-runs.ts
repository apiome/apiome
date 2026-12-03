/**
 * The run pages of the Contracts area — SCT-6.5 (#7407): one run (`/ade/dashboard/contracts/runs/[slug]/[number]`)
 * and every run of the workspace (`/ade/dashboard/contracts/runs`), to
 * `docs/mockups/contract-testing/run.html` and `runs.html`.
 *
 * Pure: what the address holds, what the BFF accepts from the browser, and how a run reads — its banner,
 * stamps and tiles, its cases worst first, and what changed since the run before it. The pages
 * (`components/ade/contractsRuns/`) only draw what these functions answer.
 */

import { readReport, type CheckReport, type ReportEntry, type Verdict } from '@lib/contracts-check';
import { isObject, type Json } from '@lib/contracts-check-payload';
import { revisionName, runTrigger, type RunRow, type VerdictBadge } from '@lib/contracts-detail';
import type { Picked } from '@lib/contracts-list';
import { couldNotConnect, liveTargetText, readCaseLive, readRunLive, type CaseLive } from '@lib/contracts-live';
import { CONTRACTS_ROUTE, formatRunWhen } from '@lib/contracts-overview';
import { isContractSlug } from '@lib/contracts-proxy';
import { entrySchema, missingSchema } from '@lib/contracts-schema-case';

// --- addresses ------------------------------------------------------------------------------------------------

/** The Runs page: every run of the workspace. */
export const RUNS_ROUTE = `${CONTRACTS_ROUTE}/runs`;

/**
 * The address of one run's page.
 *
 * @param slug - The contract's handle.
 * @param number - The run number (per contract).
 * @param caseIndex - The case to open (its index in the run), or `null` for the worst one.
 * @returns E.g. `/ade/dashboard/contracts/runs/mobile-checkout/148`.
 */
export function runRoute(slug: string, number: number, caseIndex: number | null = null): string {
  const base = `${RUNS_ROUTE}/${encodeURIComponent(slug)}/${number}`;
  return caseIndex === null ? base : `${base}?case=${caseIndex}`;
}

/** The verdict chips of the Runs page (a state counts as a verdict: `running`, `error`). */
export const RUN_VERDICT_FILTERS = ['all', 'failed', 'unchecked', 'passed', 'running', 'error'] as const;
export type RunVerdictFilter = (typeof RUN_VERDICT_FILTERS)[number];

/** How each verdict chip reads. */
export const RUN_VERDICT_LABEL: Record<RunVerdictFilter, string> = {
  all: 'All',
  failed: 'Failed',
  unchecked: 'Unchecked',
  passed: 'Passed',
  running: 'Running',
  error: 'Could not run',
};

/** What can start a run (REST's `trigger`). */
export const RUN_TRIGGERS = ['manual', 'cli', 'publish', 'schedule', 'draft-change'] as const;
export type RunTriggerFilter = 'all' | (typeof RUN_TRIGGERS)[number];

/** How each trigger reads in the filter. */
export const TRIGGER_FILTER_LABEL: Record<RunTriggerFilter, string> = {
  all: 'Any trigger',
  manual: 'Manual',
  cli: 'CLI',
  publish: 'On publish',
  schedule: 'Schedule',
  'draft-change': 'Draft change',
};

/** The date filter: how far back runs are listed. `30d` is the default. */
export const RUN_DATE_FILTERS = ['30d', '7d', 'today', 'any'] as const;
export type RunDateFilter = (typeof RUN_DATE_FILTERS)[number];

/** How each date filter reads. */
export const DATE_FILTER_LABEL: Record<RunDateFilter, string> = {
  '30d': 'Last 30 days',
  '7d': 'Last 7 days',
  today: 'Today',
  any: 'Any time',
};

/** Runs per page of the Runs page. */
export const RUNS_PAGE_SIZE = 25;

/** The longest cursor the address keeps (REST's limit). */
const MAX_CURSOR = 1000;

/** The Runs page's address, read. */
export interface RunsQuery {
  /** A contract handle, or `''` for every contract. */
  contract: string;
  /** A project id or slug, or `''`. */
  project: string;
  /** A version label, or `''`. */
  version: string;
  verdict: RunVerdictFilter;
  trigger: RunTriggerFilter;
  date: RunDateFilter;
  /** The page's cursor (`''` for the first page). */
  cursor: string;
  /** What in the address could not be used, in words. */
  problems: string[];
}

const one = (value: string | string[] | undefined): string => (Array.isArray(value) ? (value[0] ?? '') : (value ?? '')).trim();

/**
 * Read the Runs page's address. A value that cannot be used is dropped and named in `problems`.
 *
 * @param query - The page's search parameters.
 * @returns The filters.
 */
export function readRunsQuery(query: Record<string, string | string[] | undefined>): RunsQuery {
  const problems: string[] = [];
  const contract = one(query.contract);
  const verdict = one(query.verdict) || 'all';
  const trigger = one(query.trigger) || 'all';
  const date = one(query.date) || '30d';
  const cursor = one(query.cursor);
  const project = one(query.project);
  const version = one(query.version);
  const out: RunsQuery = {
    contract: '',
    project: project.length <= 200 ? project : '',
    version: version.length <= 255 ? version : '',
    verdict: 'all',
    trigger: 'all',
    date: '30d',
    cursor: cursor.length <= MAX_CURSOR ? cursor : '',
    problems,
  };
  if (contract && isContractSlug(contract)) out.contract = contract;
  else if (contract) problems.push(`“${contract}” is not a contract handle.`);
  if ((RUN_VERDICT_FILTERS as readonly string[]).includes(verdict)) out.verdict = verdict as RunVerdictFilter;
  else problems.push(`“${verdict}” is not a verdict.`);
  if (trigger === 'all' || (RUN_TRIGGERS as readonly string[]).includes(trigger)) out.trigger = trigger as RunTriggerFilter;
  else problems.push(`“${trigger}” is not a trigger.`);
  if ((RUN_DATE_FILTERS as readonly string[]).includes(date)) out.date = date as RunDateFilter;
  else problems.push(`“${date}” is not a date range.`);
  if (project.length > 200 || version.length > 255 || cursor.length > MAX_CURSOR) problems.push('A filter in the address is too long.');
  return out;
}

/**
 * The Runs page's address for some filters. Defaults are left out.
 *
 * @param state - The filters (a filter change drops the cursor unless one is given).
 * @returns E.g. `/ade/dashboard/contracts/runs?contract=mobile-checkout&verdict=failed`.
 */
export function runsRoute(state: Partial<Omit<RunsQuery, 'problems'>> = {}): string {
  const params = new URLSearchParams();
  if (state.contract) params.set('contract', state.contract);
  if (state.project) params.set('project', state.project);
  if (state.version) params.set('version', state.version);
  if (state.verdict && state.verdict !== 'all') params.set('verdict', state.verdict);
  if (state.trigger && state.trigger !== 'all') params.set('trigger', state.trigger);
  if (state.date && state.date !== '30d') params.set('date', state.date);
  if (state.cursor) params.set('cursor', state.cursor);
  const text = params.toString();
  return text ? `${RUNS_ROUTE}?${text}` : RUNS_ROUTE;
}

/**
 * The start of a date range.
 *
 * @param date - The filter.
 * @param now - The current time.
 * @returns The ISO time runs must start at or after, or `null` for any time.
 */
export function sinceOf(date: RunDateFilter, now: Date): string | null {
  if (date === 'any') return null;
  if (date === 'today') return `${now.toISOString().slice(0, 10)}T00:00:00.000Z`;
  const days = date === '7d' ? 7 : 30;
  return new Date(now.getTime() - days * 86_400_000).toISOString();
}

/**
 * The query the page sends to `GET /api/contracts/runs`.
 *
 * @param state - The filters.
 * @param now - The current time (for the date range).
 * @param limit - The page size.
 * @returns The query text.
 */
export function workspaceRunsQuery(state: Omit<RunsQuery, 'problems'>, now: Date, limit = RUNS_PAGE_SIZE): string {
  const params = new URLSearchParams({ limit: String(limit) });
  if (state.contract) params.set('contract', state.contract);
  if (state.project) params.set('project', state.project);
  if (state.version) params.set('version', state.version);
  if (state.verdict !== 'all') params.set('verdict', state.verdict);
  if (state.trigger !== 'all') params.set('trigger', state.trigger);
  const since = sinceOf(state.date, now);
  if (since) params.set('since', since);
  if (state.cursor) params.set('cursor', state.cursor);
  return params.toString();
}

/** Whether any filter narrows the list (the empty state then offers **Clear filters**). */
export function hasFilters(state: Omit<RunsQuery, 'problems'>): boolean {
  return Boolean(state.contract || state.project || state.version || state.verdict !== 'all' || state.trigger !== 'all' || state.date !== '30d');
}

// --- BFF checks -------------------------------------------------------------------------------------------------

/** The largest page REST gives. */
export const MAX_RUNS_PAGE = 100;

/**
 * Read the query of `GET /api/contracts/runs` and refuse, naming it, anything REST would not take.
 *
 * @param search - The browser's query.
 * @returns REST's query, or why it is refused.
 */
export function pickWorkspaceRunsQuery(search: URLSearchParams): Picked<string> {
  const allowed = ['contract', 'project', 'version', 'verdict', 'trigger', 'since', 'limit', 'cursor'];
  const extra = [...search.keys()].find((key) => !allowed.includes(key));
  if (extra) return { ok: false, error: `${extra} is not a parameter of this request.` };
  const repeated = allowed.find((key) => search.getAll(key).length > 1);
  if (repeated) return { ok: false, error: `The ${repeated} parameter is given more than once.` };
  const query = new URLSearchParams();
  const get = (key: string) => (search.get(key) ?? '').trim();
  const contract = get('contract');
  if (contract) {
    if (!isContractSlug(contract)) return { ok: false, error: 'contract must be a contract handle.' };
    query.set('contract', contract);
  }
  for (const [key, max] of [
    ['project', 200],
    ['version', 255],
    ['cursor', MAX_CURSOR],
  ] as const) {
    const value = get(key);
    if (!value) continue;
    if (value.length > max) return { ok: false, error: `${key} is longer than ${max} characters.` };
    query.set(key, value);
  }
  const verdict = get('verdict');
  if (verdict) {
    if (verdict === 'all' || !(RUN_VERDICT_FILTERS as readonly string[]).includes(verdict)) {
      return { ok: false, error: `verdict must be one of ${RUN_VERDICT_FILTERS.slice(1).join(', ')}.` };
    }
    query.set('verdict', verdict);
  }
  const trigger = get('trigger');
  if (trigger) {
    if (!(RUN_TRIGGERS as readonly string[]).includes(trigger)) return { ok: false, error: `trigger must be one of ${RUN_TRIGGERS.join(', ')}.` };
    query.set('trigger', trigger);
  }
  const since = get('since');
  if (since) {
    if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:\d{2})$/.test(since) || Number.isNaN(Date.parse(since))) {
      return { ok: false, error: 'since must be an ISO date and time.' };
    }
    query.set('since', since);
  }
  const limit = get('limit');
  if (limit) {
    if (!/^\d{1,3}$/.test(limit) || Number(limit) < 1 || Number(limit) > MAX_RUNS_PAGE) {
      return { ok: false, error: `limit must be a number from 1 to ${MAX_RUNS_PAGE}.` };
    }
    query.set('limit', limit);
  }
  return { ok: true, value: query.toString() };
}

/** The formats a run downloads as, and the `Accept` header REST is asked with. */
export const RUN_DOWNLOADS = [
  { id: 'junit', label: 'JUnit XML', accept: 'application/junit+xml', extension: 'xml' },
  { id: 'json', label: 'JSON', accept: 'application/json', extension: 'json' },
  { id: 'markdown', label: 'Markdown', accept: 'text/markdown', extension: 'md' },
] as const;
export type RunDownloadFormat = (typeof RUN_DOWNLOADS)[number]['id'];

/**
 * Read the query of `GET /api/contracts/{slug}/runs/{number}/download`: one `format`.
 *
 * @param search - The browser's query.
 * @returns The format's `Accept` header and file extension, or why it is refused.
 */
export function pickDownloadFormat(search: URLSearchParams): Picked<(typeof RUN_DOWNLOADS)[number]> {
  const extra = [...search.keys()].find((key) => key !== 'format');
  if (extra) return { ok: false, error: `${extra} is not a parameter of this request.` };
  const format = RUN_DOWNLOADS.find((item) => item.id === search.get('format'));
  if (!format || search.getAll('format').length !== 1) {
    return { ok: false, error: `format must be one of ${RUN_DOWNLOADS.map((item) => item.id).join(', ')}.` };
  }
  return { ok: true, value: format };
}

// --- one run -----------------------------------------------------------------------------------------------------

/** A run as REST sends it, with what the run page reads beyond the Runs tab's row. */
export interface RunFull extends RunRow {
  version_id: string | null;
  spec_ref: string;
  spec_sha256: string;
  profile: string;
  mode: string;
  message: string | null;
  duration_ms: number | null;
}

/** A run in the workspace's history: the run and the contract and project it belongs to. */
export interface WorkspaceRun extends RunFull {
  contract_slug: string;
  contract_name: string;
  project_id: string;
  project_name: string | null;
}

/** One page of the workspace's runs. */
export interface WorkspaceRunPage {
  items: WorkspaceRun[];
  next_cursor: string | null;
}

/** One run, read: the run, its report once finished, and each case's id (by its index in the report). */
export interface RunDetail {
  run: RunFull;
  report: CheckReport | null;
  /** The case id of each report entry, in report order (`null` for a case deleted since). */
  caseIds: (string | null)[];
  /** For a live run (SCT-8.4): what happened to each entry's request, in report order (`null` otherwise). */
  live: (CaseLive | null)[];
}

/**
 * Read `GET …/runs/{n}`.
 *
 * @param body - The BFF's answer (`{ run, report }`).
 * @returns The run, or `null` when the answer is not a run.
 */
export function readRunDetail(body: unknown): RunDetail | null {
  if (!isObject(body) || !isObject(body.run) || typeof body.run.number !== 'number') return null;
  const report = isObject(body.report) ? readReport(body.report) : null;
  const raw = isObject(body.report) && Array.isArray(body.report.exchanges) ? body.report.exchanges : [];
  return {
    run: body.run as unknown as RunFull,
    report,
    caseIds: raw.map((item) => (isObject(item) && typeof item.caseId === 'string' ? item.caseId : null)),
    live: raw.map((item) => readCaseLive(item)),
  };
}

/**
 * A duration, short.
 *
 * @param ms - Milliseconds, or `null` while running.
 * @returns E.g. `320 ms`, `1.4 s`, `2 min 5 s`, or `—`.
 */
export function durationText(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || ms < 0) return '—';
  if (ms < 1000) return `${ms} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  const minutes = Math.floor(ms / 60_000);
  const seconds = Math.round((ms % 60_000) / 1000);
  return seconds ? `${minutes} min ${seconds} s` : `${minutes} min`;
}

/**
 * The spec stamp, short enough for a facts line.
 *
 * @param sha - The SHA-256 of the document checked.
 * @returns E.g. `sha256:7c4e…a1`.
 */
export function shortStamp(sha: string): string {
  return sha && sha.length > 8 ? `sha256:${sha.slice(0, 4)}…${sha.slice(-2)}` : `sha256:${sha || '—'}`;
}

/**
 * The cases column of a run: how many passed of those checked, or the progress while it runs.
 *
 * @param run - The run.
 * @returns E.g. `10 / 14`, `9 / 22` while running.
 */
export function runCasesCell(run: RunRow): string {
  if (run.state === 'running') return `${run.cases_done} / ${run.case_count}`;
  return `${run.counts?.passed ?? 0} / ${run.case_count}`;
}

/**
 * A run's verdict for the history and the run page. Like the contract page's, but a passed run with
 * unchecked cases says how many (`Passed, 3 unchecked`).
 *
 * @param run - The run.
 * @returns The badge.
 */
export function historyVerdict(run: RunRow): VerdictBadge {
  if (run.state === 'running') return { label: 'Running', status: 'running' };
  if (couldNotConnect(run)) return { label: 'Could not connect', status: 'warn' };
  if (run.state === 'error') return { label: 'Could not run', status: 'failed' };
  const unchecked = run.counts?.unchecked ?? 0;
  if (run.verdict === 'failed') return { label: 'Failed', status: 'failed' };
  if (unchecked > 0 || run.verdict === 'unchecked') {
    return { label: run.verdict === 'passed' ? `Passed, ${unchecked} unchecked` : 'Unchecked', status: 'warn' };
  }
  return { label: 'Passed', status: 'passed' };
}

/** The banner over a run: its tone, what happened and what to read next. */
export interface RunBanner {
  tone: 'ok' | 'warn' | 'danger' | 'accent';
  title: string;
  body: string | null;
}

/**
 * The banner at the top of a run's page.
 *
 * @param run - The run.
 * @param report - Its report, once finished.
 * @param previous - The run before it, when read (its verdict is named when it differs).
 * @returns The banner. A run that could not run is never called a failed contract — nor is a live
 *   run whose target never answered: it reads *Could not connect*.
 */
export function runBanner(
  run: RunFull,
  report: CheckReport | null,
  previous: Pick<RunRow, 'state' | 'verdict' | 'version_label'> | null = null,
): RunBanner {
  const version = run.version_label ?? 'the version';
  const live = readRunLive(run.live);
  if (run.state === 'running') {
    return {
      tone: 'accent',
      title: live ? `Sending ${run.cases_done} of ${run.case_count} cases to ${live.target.name}…` : `Checking ${run.cases_done} of ${run.case_count} cases…`,
      body: 'The page follows the run until it ends.',
    };
  }
  if (live && couldNotConnect(run)) {
    return {
      tone: 'warn',
      title: `Could not connect to ${live.target.name}.`,
      body: `${run.error || 'The target did not answer the first request.'} No case was checked, so this run says nothing about the contract.`,
    };
  }
  if (run.state === 'error') {
    return { tone: 'danger', title: 'The run could not finish.', body: run.error || 'apiome-rest stopped the run before every case was checked.' };
  }
  const counts = run.counts ?? {};
  const failed = counts.failed ?? 0;
  const unchecked = counts.unchecked ?? 0;
  const checked = run.case_count;
  const before =
    previous && previous.state === 'complete' && previous.verdict !== run.verdict
      ? ` The previous run, against ${previous.version_label ?? 'another version'}, ${previous.verdict === 'passed' ? 'passed' : previous.verdict === 'failed' ? 'failed' : 'left cases unchecked'}.`
      : '';
  if (live) return liveBanner(run, report, live.target.name, version);
  if (run.verdict === 'failed') {
    return {
      tone: 'danger',
      title: `Failed — ${failed} of ${checked} ${checked === 1 ? 'case does' : 'cases do'} not fit ${version}.`,
      body: `${failedSummary(report)}${before}`.trim() || null,
    };
  }
  if (unchecked > 0 || run.verdict === 'unchecked') {
    return {
      tone: 'warn',
      title: `${unchecked} of ${checked} ${checked === 1 ? 'case was' : 'cases were'} not checked against ${version}.`,
      body: `${uncheckedSummary(report)}${before}`.trim() || null,
    };
  }
  return { tone: 'ok', title: `Passed — every enabled case fits ${version}.`, body: before.trim() || null };
}

/**
 * The banner of a finished live run: what the target answered, not what the cases store.
 *
 * @param run - The run.
 * @param report - Its report.
 * @param target - The target's name.
 * @param version - The version label.
 * @returns The banner. A live run is never compared with the run before it: that one checked stored cases.
 */
function liveBanner(run: RunFull, report: CheckReport | null, target: string, version: string): RunBanner {
  const counts = run.counts ?? {};
  const failed = counts.failed ?? 0;
  const unchecked = counts.unchecked ?? 0;
  const checked = run.case_count;
  const apart = 'A live run does not change the contract’s status.';
  if (run.verdict === 'failed') {
    return {
      tone: 'danger',
      title: `Failed — for ${failed} of ${checked} ${checked === 1 ? 'case' : 'cases'}, what ${target} answers does not fit ${version} or the stored response.`,
      body: `${failedSummary(report)} ${apart}`.trim(),
    };
  }
  if (unchecked > 0 || run.verdict === 'unchecked') {
    return {
      tone: 'warn',
      title: `${unchecked} of ${checked} ${checked === 1 ? 'case was' : 'cases were'} not sent to ${target}, or not answered.`,
      body: `Open a case to read why. ${apart}`,
    };
  }
  return { tone: 'ok', title: `Passed — what ${target} answers fits ${version} and the stored responses.`, body: apart };
}

/** The failed cases' errors, counted, as a sentence. */
function failedSummary(report: CheckReport | null): string {
  if (!report) return '';
  const failing = report.entries.filter((entry) => entry.verdict === 'failed');
  const codes = new Map<string, number>();
  for (const entry of failing) for (const finding of entry.findings) if (!finding.ignored && finding.severity === 'error') codes.set(finding.code, (codes.get(finding.code) ?? 0) + 1);
  const top = [...codes.entries()].sort((a, b) => b[1] - a[1])[0];
  return top ? `The most common error is ${top[0]} (${top[1]}).` : '';
}

/** Why cases were not checked, as a sentence. */
function uncheckedSummary(report: CheckReport | null): string {
  if (!report) return '';
  const reasons = report.entries
    .filter((entry) => entry.verdict === 'unchecked')
    .map((entry) => `${entry.name ?? `Case ${entry.index + 1}`}: ${entry.reason ?? entry.resolution.reason ?? 'not checked'}`);
  return reasons.length ? `${reasons.slice(0, 3).join('; ')}${reasons.length > 3 ? `; and ${reasons.length - 3} more` : ''}.` : '';
}

/** One fact of the stamps line under the banner. */
export interface RunStamp {
  id: string;
  label: string;
  value: string;
}

/**
 * The stamps line: exactly what the run checked, so it can be repeated.
 *
 * @param run - The run.
 * @returns Version, spec stamp, contract revision, trigger, strictness and reading, duration, when —
 *   and, first, the target of a live run (SCT-8.4).
 */
export function runStamps(run: RunFull): RunStamp[] {
  const live = readRunLive(run.live);
  return [
    ...(live
      ? [{ id: 'live', label: 'Live against', value: `${liveTargetText(live)}${live.allowMutating ? ' · requests that change data allowed' : ''}` }]
      : []),
    { id: 'version', label: 'Version', value: run.version_label ?? 'a deleted version' },
    { id: 'stamp', label: 'Spec stamp', value: shortStamp(run.spec_sha256) },
    { id: 'revision', label: 'Contract', value: revisionName(run.revision_number) },
    { id: 'trigger', label: 'Started by', value: runTrigger(run) },
    { id: 'profile', label: 'Checked', value: `${capitalised(run.profile)} · ${run.mode}` },
    { id: 'duration', label: 'Took', value: durationText(run.duration_ms) },
    { id: 'when', label: 'Started', value: formatRunWhen(run.started_at) },
  ];
}

const capitalised = (word: string) => (word ? `${word[0].toUpperCase()}${word.slice(1)}` : word);

/**
 * The tiles of a run: cases by verdict, and disabled ones.
 *
 * @param run - The run.
 * @returns Four tiles (`null` values while it runs).
 */
export function runTiles(run: RunRow): { id: string; label: string; value: number | null }[] {
  const counts = run.counts ?? {};
  const live = run.state === 'complete';
  return [
    { id: 'passed', label: 'Passed', value: live ? (counts.passed ?? 0) : null },
    { id: 'failed', label: 'Failed', value: live ? (counts.failed ?? 0) : null },
    { id: 'unchecked', label: 'Unchecked', value: live ? (counts.unchecked ?? 0) : null },
    { id: 'disabled', label: 'Disabled', value: counts.disabled ?? 0 },
  ];
}

// --- the cases, worst first ------------------------------------------------------------------------------------------

/** The case filters of a run. */
export const RUN_CASE_FILTERS = ['all', 'failed', 'unchecked'] as const;
export type RunCaseFilter = (typeof RUN_CASE_FILTERS)[number];

/** One row of a run's cases. */
export interface RunCaseRow {
  /** The case's index in the run's report. */
  index: number;
  name: string;
  /** `METHOD /path` of the operation it resolved to, else the call it made; for a schema case, its schema. */
  operation: string;
  /** The schema of a schema case (SCT-9.8), which the table groups by; else `null`. */
  schema: string | null;
  /** Whether the version does not have that schema. */
  schemaMissing: boolean;
  verdict: Verdict;
  /** E.g. `2 errors`, `no operation`, `rejected as expected`, `1 ignored`. */
  findings: string;
}

const WORST: Record<Verdict, number> = { failed: 0, unchecked: 1, passed: 2 };

/** The findings cell of a case. */
function findingsCell(entry: ReportEntry): string {
  const live = entry.findings.filter((finding) => !finding.ignored);
  const errors = live.filter((finding) => finding.severity === 'error').length;
  const ignored = entry.findings.length - live.length;
  if (entry.verdict === 'unchecked') {
    if (!entry.schema && !entry.resolution.operation) return 'no operation';
    return entry.unchecked.length ? `${entry.unchecked.length} part${entry.unchecked.length === 1 ? '' : 's'} unchecked` : 'not checked';
  }
  if (missingSchema(live)) return 'schema not in this version';
  // A case the spec must refuse passes because of its errors.
  if (entry.expect === 'invalid' && entry.verdict === 'passed') return 'rejected as expected';
  if (errors) return `${errors} error${errors === 1 ? '' : 's'}`;
  if (ignored) return `${ignored} ignored`;
  const warnings = live.length - errors;
  return warnings ? `${warnings} warning${warnings === 1 ? '' : 's'}` : '—';
}

/**
 * A run's cases, worst first: failed, then unchecked, then passed, each in the contract's order.
 *
 * @param report - The run's report.
 * @returns The rows.
 */
export function runCaseRows(report: CheckReport): RunCaseRow[] {
  return report.entries
    .map((entry) => ({
      index: entry.index,
      name: entry.name ?? `Case ${entry.index + 1}`,
      operation:
        entrySchema(entry) ??
        (entry.resolution.operation
          ? `${entry.resolution.operation.method} ${entry.resolution.operation.path}`
          : `${entry.method ?? ''} ${entry.target ?? ''}`.trim()),
      schema: entrySchema(entry),
      schemaMissing: entry.schema !== null && missingSchema(entry.findings) !== null,
      verdict: entry.verdict,
      findings: findingsCell(entry),
    }))
    .sort((a, b) => WORST[a.verdict] - WORST[b.verdict] || a.index - b.index);
}

/**
 * The rows a case filter keeps.
 *
 * @param rows - Every row.
 * @param filter - The chip.
 * @returns The rows shown.
 */
export function filterRunCases(rows: readonly RunCaseRow[], filter: RunCaseFilter): RunCaseRow[] {
  return filter === 'all' ? [...rows] : rows.filter((row) => row.verdict === filter);
}

/** One group of a run's cases: the calls, or the payloads of one schema. */
export interface RunCaseGroup {
  /** The schema, or `null` for the cases that are requests, responses and traces. */
  schema: string | null;
  /** The group's heading, e.g. `Schema Order`. */
  title: string;
  /** E.g. `1 of 3 failed`, `3 passed`. */
  tally: string;
  /** Whether the version does not have the schema. */
  missing: boolean;
  rows: RunCaseRow[];
}

/** How a group's cases went, its worst verdict first. */
function groupTally(rows: readonly RunCaseRow[]): string {
  for (const verdict of ['failed', 'unchecked'] as const) {
    const hit = rows.filter((row) => row.verdict === verdict).length;
    if (hit) return `${hit} of ${rows.length} ${verdict}`;
  }
  return `${rows.length} passed`;
}

/**
 * A run's cases with its schema cases grouped by schema. The group holding the worst case is first, and
 * inside a group the cases keep their order (worst first).
 *
 * @param rows - The rows, worst first (`runCaseRows`), narrowed or not.
 * @returns The groups; one without a schema case is a single group.
 */
export function groupRunCases(rows: readonly RunCaseRow[]): RunCaseGroup[] {
  const groups = new Map<string | null, RunCaseRow[]>();
  // A Map keeps the order of first sight, and the first row seen of a group is its worst.
  for (const row of rows) groups.set(row.schema, [...(groups.get(row.schema) ?? []), row]);
  return [...groups].map(([schema, members]) => ({
    schema,
    title: schema === null ? 'Requests, responses and traces' : `Schema ${schema}`,
    tally: groupTally(members),
    missing: schema !== null && members.some((row) => row.schemaMissing),
    rows: members,
  }));
}

// --- compare with the previous run -------------------------------------------------------------------------------

/** One case whose verdict changed between two runs. */
export interface ChangedCase {
  name: string;
  /** Its index in the newer run (to open it), or `null` when it is gone. */
  index: number | null;
  from: Verdict | 'absent';
  to: Verdict | 'absent';
}

/** What changed between a run and the one before it. */
export interface RunComparison {
  /** E.g. `#148 against #147`. */
  title: string;
  /** E.g. `3.1.0 compared with 3.0.2 · same contract revision r7`. */
  subtitle: string;
  changed: ChangedCase[];
  /** Cases that kept their verdict. */
  kept: number;
}

/** The key a case is matched by across runs: its id, else its name. */
function caseKeys(detail: RunDetail): Map<string, ReportEntry> {
  const out = new Map<string, ReportEntry>();
  detail.report?.entries.forEach((entry, position) => {
    const id = detail.caseIds[position];
    out.set(id ? `id:${id}` : `name:${entry.name ?? entry.index}`, entry);
  });
  return out;
}

/**
 * Compare a run with the one before it, case by case. A case is the same case when its id is (else
 * its name); one only in either run counts as added or removed.
 *
 * @param current - The run shown.
 * @param previous - The run before it.
 * @returns What changed, worst change first (to failed, then to unchecked, then the rest).
 */
export function compareRuns(current: RunDetail, previous: RunDetail): RunComparison {
  const now = caseKeys(current);
  const before = caseKeys(previous);
  const changed: ChangedCase[] = [];
  let kept = 0;
  for (const [key, entry] of now) {
    const old = before.get(key);
    if (old && old.verdict === entry.verdict) kept += 1;
    else changed.push({ name: entry.name ?? `Case ${entry.index + 1}`, index: entry.index, from: old?.verdict ?? 'absent', to: entry.verdict });
  }
  for (const [key, entry] of before) {
    if (!now.has(key)) changed.push({ name: entry.name ?? `Case ${entry.index + 1}`, index: null, from: entry.verdict, to: 'absent' });
  }
  const rank = (to: ChangedCase['to']) => (to === 'failed' ? 0 : to === 'unchecked' ? 1 : to === 'absent' ? 3 : 2);
  changed.sort((a, b) => rank(a.to) - rank(b.to) || a.name.localeCompare(b.name));
  const a = current.run;
  const b = previous.run;
  const versions = a.version_label === b.version_label ? `both against ${a.version_label ?? 'a deleted version'}` : `${a.version_label ?? 'a deleted version'} compared with ${b.version_label ?? 'a deleted version'}`;
  const revisions =
    a.revision_number === b.revision_number ? `same contract revision ${revisionName(a.revision_number)}` : `contract ${revisionName(b.revision_number)} → ${revisionName(a.revision_number)}`;
  const stamps = a.spec_sha256 === b.spec_sha256 ? ' · same spec stamp' : '';
  return { title: `#${a.number} against #${b.number}`, subtitle: `${versions} · ${revisions}${stamps}`, changed, kept };
}

/** How a side of a change reads. */
export function changeSide(verdict: ChangedCase['from']): string {
  return verdict === 'absent' ? 'Not in the run' : capitalised(verdict);
}

/**
 * Why **Compare with the previous run** cannot be used, if it cannot.
 *
 * @param run - The run.
 * @param previous - The run before it: `undefined` while unknown, `null` when there is none.
 * @returns The reason, or `null`.
 */
export function compareBlocker(run: RunRow, previous: RunRow | null | undefined): string | null {
  if (run.state === 'running') return 'Available when the run ends.';
  if (previous === null) return 'This is the first run of this contract.';
  if (previous !== undefined && previous.state !== 'complete') return 'The run before this one did not finish.';
  return null;
}

/**
 * Why **Download** cannot be used, if it cannot.
 *
 * @param run - The run.
 * @returns The reason, or `null`.
 */
export function downloadBlocker(run: RunRow): string | null {
  if (run.state === 'running') return 'Available when the run ends.';
  if (run.state === 'error') return 'The run did not finish, so it has no report.';
  return null;
}

// --- Run again ------------------------------------------------------------------------------------------------------

/** The strictness choices of **Run again**: the contract's own, or an override. */
export const RUN_AGAIN_PROFILES = ['', 'strict', 'balanced', 'lenient'] as const;
export type RunAgainProfile = (typeof RUN_AGAIN_PROFILES)[number];

/**
 * The command **Run again** is the same as.
 *
 * @param slug - The contract's handle.
 * @param version - The version, or `''` for the one the policy names.
 * @param profile - The strictness override, or `''`.
 * @returns E.g. `apiome contract test --contract mobile-checkout --version 3.1.0 --profile strict`.
 */
export function runAgainCommand(slug: string, version: string, profile: RunAgainProfile): string {
  return `apiome contract test --contract ${slug}${version ? ` --version ${version}` : ''}${profile ? ` --profile ${profile}` : ''}`;
}

// --- the same, from anywhere -----------------------------------------------------------------------------------------

/**
 * The command block of a run's page.
 *
 * @param slug - The contract's handle.
 * @param number - The run.
 * @param version - Its version label (`''` when gone).
 * @param liveTarget - For a live run, its target's slug: the command to run again is then live too.
 * @returns The `apiome` and REST surfaces.
 */
export function runCommandSurfaces(slug: string, number: number, version: string, liveTarget = ''): { id: string; label: string; text: string }[] {
  const again = `${runAgainCommand(slug, version, '')}${liveTarget ? ` --live ${liveTarget}` : ''}`;
  const show = `apiome contract runs show ${slug} ${number} --format junit --out run-${number}.xml`;
  const width = Math.max(again.length, show.length) + 2;
  return [
    { id: 'apiome', label: 'apiome', text: [show, `${again.padEnd(width)}# Run again`].join('\n') },
    {
      id: 'rest',
      label: 'REST',
      text: [
        `GET  /v1/tenants/{tenant}/contracts/${slug}/runs/${number}`,
        `GET  /v1/tenants/{tenant}/contracts/${slug}/runs/${number}   Accept: application/junit+xml`,
        `POST /v1/tenants/{tenant}/contracts/${slug}/runs`,
      ].join('\n'),
    },
  ];
}

/**
 * The command block of the Runs page, for the filters shown.
 *
 * @param state - The filters.
 * @returns The `apiome` and REST surfaces.
 */
export function runsCommandSurfaces(state: Pick<RunsQuery, 'contract' | 'verdict'>): { id: string; label: string; text: string }[] {
  const verdict = state.verdict !== 'all' ? ` --verdict ${state.verdict}` : '';
  const list = `apiome contract runs list ${state.contract || '<contract>'}${verdict}`;
  const record = 'apiome contract test ./contracts --record';
  const width = Math.max(list.length, record.length) + 2;
  const query = new URLSearchParams();
  if (state.contract) query.set('contract', state.contract);
  if (state.verdict !== 'all') query.set('verdict', state.verdict);
  const text = query.toString();
  return [
    { id: 'apiome', label: 'apiome', text: [list, `${record.padEnd(width)}# a CI run shows up here, trigger CLI`].join('\n') },
    { id: 'rest', label: 'REST', text: `GET /v1/tenants/{tenant}/contracts/runs${text ? `?${text}` : ''}` },
  ];
}

/** Re-exported for the pages: a parsed JSON value. */
export type { Json };
