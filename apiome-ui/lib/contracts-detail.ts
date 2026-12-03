/**
 * The model of one saved contract's page — SCT-6.4 (#7406).
 *
 * Everything `/ade/dashboard/contracts/contracts/[slug]` decides without drawing or fetching, built
 * to `docs/mockups/contract-testing/contract.html`:
 *
 * - the address (`?tab=`), the facts line and the verdict tile of each version the policy covers;
 * - the **Cases** table: each case's operation, expectation and last verdict (read from the newest
 *   run's report), the reason a case resolves to no operation, the filters, the pages and a reorder;
 * - the case editor: a stored exchange as the Check page's form and back, sending only what changed;
 * - **Revisions**: what changed between two revisions, as diff lines;
 * - **Settings**: the form, what it changes, and ignore rules with their reason and expiry;
 * - **The same, from anywhere**, and the checks the BFF routes make before calling apiome-rest.
 *
 * Pure: no React, no network.
 */

import { operationHint, type OperationRef, type ReportEntry, readReport } from '@lib/contracts-check';
import {
  EMPTY_FORM,
  buildExchange,
  count,
  isObject,
  type ExchangeForm,
  type Json,
} from '@lib/contracts-check-payload';
import {
  CONTRACTS_LIST_ROUTE,
  MAX_CONTRACT_CASES,
  MAX_LABELS,
  MAX_LABEL_LENGTH,
  MAX_MESSAGE_LENGTH,
  MAX_NAME_LENGTH,
  PROFILES,
  type Picked,
  type PolicyChoice,
} from '@lib/contracts-list';
import { formatRunWhen, policyText, type ContractRef, type ContractRow } from '@lib/contracts-overview';
import { couldNotConnect } from '@lib/contracts-live';
import { caseSchema, missingSchema, payloadBody, payloadForm, schemaCaseOf } from '@lib/contracts-schema-case';

// --- the address -------------------------------------------------------------------------------------

/** The page's tabs, in order. */
export const DETAIL_TABS = ['cases', 'runs', 'revisions', 'settings'] as const;
export type DetailTab = (typeof DETAIL_TABS)[number];

/** How each tab reads. */
export const TAB_LABEL: Record<DetailTab, string> = {
  cases: 'Cases',
  runs: 'Runs',
  revisions: 'Revisions',
  settings: 'Settings',
};

/** The page's state, as the address carries it. */
export interface DetailQuery {
  tab: DetailTab;
  /** What in the address could not be used, worded for a notice (never dropped silently). */
  problems: string[];
}

/**
 * Read the page's address.
 *
 * @param query - The page's search parameters.
 * @returns The tab; an unknown one falls back to **Cases** and says so.
 */
export function readDetailQuery(query: Record<string, string | string[] | undefined>): DetailQuery {
  const problems: string[] = [];
  const raw = query.tab;
  const text = ((Array.isArray(raw) ? raw[0] : raw) ?? '').trim();
  if (Array.isArray(raw)) problems.push('The tab parameter was given more than once; the first one is used.');
  if (text === '' || (DETAIL_TABS as readonly string[]).includes(text)) return { tab: (text || 'cases') as DetailTab, problems };
  problems.push(`There is no tab called “${text.slice(0, 40)}”, so Cases is shown.`);
  return { tab: 'cases', problems };
}

/**
 * A contract's page.
 *
 * @param slug - The contract's handle.
 * @param tab - The tab to open (**Cases** is the default and is left out).
 * @returns The route.
 */
export function contractRoute(slug: string, tab: DetailTab = 'cases'): string {
  const base = `${CONTRACTS_LIST_ROUTE}/${encodeURIComponent(slug)}`;
  return tab === 'cases' ? base : `${base}?tab=${tab}`;
}

// --- what apiome-rest sends ----------------------------------------------------------------------------

/** One ignore rule, as a contract stores it. */
export interface IgnoreRuleDoc {
  /** A rule code or glob, e.g. `response.header.undeclared`. */
  code?: string;
  /** Only at this JSON Pointer glob into the exchange. */
  pointer?: string;
  /** Only in this operation (an operationId, or `METHOD /path`). */
  operation?: string;
  reason: string;
  /** The last day the rule ignores, `YYYY-MM-DD`; none means it never expires. */
  expires?: string;
}

/** The latest revision of a contract's cases. */
export interface RevisionHead {
  number: number | null;
  /** The `ETag` of the cases: a case write sends it back as `If-Match`. */
  content_hash: string | null;
  case_count: number | null;
  created_at?: string | null;
}

/** One saved contract, as `GET …/contracts/{slug}` sends it. */
export interface ContractDetail extends Omit<ContractRow, 'revision'> {
  ignore: IgnoreRuleDoc[];
  consumer: ContractRef | null;
  revision: RevisionHead;
  updated_at?: string | null;
  updated_by_label?: string | null;
}

/** One case of a contract. */
export interface ContractCase {
  id: string;
  position: number;
  /**
   * `exchange`: one exchange; `trace`: a recorded run of an Arazzo workflow; `schema`: a payload checked
   * against a schema (SCT-9.6).
   */
  kind: 'exchange' | 'trace' | 'schema';
  name: string;
  exchange: Json | null;
  trace: Json | null;
  /** A schema case's `apiome.contract.payload/v1` document; `null` for the other kinds. */
  payload?: Json | null;
  expect: string;
  /** The operation picked by hand, or `null` to detect it from the request. */
  operation: Json | null;
  tags: string[];
  enabled: boolean;
  /** JSON Pointers into the exchange whose values were redacted before it was stored. */
  redactions: string[];
}

/** What one case resolves to in the bound version (the answer of a write). */
export interface CaseAdvice {
  id: string | null;
  resolved: boolean;
  outcome: string;
  reason: string;
  operation: Json | null;
}

/** One run of a contract. */
export interface RunRow {
  number: number;
  state: 'running' | 'complete' | 'error';
  verdict: 'passed' | 'failed' | 'unchecked' | null;
  revision_number: number;
  version_label: string | null;
  trigger: string;
  actor_label: string | null;
  counts: Record<string, number>;
  case_count: number;
  cases_done: number;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  /**
   * Set for a live run (SCT-8.4): the verification target its requests were sent to, as REST stores
   * it. Read it with `readRunLive` (`@lib/contracts-live`).
   */
  live?: unknown;
}

/** One version the policy covers, and its newest finished run. */
export interface StatusTarget {
  version_id: string | null;
  version_label: string | null;
  verdict: string;
  run: RunRow | null;
}

/** The contract's latest verdict per version. */
export interface ContractStatus {
  verdict: string;
  targets: StatusTarget[];
}

/** One revision, without its cases. */
export interface RevisionRow {
  number: number;
  content_hash: string;
  case_count: number;
  author_label: string | null;
  message: string | null;
  created_at: string | null;
}

/** One revision with its cases exactly as they were saved. */
export interface Revision extends RevisionRow {
  cases: Json[];
}

// --- the header ------------------------------------------------------------------------------------------

const capitalised = (text: string): string => (text ? text[0].toUpperCase() + text.slice(1) : text);

/**
 * A revision number as the page writes it.
 *
 * @param number - The revision number.
 * @returns E.g. `r7`; `—` before the first revision.
 */
export function revisionName(number: number | null | undefined): string {
  return typeof number === 'number' ? `r${number}` : '—';
}

/** One fact of the line under the header: a quiet label, and an optional strong value after it. */
export interface DetailFact {
  id: string;
  label: string;
  value?: string;
}

/**
 * The facts line: project, policy, how the check reads, owner and the latest revision.
 *
 * @param contract - The contract.
 * @returns The facts, in the mockup's order.
 */
export function contractFacts(contract: ContractDetail): DetailFact[] {
  const facts: DetailFact[] = [
    { id: 'project', label: projectDeleted(contract) ? 'Project deleted' : (contract.project?.name ?? contract.project?.slug ?? '—') },
    { id: 'policy', label: policyText(contract.version_policy) },
    { id: 'reading', label: `${capitalised(contract.profile)} · ${contract.mode} reading` },
  ];
  if (contract.owner_team) facts.push({ id: 'owner', label: 'Owner', value: contract.owner_team.name ?? contract.owner_team.slug ?? '—' });
  if (contract.consumer) facts.push({ id: 'consumer', label: 'Consumer', value: contract.consumer.name ?? contract.consumer.slug ?? '—' });
  if (contract.revision?.number) {
    const when = contract.revision.created_at ? `, ${formatRunWhen(contract.revision.created_at)}` : '';
    facts.push({ id: 'revision', label: 'Revision', value: `${revisionName(contract.revision.number)}${when}` });
  }
  return facts;
}

/**
 * Whether the contract's project is gone (the contract is kept but cannot run).
 *
 * @param contract - The contract.
 * @returns `true` for a deleted project.
 */
export function projectDeleted(contract: Pick<ContractDetail, 'binding' | 'project'>): boolean {
  return contract.binding === 'project-deleted' || contract.project?.deleted === true;
}

/**
 * Why **Run now** cannot be pressed, or `null`.
 *
 * @param contract - The contract.
 * @param cases - Its cases (`null` while they load).
 * @returns The reason, as the button's tooltip says it.
 */
export function runBlocker(contract: ContractDetail, cases: readonly ContractCase[] | null): string | null {
  if (projectDeleted(contract)) return `${contract.project?.name ?? 'The project'} was deleted. This contract is kept but cannot run.`;
  if (cases === null) return 'The cases are still loading.';
  if (cases.length === 0) return 'Add a case first.';
  if (!cases.some((item) => item.enabled)) return 'Every case is disabled. Enable one first.';
  return null;
}

/**
 * How a run went, in a few words.
 *
 * @param run - The run.
 * @returns E.g. `3 of 4 passed`; `Running… 6 / 14` while it checks; the error when it could not run.
 */
export function runTally(run: RunRow): string {
  if (run.state === 'running') return `Running… ${run.cases_done} / ${run.case_count}`;
  if (run.state === 'error') return run.error || 'The run could not finish.';
  return `${run.counts?.passed ?? 0} of ${run.case_count} passed`;
}

/** A run's verdict as a badge. */
export interface VerdictBadge {
  label: string;
  /** The badge status that colours it. */
  status: string;
}

/**
 * A run's verdict, as the Runs tab and the notices read it.
 *
 * @param run - The run.
 * @returns E.g. `Failed 2 / 14`, `Passed`, `Passed, 1 unchecked`, `Running… 6 / 14`.
 */
export function runVerdict(run: RunRow): VerdictBadge {
  if (run.state === 'running') return { label: runTally(run), status: 'running' };
  if (couldNotConnect(run)) return { label: 'Could not connect', status: 'warn' };
  if (run.state === 'error') return { label: 'Could not run', status: 'failed' };
  const unchecked = run.counts?.unchecked ?? 0;
  if (run.verdict === 'failed') return { label: `Failed ${run.counts?.failed ?? 0} / ${run.case_count}`, status: 'failed' };
  if (run.verdict === 'unchecked' || unchecked > 0) {
    return { label: run.verdict === 'passed' ? `Passed, ${unchecked} unchecked` : `Unchecked ${unchecked} / ${run.case_count}`, status: 'warn' };
  }
  return { label: 'Passed', status: 'passed' };
}

/** What started a run, in words. */
const TRIGGER_LABEL: Record<string, string> = {
  manual: 'Manual',
  cli: 'CLI',
  publish: 'On publish',
  schedule: 'Schedule',
  'draft-change': 'Draft change',
};

/**
 * What started a run and who.
 *
 * @param run - The run.
 * @returns E.g. `Manual · ada@example.com`.
 */
export function runTrigger(run: Pick<RunRow, 'trigger' | 'actor_label'>): string {
  const label = TRIGGER_LABEL[run.trigger] ?? run.trigger;
  return run.actor_label ? `${label} · ${run.actor_label}` : label;
}

/** One verdict tile: a version the policy covers. */
export interface StatusTile {
  key: string;
  /** The version label. */
  title: string;
  badge: VerdictBadge;
  /** E.g. `10 of 14 passed · 2026-12-01 10:00 UTC`. */
  detail: string;
  /** The number of the run the tile reads (its page opens from the tile, SCT-6.5), or `null`. */
  run: number | null;
}

/**
 * The verdict tiles under the facts line, one per version the policy covers.
 *
 * @param status - REST's status, or `null` while it loads.
 * @returns The tiles (`[]` for a contract that never ran).
 */
export function statusTiles(status: ContractStatus | null): StatusTile[] {
  return (status?.targets ?? []).map((target, index) => {
    const title = target.version_label ?? 'A deleted version';
    if (!target.run) {
      return { key: `${title}-${index}`, title, badge: { label: 'Not run', status: 'unknown' }, detail: 'No run against this version yet.', run: null };
    }
    return {
      key: `${title}-${target.run.number}`,
      title,
      badge: runVerdict(target.run),
      detail: `${runTally(target.run)} · ${formatRunWhen(target.run.finished_at)}`,
      run: target.run.number,
    };
  });
}

// --- the Cases table ---------------------------------------------------------------------------------------

/** The filters of the Cases toolbar. */
export const CASE_FILTERS = ['all', 'failing', 'unchecked', 'disabled'] as const;
export type CaseFilter = (typeof CASE_FILTERS)[number];

/** How each filter reads. */
export const CASE_FILTER_LABEL: Record<CaseFilter, string> = {
  all: 'All',
  failing: 'Failing',
  unchecked: 'Unchecked',
  disabled: 'Disabled',
};

/** The kinds the Cases toolbar narrows to. */
export const CASE_KIND_FILTERS = ['all', 'exchange', 'schema', 'trace'] as const;
export type CaseKindFilter = (typeof CASE_KIND_FILTERS)[number];

/** How each kind reads in the toolbar. */
export const CASE_KIND_LABEL: Record<CaseKindFilter, string> = {
  all: 'Any kind',
  exchange: 'Requests and responses',
  schema: 'Payloads for a schema',
  trace: 'Workflow traces',
};

/** How many cases the table shows at a time. */
export const CASES_PAGE_SIZE = 25;

/** The newest run's report, by case: what the **Last verdict** column reads. */
export interface RunCases {
  run: RunRow;
  /** Each checked case's report entry, by case id. */
  entries: Map<string, ReportEntry>;
}

/**
 * Read `GET …/runs/{n}`: the run and each checked case's entry.
 *
 * @param body - The BFF's answer (`{ run, report }`).
 * @returns The run's cases, or `null` when the answer is not a finished run.
 */
export function readRunCases(body: unknown): RunCases | null {
  if (!isObject(body) || !isObject(body.run) || !isObject(body.report)) return null;
  const report = readReport(body.report);
  const raw = Array.isArray(body.report.exchanges) ? body.report.exchanges.filter(isObject) : [];
  if (!report) return null;
  const entries = new Map<string, ReportEntry>();
  report.entries.forEach((entry, index) => {
    const id = raw[index]?.caseId;
    if (typeof id === 'string') entries.set(id, entry);
  });
  return { run: body.run as unknown as RunRow, entries };
}

/** An operation as a case's row names it. */
export interface CaseOperation {
  method: string | null;
  /** The path template when the case resolved, else the request's own path. */
  path: string;
  operationId: string | null;
}

const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null);

/** The path of a request: its `path`, else the path of its `url`. */
function requestPath(request: Json): string | null {
  const path = text(request.path);
  if (path) return path;
  const url = text(request.url);
  if (!url) return null;
  try {
    return new URL(url).pathname;
  } catch {
    return url;
  }
}

/**
 * The operation a case's row shows: the one it resolved to, else the one picked by hand, else its
 * request's own method and path.
 *
 * @param item - The case.
 * @param resolved - The operation the bound version matched (from a run or a write), or `null`.
 * @returns The operation, or `null` for a case that names none (a trace, a response on its own).
 */
export function caseOperation(item: ContractCase, resolved: OperationRef | Json | null): CaseOperation | null {
  const from = (raw: Json | OperationRef | null): CaseOperation | null => {
    if (!raw) return null;
    const doc = raw as Json;
    const path = text(doc.path);
    const operationId = text(doc.operationId);
    if (!path && !operationId) return null;
    return { method: text(doc.method)?.toUpperCase() ?? null, path: path ?? '', operationId };
  };
  const hit = from(resolved) ?? from(item.operation);
  if (hit) return hit;
  // An event message (SCT-8.1) names its channel and, maybe, its message.
  const message = item.exchange?.protocol === 'message' && isObject(item.exchange.message) ? item.exchange.message : null;
  if (message) return { method: 'MESSAGE', path: text(message.channel) ?? '', operationId: text(message.messageId) };
  const request = isObject(item.exchange?.request) ? item.exchange.request : null;
  const path = request ? requestPath(request) : null;
  return request && path ? { method: text(request.method)?.toUpperCase() ?? null, path, operationId: null } : null;
}

/** One row of the Cases table, before it is drawn. */
export interface CaseRow {
  item: ContractCase;
  operation: CaseOperation | null;
  /** The schema a schema case names, shown where the others show their operation; else `null`. */
  schema: string | null;
  verdict: VerdictBadge;
  /** Why the case resolves to no operation (or no schema) in the bound version, or `null`. */
  unresolved: string | null;
}

/**
 * A case's last verdict.
 *
 * @param item - The case.
 * @param entry - Its entry in the newest run's report, or `undefined` when that run did not check it.
 * @returns The badge: `Failed · 2 errors`, `Passed · rejected as expected`, `Unchecked`, `Disabled`,
 *   `Not run yet`.
 */
export function caseVerdict(item: ContractCase, entry: ReportEntry | undefined): VerdictBadge {
  if (!item.enabled) return { label: 'Disabled', status: 'disabled' };
  if (!entry) return { label: 'Not run yet', status: 'unknown' };
  if (entry.verdict === 'unchecked') return { label: 'Unchecked', status: 'warn' };
  if (entry.verdict === 'failed' && missingSchema(entry.findings)) return { label: 'Failed · schema missing', status: 'failed' };
  if (entry.verdict === 'passed') {
    return { label: item.expect === 'invalid' ? 'Passed · rejected as expected' : 'Passed', status: 'passed' };
  }
  if (item.expect === 'invalid') return { label: 'Failed · accepted, expected a rejection', status: 'failed' };
  const errors = entry.findings.filter((finding) => finding.severity === 'error' && !finding.ignored).length;
  return { label: errors > 0 ? `Failed · ${count(errors, 'error')}` : 'Failed', status: 'failed' };
}

/**
 * The rows of the Cases table.
 *
 * A write's advice is newer than any run, so it decides whether a case resolves; without it the
 * newest run's entry does.
 *
 * @param cases - The cases, in order.
 * @param run - The newest run's cases, or `null` (no run yet, or still loading).
 * @param advice - What a write of this visit said each case resolves to, by case id.
 * @returns One row per case.
 */
export function caseRows(cases: readonly ContractCase[], run: RunCases | null, advice: ReadonlyMap<string, CaseAdvice>): CaseRow[] {
  return cases.map((item) => {
    const entry = run?.entries.get(item.id);
    const advised = advice.get(item.id);
    const schema = caseSchema(item);
    if (schema !== null) {
      const unresolved = advised ? (advised.resolved ? null : advised.reason) : (missingSchema(entry?.findings ?? [])?.message ?? null);
      return { item, operation: null, schema, verdict: caseVerdict(item, entry), unresolved };
    }
    const resolved = advised ? advised.operation : (entry?.resolution.operation ?? null);
    const unresolved = advised
      ? advised.resolved
        ? null
        : advised.reason || 'No operation matches this case.'
      : entry && entry.resolution.outcome !== 'matched'
        ? entry.resolution.reason || 'No operation matches this case.'
        : null;
    const verdict = advised && !advised.resolved && item.enabled ? { label: 'Unchecked', status: 'warn' } : caseVerdict(item, entry);
    return { item, operation: caseOperation(item, resolved), schema: null, verdict, unresolved };
  });
}

/**
 * The rows a filter and a search keep.
 *
 * @param rows - Every row.
 * @param filter - The chip.
 * @param search - The search box: part of a name, a tag, a path, an operationId or a schema.
 * @param kind - The kind of case to keep.
 * @returns The rows to show, in order.
 */
export function filterCases(rows: readonly CaseRow[], filter: CaseFilter, search: string, kind: CaseKindFilter = 'all'): CaseRow[] {
  const needle = search.trim().toLowerCase();
  return rows.filter((row) => {
    if (filter === 'failing' && row.verdict.status !== 'failed') return false;
    if (filter === 'unchecked' && row.verdict.status !== 'warn') return false;
    if (filter === 'disabled' && row.item.enabled) return false;
    if (kind !== 'all' && row.item.kind !== kind) return false;
    if (!needle) return true;
    const haystack = [row.item.name, ...row.item.tags, row.operation?.path, row.operation?.operationId, row.operation?.method, row.schema];
    return haystack.some((value) => typeof value === 'string' && value.toLowerCase().includes(needle));
  });
}

/**
 * The heading of the verdict column.
 *
 * @param run - The newest run's cases, or `null`.
 * @returns E.g. `Last verdict · 3.1.0`.
 */
export function verdictHeading(run: RunCases | null): string {
  return run?.run.version_label ? `Last verdict · ${run.run.version_label}` : 'Last verdict';
}

/**
 * A note when the newest run checked an older revision than the page shows.
 *
 * @param run - The newest run's cases, or `null`.
 * @param head - The contract's latest revision number.
 * @returns The note, or `null` when the verdicts are of these cases.
 */
export function staleRunNote(run: RunCases | null, head: number | null | undefined): string | null {
  if (!run || typeof head !== 'number' || run.run.revision_number >= head) return null;
  return `Run #${run.run.number} checked revision ${revisionName(run.run.revision_number)}. The cases changed since (${revisionName(head)}): run again for their verdicts.`;
}

/**
 * The case ids after one moves.
 *
 * @param order - Every case id, in order.
 * @param id - The case that moves.
 * @param to - Where it lands (its new index).
 * @returns The new order, or `null` when nothing moves.
 */
export function movedOrder(order: readonly string[], id: string, to: number): string[] | null {
  const from = order.indexOf(id);
  if (from < 0 || to < 0 || to >= order.length || from === to) return null;
  const next = order.filter((item) => item !== id);
  next.splice(to, 0, id);
  return next;
}

// --- the case editor ------------------------------------------------------------------------------------------

/** The longest case name apiome-rest stores. */
export const MAX_CASE_NAME = 200;

/** The most tags a case carries, and the longest one. */
export const MAX_TAGS = 50;
export const MAX_TAG_LENGTH = 100;

/** What a new case can hold: the editor asks first. */
export type NewCaseKind = 'exchange' | 'schema';

/** How the editor asks what a new case holds. */
export const NEW_CASE_KIND_LABEL: Record<NewCaseKind, string> = {
  exchange: 'A request or response',
  schema: 'A payload for a schema',
};

/** What the case editor holds, as typed. */
export interface CaseForm {
  /** What the case holds: `exchange` edits `operation` and `exchange`; `schema` edits `schema` and `payload`. */
  kind: NewCaseKind;
  name: string;
  /** An operationId or `METHOD /path`; `''` detects it from the request. */
  operation: string;
  expect: 'valid' | 'invalid';
  /** Tags, separated by commas. */
  tags: string;
  exchange: ExchangeForm;
  /** A component schema's name or a JSON Pointer; `''` when none is picked. */
  schema: string;
  /** The payload, as text. */
  payload: string;
}

/**
 * An operation hint as the picker holds it.
 *
 * @param hint - `{ operationId }` or `{ method, path }`, or `null`.
 * @returns The operationId, else `METHOD /path`, else `''`.
 */
export function hintText(hint: Json | null): string {
  if (!hint) return '';
  const operationId = text(hint.operationId);
  if (operationId) return operationId;
  const method = text(hint.method);
  const path = text(hint.path);
  return method && path ? `${method.toUpperCase()} ${path}` : '';
}

/**
 * The tags a box holds.
 *
 * @param box - Tags separated by commas.
 * @returns The tags, trimmed, without blanks or repeats.
 */
export function tagsOf(box: string): string[] {
  return [...new Set(box.split(',').map((tag) => tag.trim()).filter(Boolean))];
}

/** Headers as the form's box holds them: one `Name: value` per line. */
function headerLines(raw: unknown): string | null {
  if (raw === undefined || raw === null) return '';
  if (!Array.isArray(raw)) return null;
  const lines: string[] = [];
  for (const pair of raw) {
    if (!isObject(pair) || typeof pair.name !== 'string' || typeof pair.value !== 'string') return null;
    lines.push(`${pair.name}: ${pair.value}`);
  }
  return lines.join('\n');
}

/** A body as the form's box holds it. */
function bodyText(raw: unknown): string | null {
  if (raw === undefined || raw === null) return '';
  if (!isObject(raw)) return null;
  if ('json' in raw) return JSON.stringify(raw.json, null, 2);
  return typeof raw.text === 'string' ? raw.text : null;
}

/** JSON with its keys sorted and empty header lists dropped, so two exchanges compare by content. */
function canonical(value: unknown): string {
  const sorted = (node: unknown): unknown => {
    if (Array.isArray(node)) return node.map(sorted);
    if (!isObject(node)) return node;
    const out: Json = {};
    for (const key of Object.keys(node).sort()) {
      const item = node[key];
      if (item === undefined || item === null) continue;
      if (key === 'headers' && Array.isArray(item) && item.length === 0) continue;
      out[key] = sorted(item);
    }
    return out;
  };
  return JSON.stringify(sorted(value));
}

/**
 * A stored exchange as the Check page's form.
 *
 * The form holds a method, a URL, headers and a JSON or text body per side. An exchange with
 * anything else (another protocol, a binary body, cookies) has no form: it comes back `null` and
 * the editor shows it read-only, so saving the case can never drop what the form could not hold.
 *
 * @param exchange - The case's exchange.
 * @returns The form, or `null` when the form cannot hold the exchange exactly.
 */
export function exchangeForm(exchange: Json | null): ExchangeForm | null {
  if (!exchange) return null;
  if (exchange.protocol !== undefined && exchange.protocol !== 'http') return null;
  const request = exchange.request === undefined ? null : exchange.request;
  const response = exchange.response === undefined ? null : exchange.response;
  if ((request !== null && !isObject(request)) || (response !== null && !isObject(response))) return null;
  const form: ExchangeForm = { ...EMPTY_FORM };
  if (request) {
    const query = Array.isArray(request.query)
      ? request.query.flatMap((pair) => (isObject(pair) && typeof pair.name === 'string' ? [[pair.name, String(pair.value ?? '')]] : []))
      : [];
    const path = text(request.path);
    form.method = text(request.method)?.toUpperCase() ?? 'GET';
    form.url = text(request.url) ?? (path ? `${path}${query.length ? `?${new URLSearchParams(query).toString()}` : ''}` : '');
    const headers = headerLines(request.headers);
    const body = bodyText(request.body);
    if (headers === null || body === null) return null;
    form.requestHeaders = headers;
    form.requestBody = body;
  }
  if (response) {
    const headers = headerLines(response.headers);
    const body = bodyText(response.body);
    if (headers === null || body === null) return null;
    form.status = typeof response.status === 'number' ? String(response.status) : '';
    form.responseHeaders = headers;
    form.responseBody = body;
  }
  // The form must give the exchange back exactly, or it is not the form of this exchange.
  const hint = operationHint(hintText(isObject(exchange.operation) ? exchange.operation : null));
  const rebuilt = buildExchange(form, hint).exchange;
  const same = (side: 'request' | 'response') => canonical(rebuilt?.[side] ?? null) === canonical(exchange[side] ?? null);
  return rebuilt && same('request') && same('response') ? form : null;
}

/** The editor's starting point for a case. */
export interface CaseEditing {
  form: CaseForm;
  /** Whether what the case holds can be edited in the form. */
  formed: boolean;
}

/**
 * What the editor opens with.
 *
 * @param item - The case to edit, or `null` for a new one.
 * @returns The form and whether what the case holds is editable.
 */
export function caseEditing(item: ContractCase | null): CaseEditing {
  if (!item) {
    return {
      form: { kind: 'exchange', name: '', operation: '', expect: 'valid', tags: '', exchange: { ...EMPTY_FORM }, schema: '', payload: '' },
      formed: true,
    };
  }
  const exchange = item.kind === 'exchange' ? exchangeForm(item.exchange) : null;
  const payload = item.kind === 'schema' ? payloadForm(item.payload ?? null) : null;
  return {
    form: {
      kind: item.kind === 'schema' ? 'schema' : 'exchange',
      name: item.name,
      operation: hintText(item.operation),
      expect: item.expect === 'invalid' ? 'invalid' : 'valid',
      tags: item.tags.join(', '),
      exchange: exchange ?? { ...EMPTY_FORM },
      schema: payload?.schema ?? caseSchema(item) ?? '',
      payload: payload?.payload ?? '',
    },
    formed: exchange !== null || payload !== null,
  };
}

/** The problems of the fields every case has. */
function caseFieldProblems(form: CaseForm): string[] {
  const problems: string[] = [];
  if (!form.name.trim()) problems.push('Name the case.');
  else if (form.name.trim().length > MAX_CASE_NAME) problems.push(`A name is at most ${MAX_CASE_NAME} characters.`);
  const tags = tagsOf(form.tags);
  if (tags.length > MAX_TAGS) problems.push(`A case carries at most ${MAX_TAGS} tags.`);
  if (tags.some((tag) => tag.length > MAX_TAG_LENGTH)) problems.push(`A tag is at most ${MAX_TAG_LENGTH} characters.`);
  return problems;
}

/** What saving the editor sends, or why it cannot be saved yet. */
export type CaseSave = { ok: true; body: Json | null } | { ok: false; problems: string[] };

/**
 * The case a new-case form describes, for `POST …/cases`.
 *
 * @param form - The form.
 * @returns The case, or every reason it cannot be saved (in the order of the form).
 */
export function newCaseBody(form: CaseForm): CaseSave {
  if (form.kind === 'schema') {
    const problems = [...caseFieldProblems(form), ...(form.schema ? [] : ['Choose a schema.'])];
    const { body, problem } = payloadBody(form.payload);
    if (problem) problems.push(problem);
    if (problems.length || !body) return { ok: false, problems };
    const tags = tagsOf(form.tags);
    return { ok: true, body: { ...schemaCaseOf({ schema: form.schema, body, name: form.name, expect: form.expect }), ...(tags.length ? { tags } : {}) } };
  }
  const built = buildExchange(form.exchange, operationHint(form.operation));
  const problems = [...caseFieldProblems(form), ...built.problems];
  if (problems.length || !built.exchange) return { ok: false, problems };
  const tags = tagsOf(form.tags);
  return { ok: true, body: { ...built.exchange, name: form.name.trim(), expect: form.expect, ...(tags.length ? { tags } : {}) } };
}

/**
 * What an edit changes, for `PATCH …/cases/{id}`: only the fields that differ from the stored case,
 * so a rename never sends (and never re-redacts) the exchange or the payload.
 *
 * @param item - The stored case.
 * @param form - The form now.
 * @param formed - Whether what the case holds is edited in the form.
 * @returns The changed fields (`null` when nothing changed), or every reason it cannot be saved.
 */
export function caseChanges(item: ContractCase, form: CaseForm, formed: boolean): CaseSave {
  const problems = caseFieldProblems(form);
  const start = caseEditing(item).form;
  const body: Json = {};
  if (form.name.trim() !== item.name) body.name = form.name.trim();
  if (form.expect !== start.expect) body.expect = form.expect;
  if (canonical(tagsOf(form.tags)) !== canonical(item.tags)) body.tags = tagsOf(form.tags);
  if (item.kind === 'schema') {
    if (formed && (form.schema !== start.schema || form.payload !== start.payload)) {
      const before = isObject(item.payload?.body) ? item.payload.body : null;
      const built = payloadBody(form.payload, before);
      if (!form.schema) problems.push('Choose a schema.');
      if (built.problem) problems.push(built.problem);
      // The server keeps the document's name and expectation, or takes the ones sent beside it.
      else body.payload = { schema: form.schema, body: built.body };
    }
    if (problems.length) return { ok: false, problems };
    return { ok: true, body: Object.keys(body).length ? body : null };
  }
  const hint = operationHint(form.operation);
  if (form.operation.trim() !== start.operation) body.operation = hint;
  if (formed && item.kind === 'exchange' && canonical(form.exchange) !== canonical(start.exchange)) {
    const built = buildExchange(form.exchange, hint);
    problems.push(...built.problems);
    if (built.exchange) {
      body.request = built.exchange.request ?? null;
      body.response = built.exchange.response ?? null;
    }
  }
  if (problems.length) return { ok: false, problems };
  return { ok: true, body: Object.keys(body).length ? body : null };
}

/**
 * A copy of a case, for `POST …/cases`.
 *
 * @param item - The case to copy.
 * @param names - The names the contract's cases already have.
 * @returns The new case: the same exchange, trace or payload, expectation, tags and switch, named `… (copy)`.
 */
export function duplicateOf(item: ContractCase, names: readonly string[]): Json {
  const stem = `${item.name} (copy`;
  let name = `${stem})`;
  for (let n = 2; names.includes(name); n += 1) name = `${stem} ${n})`;
  const shared = { name: name.slice(0, MAX_CASE_NAME), tags: item.tags, enabled: item.enabled };
  if (item.kind === 'trace') return { kind: 'trace', trace: item.trace, ...shared };
  if (item.kind === 'schema') {
    // A schema case keeps its name and expectation in its payload document.
    return { kind: 'schema', payload: { ...(item.payload ?? {}), name: shared.name }, tags: item.tags, enabled: item.enabled };
  }
  return { ...(item.exchange ?? {}), ...(item.operation ? { operation: item.operation } : {}), expect: item.expect, ...shared };
}

/**
 * The name of a case as it is sent to be added.
 *
 * @param body - The case. A schema case keeps its name in its payload document.
 * @returns The name.
 */
export function addedCaseName(body: Json): string {
  return text(body.name) ?? (isObject(body.payload) ? text(body.payload.name) : null) ?? 'the case';
}

/**
 * The version a contract's policy names, among the project's versions: what the editor's operation
 * picker lists the operations of.
 *
 * @param policy - `pinned:<version>`, `latest-published` or `every-version`.
 * @param versions - The project's versions, newest first, drafts included.
 * @returns The pinned version, the newest published one, or (for every version) the newest; `null`
 *   when the project has none that fits.
 */
export function boundVersion<T extends { label: string; published: boolean }>(policy: string, versions: readonly T[]): T | null {
  if (policy.startsWith('pinned:')) return versions.find((version) => version.label === policy.slice('pinned:'.length)) ?? null;
  if (policy === 'every-version') return versions[0] ?? null;
  return versions.find((version) => version.published) ?? null;
}

// --- a conflict -------------------------------------------------------------------------------------------------

/** REST's code of a write refused because the cases changed since they were read. */
export const CONFLICT_CODE = 'contracts-contract-precondition-failed';

/** A change that was not saved because someone else saved first. */
export interface Conflict {
  /** What the viewer was doing, e.g. `Your change to “Refund a payment”`. */
  what: string;
  /** Who saved in between, when the newest revision says. */
  by: string | null;
  /** The newest revision's number, when known. */
  revision: number | null;
}

/**
 * The conflict banner's two sentences.
 *
 * @param conflict - The conflict.
 * @returns The title and the body.
 */
export function conflictText(conflict: Conflict): { title: string; body: string } {
  const who = conflict.by ?? 'Someone else';
  const saved = conflict.revision ? `saved revision ${revisionName(conflict.revision)} of this contract` : 'saved this contract';
  return {
    title: `${who} ${saved} while you were editing.`,
    body: `${conflict.what} was not saved, and nothing of theirs was overwritten. Reload to see their cases, then apply yours again.`,
  };
}

// --- Revisions ----------------------------------------------------------------------------------------------------

/** One line of a revision's diff. */
export interface DiffLine {
  kind: 'context' | 'add' | 'del';
  text: string;
}

/** What changed between two revisions. */
export interface RevisionDiff {
  /** E.g. `1 added, 2 edited, reordered`; `No case changed` when the two are the same. */
  summary: string;
  lines: DiffLine[];
}

/** The most lines one case adds to a diff before the rest is counted. */
export const MAX_DIFF_LINES_PER_CASE = 24;

/** A scalar as a diff line prints it. */
function shown(value: unknown): string {
  return typeof value === 'string' ? value : JSON.stringify(value);
}

/** A stored case as `key: value` lines, the exchange flattened to its leaves. */
function caseLines(item: Json): Map<string, string> {
  const lines = new Map<string, string>();
  lines.set('expect', shown(item.expect ?? 'valid'));
  lines.set('enabled', shown(item.enabled !== false));
  const tags = Array.isArray(item.tags) ? item.tags : [];
  if (tags.length) lines.set('tags', `[${tags.join(', ')}]`);
  if (isObject(item.operation)) lines.set('operation', hintText(item.operation));
  const walk = (node: unknown, path: string) => {
    if (Array.isArray(node)) {
      // Header and query lists read by name, so a reordered list is not a change of every line.
      if (node.every((pair) => isObject(pair) && typeof pair.name === 'string' && 'value' in pair)) {
        for (const pair of node as Json[]) lines.set(`${path}.${pair.name as string}`, shown(pair.value));
      } else if (node.length === 0) lines.set(path, '[]');
      else node.forEach((child, index) => walk(child, `${path}[${index}]`));
    } else if (isObject(node)) {
      const keys = Object.keys(node);
      if (keys.length === 0) lines.set(path, '{}');
      for (const key of keys) walk(node[key], path ? `${path}.${key}` : key);
    } else if (node !== undefined) lines.set(path, shown(node));
  };
  const content = item.kind === 'trace' ? { trace: item.trace ?? item.exchange } : (item.exchange ?? {});
  if (isObject(content)) {
    for (const key of Object.keys(content)) {
      if (key === 'name' || key === 'expect' || key === 'operation' || (key === 'protocol' && content[key] === 'http')) continue;
      if (item.kind === 'schema' && key === 'format') continue;
      walk(content[key], key);
    }
  }
  return lines;
}

/** Pair the cases of two revisions: by name, then a renamed case by its unchanged content. */
function pairCases(before: readonly Json[], after: readonly Json[]): { pairs: [Json | null, Json | null][]; moved: boolean } {
  const free = new Set(before.map((_, index) => index));
  const partner: (number | null)[] = after.map((item) => {
    const hit = [...free].find((index) => before[index].name === item.name);
    if (hit !== undefined) free.delete(hit);
    return hit ?? null;
  });
  const content = (item: Json) => canonical({ ...item, name: null });
  partner.forEach((hit, at) => {
    if (hit !== null) return;
    const same = [...free].find((index) => content(before[index]) === content(after[at]));
    if (same !== undefined) {
      free.delete(same);
      partner[at] = same;
    }
  });
  const kept = partner.filter((hit): hit is number => hit !== null);
  const moved = kept.some((hit, index) => index > 0 && hit < kept[index - 1]);
  const pairs: [Json | null, Json | null][] = after.map((item, at) => [partner[at] === null ? null : before[partner[at] as number], item]);
  for (const index of [...free].sort((a, b) => a - b)) pairs.push([before[index], null]);
  return { pairs, moved };
}

/**
 * What changed between two revisions of a contract's cases.
 *
 * @param before - The earlier revision's cases (`[]` for the first revision).
 * @param after - The later revision's cases.
 * @returns The summary and the diff lines: a changed case under its name, `-` what it was and `+`
 *   what it is; an added or removed case with its lines; a reorder as the two orders.
 */
export function revisionDiff(before: readonly Json[], after: readonly Json[]): RevisionDiff {
  const { pairs, moved } = pairCases(before, after);
  const lines: DiffLine[] = [];
  const tally = { added: 0, edited: 0, removed: 0 };
  const capped = (found: DiffLine[]) => {
    const extra = found.length - MAX_DIFF_LINES_PER_CASE;
    lines.push(...found.slice(0, MAX_DIFF_LINES_PER_CASE));
    if (extra > 0) lines.push({ kind: 'context', text: `      … ${count(extra, 'more line')}` });
  };
  for (const [was, is] of pairs) {
    const name = shown((is ?? was)?.name ?? 'Unnamed case');
    if (was && is) {
      const old = caseLines(was);
      const now = caseLines(is);
      const found: DiffLine[] = [];
      if (was.name !== is.name) {
        found.push({ kind: 'del', text: `    name: ${shown(was.name)}` }, { kind: 'add', text: `    name: ${shown(is.name)}` });
      }
      for (const key of new Set([...old.keys(), ...now.keys()])) {
        if (old.get(key) === now.get(key)) continue;
        if (old.has(key)) found.push({ kind: 'del', text: `    ${key}: ${old.get(key)}` });
        if (now.has(key)) found.push({ kind: 'add', text: `    ${key}: ${now.get(key)}` });
      }
      if (found.length === 0) continue;
      tally.edited += 1;
      lines.push({ kind: 'context', text: `  - name: ${name}` });
      capped(found);
    } else {
      const kind = is ? 'add' : 'del';
      tally[is ? 'added' : 'removed'] += 1;
      lines.push({ kind, text: `  - name: ${name}` });
      capped([...caseLines((is ?? was) as Json)].map(([key, value]) => ({ kind, text: `    ${key}: ${value}` })));
    }
  }
  if (moved) {
    const names = (list: readonly Json[]) => list.map((item) => shown(item.name)).slice(0, 12).join(', ') + (list.length > 12 ? ', …' : '');
    lines.unshift({ kind: 'del', text: `  order: ${names(before)}` }, { kind: 'add', text: `  order: ${names(after)}` });
  }
  if (lines.length) lines.unshift({ kind: 'context', text: 'cases:' });
  const parts = [
    tally.added ? `${tally.added} added` : '',
    tally.edited ? `${tally.edited} edited` : '',
    tally.removed ? `${tally.removed} removed` : '',
    moved ? 'reordered' : '',
  ].filter(Boolean);
  return { summary: parts.length ? parts.join(', ') : 'No case changed', lines };
}

/**
 * What a revision's row says changed.
 *
 * @param revision - The revision.
 * @returns Its message, else a sentence with its case count.
 */
export function revisionChange(revision: RevisionRow): string {
  return revision.message?.trim() || `Saved ${count(revision.case_count, 'case')}`;
}

// --- Settings -------------------------------------------------------------------------------------------------------

/** The Settings form, as typed. */
export interface SettingsForm {
  name: string;
  description: string;
  policy: PolicyChoice;
  /** For `pinned`: the version label. */
  version: string;
  profile: string;
  mode: string;
  /** A team id, or `''` for no owner. */
  owner: string;
  /** A consumer id, or `''` for none. */
  consumer: string;
  /** Labels, separated by commas. */
  labels: string;
  ignore: IgnoreRuleDoc[];
}

/** A version policy as the form's choice and pinned version. */
function policyChoice(policy: string): { policy: PolicyChoice; version: string } {
  if (policy.startsWith('pinned:')) return { policy: 'pinned', version: policy.slice('pinned:'.length) };
  return { policy: policy === 'every-version' ? 'every-version' : 'latest-published', version: '' };
}

/** The policy a form names. */
function policyOf(form: Pick<SettingsForm, 'policy' | 'version'>): string {
  return form.policy === 'pinned' ? `pinned:${form.version.trim()}` : form.policy;
}

/**
 * The Settings form of a contract.
 *
 * @param contract - The contract.
 * @returns The form.
 */
export function settingsForm(contract: ContractDetail): SettingsForm {
  return {
    name: contract.name,
    description: contract.description ?? '',
    ...policyChoice(contract.version_policy),
    profile: contract.profile,
    mode: contract.mode,
    owner: contract.owner_team?.id ?? '',
    consumer: contract.consumer?.id ?? '',
    labels: contract.labels.join(', '),
    ignore: contract.ignore.map((rule) => ({ ...rule })),
  };
}

/**
 * Why **Save changes** cannot be pressed, or `null`.
 *
 * @param form - The form.
 * @returns The first problem, in the order the form reads.
 */
export function settingsProblem(form: SettingsForm): string | null {
  if (!form.name.trim()) return 'Name the contract.';
  if (form.name.trim().length > MAX_NAME_LENGTH) return `A name is at most ${MAX_NAME_LENGTH} characters.`;
  if (form.description.length > 5000) return 'A description is at most 5,000 characters.';
  if (form.policy === 'pinned' && !form.version.trim()) return 'Pick the version to pin.';
  if (!(PROFILES as readonly string[]).includes(form.profile)) return 'Choose the strictness.';
  const labels = tagsOf(form.labels);
  if (labels.length > MAX_LABELS) return `A contract carries at most ${MAX_LABELS} labels.`;
  if (labels.some((label) => label.length > MAX_LABEL_LENGTH)) return `A label is at most ${MAX_LABEL_LENGTH} characters.`;
  return null;
}

/**
 * What the form changes, for `PATCH …/contracts/{slug}`: only the fields that differ.
 *
 * @param contract - The contract as read.
 * @param form - The form now.
 * @returns The changed fields, or `null` when there is nothing to save.
 */
export function settingsChanges(contract: ContractDetail, form: SettingsForm): Json | null {
  const start = settingsForm(contract);
  const body: Json = {};
  if (form.name.trim() !== start.name) body.name = form.name.trim();
  if (form.description.trim() !== start.description.trim()) body.description = form.description.trim() || null;
  if (policyOf(form) !== contract.version_policy) body.version_policy = policyOf(form);
  if (form.profile !== start.profile) body.profile = form.profile;
  if (form.mode !== start.mode) body.mode = form.mode;
  if (form.owner !== start.owner) body.owner_team = form.owner || null;
  if (form.consumer !== start.consumer) body.consumer = form.consumer || null;
  if (canonical(tagsOf(form.labels)) !== canonical(contract.labels)) body.labels = tagsOf(form.labels);
  if (canonical(form.ignore) !== canonical(contract.ignore)) body.ignore = form.ignore.map((rule) => ({ ...rule }));
  return Object.keys(body).length ? body : null;
}

// --- ignore rules -----------------------------------------------------------------------------------------------------

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/**
 * A day as the rules print it.
 *
 * @param day - `YYYY-MM-DD`.
 * @returns E.g. `31 Dec 2026`; the text itself when it is not a day.
 */
export function dayText(day: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day);
  const month = match ? MONTHS[Number(match[2]) - 1] : undefined;
  return match && month ? `${Number(match[3])} ${month} ${match[1]}` : day;
}

/**
 * Today, as apiome-rest counts a rule's last day (UTC).
 *
 * @param now - The moment.
 * @returns `YYYY-MM-DD`.
 */
export function today(now: Date = new Date()): string {
  return now.toISOString().slice(0, 10);
}

/** An ignore rule as its row reads. */
export interface RuleText {
  /** The rule code, or `Every finding`. */
  code: string;
  /** `on GET /pets/{id}`, `at /response/headers/*` or `everywhere`. */
  where: string;
  reason: string;
  /** `until 31 Dec 2026`, `expired 20 Nov 2026, findings count again`, or `never expires`. */
  expiry: string;
  /** The rule's last day has passed: it ignores nothing. */
  expired: boolean;
}

/**
 * How an ignore rule reads.
 *
 * @param rule - The rule.
 * @param day - Today, `YYYY-MM-DD`.
 * @returns Its code, where it applies, its reason and its expiry.
 */
export function ruleText(rule: IgnoreRuleDoc, day: string): RuleText {
  const where = [rule.operation ? `on ${rule.operation}` : '', rule.pointer ? `at ${rule.pointer}` : ''].filter(Boolean).join(' ');
  // A rule ignores through its last day; ISO days compare as text.
  const expired = Boolean(rule.expires) && day > (rule.expires as string);
  return {
    code: rule.code ?? 'Every finding',
    where: where || 'everywhere',
    reason: rule.reason,
    expiry: !rule.expires
      ? 'never expires'
      : expired
        ? `expired ${dayText(rule.expires)}, findings count again`
        : `until ${dayText(rule.expires)}`,
    expired,
  };
}

/** Where a new rule applies. */
export type RuleScope = 'everywhere' | 'operation' | 'pointer';

/** The **Add a rule** form, as typed. */
export interface RuleDraft {
  code: string;
  scope: RuleScope;
  /** The operation or the pointer, by `scope`. */
  where: string;
  reason: string;
  /** `YYYY-MM-DD`, or `''` for a rule that never expires. */
  expires: string;
}

/** A blank rule. */
export const EMPTY_RULE: RuleDraft = { code: '', scope: 'everywhere', where: '', reason: '', expires: '' };

/** The longest reason apiome-rest stores. */
export const MAX_REASON_LENGTH = 500;

/**
 * Why a rule cannot be added, or `null`.
 *
 * @param draft - The form.
 * @param day - Today, `YYYY-MM-DD`.
 * @returns The first problem.
 */
export function ruleProblem(draft: RuleDraft, day: string): string | null {
  const where = draft.where.trim();
  if (!draft.code.trim() && (draft.scope === 'everywhere' || !where)) return 'Give the rule code to ignore, or an operation or a place to ignore in.';
  if (draft.scope === 'operation' && !where) return 'Name the operation: an operationId, or a method and path such as GET /pets/{id}.';
  if (draft.scope === 'pointer' && !where.startsWith('/')) return 'The place is a JSON Pointer into the exchange: it starts with “/”.';
  if (!draft.reason.trim()) return 'Every rule needs a reason.';
  if (draft.reason.trim().length > MAX_REASON_LENGTH) return `A reason is at most ${MAX_REASON_LENGTH} characters.`;
  if (draft.expires && !/^\d{4}-\d{2}-\d{2}$/.test(draft.expires)) return 'The last day is a date written YYYY-MM-DD.';
  if (draft.expires && draft.expires < day) return 'That day has passed: the rule would ignore nothing.';
  return null;
}

/**
 * The rule a form describes (call only when {@link ruleProblem} is `null`).
 *
 * @param draft - The form.
 * @returns The rule as a contract stores it.
 */
export function ruleOf(draft: RuleDraft): IgnoreRuleDoc {
  const where = draft.where.trim();
  return {
    ...(draft.code.trim() ? { code: draft.code.trim() } : {}),
    ...(draft.scope === 'operation' ? { operation: where } : {}),
    ...(draft.scope === 'pointer' ? { pointer: where } : {}),
    reason: draft.reason.trim(),
    ...(draft.expires ? { expires: draft.expires } : {}),
  };
}

// --- The same, from anywhere --------------------------------------------------------------------------------------------

/**
 * The page's actions as `apiome contract` commands and REST calls.
 *
 * @param slug - The contract's handle.
 * @param version - The version **Run now** would check (`''` leaves `--version` out).
 * @returns The surfaces of the command block.
 */
export function detailCommandSurfaces(slug: string, version = ''): { id: string; label: string; text: string }[] {
  const run = `apiome contract test --contract ${slug}${version ? ` --version ${version}` : ''}`;
  const pad = (command: string) => command.padEnd(Math.max(run.length, 52) + 4);
  return [
    {
      id: 'apiome',
      label: 'apiome',
      text: [
        `apiome contract show ${slug}`,
        `${pad(run)}# Run now`,
        `${pad(`apiome contract pull ${slug} --out contracts/`)}# edit in your repository…`,
        `${pad(`apiome contract push contracts/${slug}.contract.yaml`)}# …and save a new revision`,
      ].join('\n'),
    },
    {
      id: 'rest',
      label: 'REST',
      text: [
        `GET   /v1/tenants/{tenant}/contracts/${slug}`,
        `PATCH /v1/tenants/{tenant}/contracts/${slug}/cases/{case}   If-Match: "{revision hash}"`,
        `PATCH /v1/tenants/{tenant}/contracts/${slug}`,
        `POST  /v1/tenants/{tenant}/contracts/${slug}/runs`,
      ].join('\n'),
    },
  ];
}

// --- BFF checks -----------------------------------------------------------------------------------------------------------

const HASH = /^[0-9a-f]{64}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/**
 * Whether a value from the URL is a case id.
 *
 * @param id - The path segment.
 * @returns `true` for a lowercase UUID.
 */
export function isCaseId(id: string): boolean {
  return UUID.test(id);
}

/** A JSON object, or the reason a body is not one. */
function objectOf(raw: unknown): Json | null {
  return raw && typeof raw === 'object' && !Array.isArray(raw) ? (raw as Json) : null;
}

/** The `message` and `ifMatch` every case write carries, checked. */
function writeMeta(doc: Json): Picked<{ message: string | null; ifMatch: string | null }> {
  if (doc.message !== undefined && doc.message !== null && (typeof doc.message !== 'string' || doc.message.length > MAX_MESSAGE_LENGTH)) {
    return { ok: false, error: `message must be text of at most ${MAX_MESSAGE_LENGTH} characters.` };
  }
  if (doc.ifMatch !== undefined && doc.ifMatch !== null && (typeof doc.ifMatch !== 'string' || !HASH.test(doc.ifMatch))) {
    return { ok: false, error: 'ifMatch must be a revision hash.' };
  }
  return {
    ok: true,
    value: {
      message: typeof doc.message === 'string' && doc.message.trim() ? doc.message.trim() : null,
      ifMatch: typeof doc.ifMatch === 'string' ? doc.ifMatch : null,
    },
  };
}

/** The fields `PATCH /api/contracts/{slug}` passes to REST. */
const SETTINGS_FIELDS = ['name', 'description', 'version_policy', 'profile', 'mode', 'ignore', 'owner_team', 'consumer', 'labels'] as const;

/**
 * Read the body of `PATCH /api/contracts/{slug}`: a contract's settings.
 *
 * Only REST's own fields pass, each with its type; REST validates the values themselves (a policy,
 * an ignore rule) and answers the refusal the form shows.
 *
 * @param raw - The parsed JSON.
 * @returns The body to send, or the first reason it is refused.
 */
export function pickSettingsBody(raw: unknown): Picked<Json> {
  const doc = objectOf(raw);
  if (!doc) return { ok: false, error: 'The request must be a JSON object.' };
  const extra = Object.keys(doc).find((key) => !(SETTINGS_FIELDS as readonly string[]).includes(key));
  if (extra) return { ok: false, error: `${extra} is not a setting of a contract.` };
  if (Object.keys(doc).length === 0) return { ok: false, error: 'Name at least one setting to change.' };
  for (const key of ['name', 'version_policy', 'profile', 'mode'] as const) {
    if (doc[key] !== undefined && (typeof doc[key] !== 'string' || !(doc[key] as string).trim())) return { ok: false, error: `${key} must be text.` };
  }
  for (const key of ['description', 'owner_team', 'consumer'] as const) {
    if (doc[key] !== undefined && doc[key] !== null && typeof doc[key] !== 'string') return { ok: false, error: `${key} must be text, or null to clear it.` };
  }
  if (doc.labels !== undefined) {
    const labels = doc.labels;
    if (!Array.isArray(labels) || !labels.every((item) => typeof item === 'string' && item.trim() && item.length <= MAX_LABEL_LENGTH)) {
      return { ok: false, error: `labels must be a list of labels of at most ${MAX_LABEL_LENGTH} characters.` };
    }
    if (labels.length > MAX_LABELS) return { ok: false, error: `A contract carries at most ${MAX_LABELS} labels.` };
  }
  if (doc.ignore !== undefined) {
    const rules = doc.ignore;
    if (!Array.isArray(rules) || !rules.every((item) => objectOf(item))) return { ok: false, error: 'ignore must be a list of rules.' };
    if (rules.length > MAX_CONTRACT_CASES) return { ok: false, error: `A contract holds at most ${MAX_CONTRACT_CASES} ignore rules.` };
  }
  return { ok: true, value: doc };
}

/** A case write, checked: REST's body and the revision hash to send as `If-Match`. */
export interface CaseWrite {
  body: Json;
  ifMatch: string | null;
}

/** The fields of a case `PATCH /api/contracts/{slug}/cases/{id}` passes to REST. */
const CASE_FIELDS = ['name', 'expect', 'operation', 'request', 'response', 'payload', 'tags', 'enabled'] as const;

/**
 * Read the body of `PATCH /api/contracts/{slug}/cases/{id}`: the changed fields, the revision's
 * message and the hash the cases were read at.
 *
 * @param raw - The parsed JSON.
 * @returns REST's body and `If-Match`, or the first reason it is refused.
 */
export function pickCaseUpdate(raw: unknown): Picked<CaseWrite> {
  const doc = objectOf(raw);
  if (!doc) return { ok: false, error: 'The request must be a JSON object.' };
  const extra = Object.keys(doc).find((key) => !([...CASE_FIELDS, 'message', 'ifMatch'] as readonly string[]).includes(key));
  if (extra) return { ok: false, error: `${extra} is not a field of a case.` };
  const meta = writeMeta(doc);
  if (!meta.ok) return meta;
  const body: Json = {};
  for (const key of CASE_FIELDS) if (doc[key] !== undefined) body[key] = doc[key];
  if (Object.keys(body).length === 0) return { ok: false, error: 'Name at least one field to change.' };
  if (body.name !== undefined && (typeof body.name !== 'string' || !body.name.trim() || body.name.length > MAX_CASE_NAME)) {
    return { ok: false, error: `name must be text of at most ${MAX_CASE_NAME} characters.` };
  }
  if (body.expect !== undefined && body.expect !== 'valid' && body.expect !== 'invalid') return { ok: false, error: 'expect is valid or invalid.' };
  for (const key of ['operation', 'request', 'response'] as const) {
    if (body[key] !== undefined && body[key] !== null && !objectOf(body[key])) return { ok: false, error: `${key} must be an object, or null to remove it.` };
  }
  if (body.payload !== undefined && !objectOf(body.payload)) return { ok: false, error: 'payload must be an object.' };
  if (body.tags !== undefined && (!Array.isArray(body.tags) || body.tags.length > MAX_TAGS || !body.tags.every((tag) => typeof tag === 'string'))) {
    return { ok: false, error: `tags must be a list of at most ${MAX_TAGS} tags.` };
  }
  if (body.enabled !== undefined && typeof body.enabled !== 'boolean') return { ok: false, error: 'enabled is true or false.' };
  if (meta.value.message) body.message = meta.value.message;
  return { ok: true, value: { body, ifMatch: meta.value.ifMatch } };
}

/**
 * Read the body of `POST /api/contracts/{slug}/cases/reorder`.
 *
 * @param raw - The parsed JSON (`{ order, message?, ifMatch? }`).
 * @returns REST's body and `If-Match`, or why it is refused.
 */
export function pickReorderBody(raw: unknown): Picked<CaseWrite> {
  const doc = objectOf(raw);
  if (!doc) return { ok: false, error: 'The request must be a JSON object.' };
  const extra = Object.keys(doc).find((key) => !['order', 'message', 'ifMatch'].includes(key));
  if (extra) return { ok: false, error: `${extra} is not a field of a reorder.` };
  const order = doc.order;
  if (!Array.isArray(order) || order.length === 0 || order.length > MAX_CONTRACT_CASES || !order.every((id) => typeof id === 'string' && isCaseId(id))) {
    return { ok: false, error: 'order must name every case id of the contract.' };
  }
  if (new Set(order).size !== order.length) return { ok: false, error: 'order names a case more than once.' };
  const meta = writeMeta(doc);
  if (!meta.ok) return meta;
  return { ok: true, value: { body: { order, ...(meta.value.message ? { message: meta.value.message } : {}) }, ifMatch: meta.value.ifMatch } };
}

/**
 * Read the query of `DELETE /api/contracts/{slug}/cases/{id}`: `message` and `ifMatch`.
 *
 * @param search - The browser's query.
 * @returns REST's query and `If-Match`, or why it is refused.
 */
export function pickCaseDelete(search: URLSearchParams): Picked<{ query: string; ifMatch: string | null }> {
  const extra = [...search.keys()].find((key) => !['message', 'ifMatch'].includes(key));
  if (extra) return { ok: false, error: `${extra} is not a parameter of this request.` };
  const meta = writeMeta({ ...(search.has('message') ? { message: search.get('message') } : {}), ...(search.has('ifMatch') ? { ifMatch: search.get('ifMatch') } : {}) });
  if (!meta.ok) return meta;
  const query = meta.value.message ? new URLSearchParams({ message: meta.value.message }).toString() : '';
  return { ok: true, value: { query, ifMatch: meta.value.ifMatch } };
}

/**
 * Read the query of a page of runs or revisions: `limit` and `before`.
 *
 * @param search - The browser's query.
 * @param max - The largest page REST gives.
 * @returns REST's query, or why it is refused.
 */
export function pickPageQuery(search: URLSearchParams, max: number): Picked<string> {
  const extra = [...search.keys()].find((key) => !['limit', 'before'].includes(key));
  if (extra) return { ok: false, error: `${extra} is not a parameter of this request.` };
  const query = new URLSearchParams();
  for (const [key, top] of [['limit', max], ['before', Number.MAX_SAFE_INTEGER]] as const) {
    const value = search.get(key);
    if (value === null) continue;
    if (search.getAll(key).length > 1) return { ok: false, error: `The ${key} parameter is given more than once.` };
    if (!/^\d{1,9}$/.test(value) || Number(value) < 1 || Number(value) > top) {
      return { ok: false, error: key === 'limit' ? `limit must be a number from 1 to ${max}.` : 'before must be a positive number.' };
    }
    query.set(key, value);
  }
  return { ok: true, value: query.toString() };
}

/**
 * Whether a value from the URL is a run or revision number.
 *
 * @param value - The path segment.
 * @returns `true` for a whole number from 1.
 */
export function isSequenceNumber(value: string): boolean {
  return /^[1-9]\d{0,8}$/.test(value);
}
