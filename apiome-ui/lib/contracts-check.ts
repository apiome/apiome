/**
 * **Check a payload** — SCT-6.2 (#7404): the model of `/ade/dashboard/contracts/check`.
 *
 * Pure. What the page keeps in the address (project, version, operation, strictness, reading and
 * the payload tab — never a payload), the operations of the chosen version, the body of the check
 * call, the report apiome-rest answers (`apiome.contract.check-report/v1`) and how the page reads
 * it: the verdict, the resolved operation, findings grouped by part with the spec fragment beside
 * what was sent, the marks a body finding leaves in the body editor, and the same check as an
 * `apiome contract check` command, a curl of the REST call and the GitHub Action step.
 *
 * Authority: `docs/mockups/contract-testing/check.html`. The payload itself is read in
 * `lib/contracts-check-payload.ts`.
 */

import { shellLines, shellQuote, type CommandSurface } from '@lib/command-block';
import {
  isObject,
  locatePointer,
  pointerTokens,
  type CheckPayload,
  type Json,
  type OperationHint,
  type PasteSource,
  type TextRange,
} from '@lib/contracts-check-payload';
import { isHandoffKey } from '@lib/contracts-handoff';
import { CONTRACTS_ROUTE } from '@lib/contracts-overview';

// --- the address --------------------------------------------------------------------------------------

/** The page's route. */
export const CHECK_ROUTE = `${CONTRACTS_ROUTE}/check`;

/** The strictness profiles, in the order they are drawn. */
export const PROFILES = ['strict', 'balanced', 'lenient'] as const;
export type Profile = (typeof PROFILES)[number];

/** How a response is read. */
export const MODES = ['provider', 'consumer'] as const;
export type Mode = (typeof MODES)[number];

/** The payload tabs. */
export const SOURCE_TABS = ['form', 'paste', 'upload'] as const;
export type SourceTab = (typeof SOURCE_TABS)[number];

/** How each payload tab reads. */
export const SOURCE_LABEL: Record<SourceTab, string> = {
  form: 'Request and response',
  paste: 'Paste',
  upload: 'Upload',
};

/** What each reading means, for the control's `title`. */
export const MODE_HINT: Record<Mode, string> = {
  provider: 'The response must satisfy the schema',
  consumer: 'The response lists the fields you rely on; missing optional fields are fine',
};

/** The longest project handle, version label or operation the address carries. */
const MAX_PARAM = 300;

/** The page's state, as the address carries it. */
export interface CheckQuery {
  /** The project's handle, or `''`. */
  project: string;
  /** The version label, or `''`. */
  version: string;
  /** An operationId or `METHOD /path`; `''` detects it from the request. */
  operation: string;
  profile: Profile;
  mode: Mode;
  source: SourceTab;
  /** The one-time key of an exchange another page hands over (`@lib/contracts-handoff`). */
  from?: string;
  /** What in the address could not be used, worded for a notice (never dropped silently). */
  problems: string[];
}

/**
 * Read the page's address.
 *
 * @param query - The page's search parameters.
 * @returns The state; an unknown strictness, reading or tab falls back to its default and says so.
 */
export function readCheckQuery(query: Record<string, string | string[] | undefined>): CheckQuery {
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
  const choice = <T extends string>(key: string, values: readonly T[], fallback: T, noun: string): T => {
    const raw = one(key);
    if (raw === '' || (values as readonly string[]).includes(raw)) return (raw || fallback) as T;
    problems.push(`There is no ${noun} called “${raw}”, so ${fallback} is used.`);
    return fallback;
  };
  const from = one('from');
  if (from && !isHandoffKey(from)) problems.push('The from parameter is not a key of an exchange, so nothing is filled in.');
  return {
    ...(isHandoffKey(from) ? { from } : {}),
    project: one('project'),
    version: one('version'),
    operation: one('operation'),
    profile: choice('profile', PROFILES, 'balanced', 'strictness'),
    mode: choice('mode', MODES, 'provider', 'reading'),
    source: choice('source', SOURCE_TABS, 'form', 'payload tab'),
    problems,
  };
}

/**
 * The page's address for a state (defaults left out).
 *
 * @param state - The state.
 * @returns The route.
 */
export function checkRoute(state: Partial<Omit<CheckQuery, 'problems'>> = {}): string {
  const query = new URLSearchParams();
  if (state.project) query.set('project', state.project);
  if (state.project && state.version) query.set('version', state.version);
  if (state.operation) query.set('operation', state.operation);
  if (state.profile && state.profile !== 'balanced') query.set('profile', state.profile);
  if (state.mode && state.mode !== 'provider') query.set('mode', state.mode);
  if (state.source && state.source !== 'form') query.set('source', state.source);
  if (state.from) query.set('from', state.from);
  const rendered = query.toString();
  return rendered ? `${CHECK_ROUTE}?${rendered}` : CHECK_ROUTE;
}

// --- operations ---------------------------------------------------------------------------------------

/** One operation of the chosen version. */
export interface SpecOperation {
  method: string;
  /** The path template, e.g. `/payments/{paymentId}`. */
  path: string;
  operationId: string | null;
  /** What the picker holds and the address carries: the operationId, else `METHOD /path`. */
  value: string;
  /** What the picker reads: `POST /payments · createPayment`. */
  label: string;
}

/** The HTTP methods a path item declares operations under. */
const PATH_METHODS = ['get', 'put', 'post', 'delete', 'options', 'head', 'patch', 'trace', 'query'];

/**
 * The operations of a version's OpenAPI document, in the document's order.
 *
 * An operationId two operations share cannot name either, so those are picked by method and path.
 *
 * @param document - The parsed document.
 * @returns The operations (`[]` for a document with no `paths`).
 */
export function operationsOf(document: unknown): SpecOperation[] {
  if (!isObject(document) || !isObject(document.paths)) return [];
  const found: { method: string; path: string; operationId: string | null }[] = [];
  for (const [path, item] of Object.entries(document.paths)) {
    if (!isObject(item)) continue;
    for (const method of PATH_METHODS) {
      const operation = item[method];
      if (!isObject(operation)) continue;
      const operationId = typeof operation.operationId === 'string' && operation.operationId ? operation.operationId : null;
      found.push({ method: method.toUpperCase(), path, operationId });
    }
  }
  const seen = new Map<string, number>();
  for (const operation of found) {
    if (operation.operationId) seen.set(operation.operationId, (seen.get(operation.operationId) ?? 0) + 1);
  }
  return found.map((operation) => {
    const key = `${operation.method} ${operation.path}`;
    const unique = operation.operationId !== null && seen.get(operation.operationId) === 1;
    return {
      ...operation,
      value: unique ? (operation.operationId as string) : key,
      label: operation.operationId ? `${key} · ${operation.operationId}` : key,
    };
  });
}

/**
 * The operation the picker's text names, as the exchange carries it.
 *
 * @param text - An operationId, or `METHOD /path/{template}` (as `apiome contract check --operation`).
 * @returns The hint, or `null` for an empty text (detect from the request).
 */
export function operationHint(text: string): OperationHint | null {
  const trimmed = text.trim();
  if (!trimmed) return null;
  const match = /^([A-Za-z]+)\s+(\/\S*)$/.exec(trimmed);
  return match ? { method: match[1].toUpperCase(), path: match[2] } : { operationId: trimmed };
}

/**
 * Why the picked operation cannot be used, or `null`.
 *
 * @param text - The picker's text.
 * @param operations - The version's operations, or `null` while they are not known (then anything
 *   is accepted, and apiome-rest decides).
 * @returns One sentence, or `null`.
 */
export function operationProblem(text: string, operations: readonly SpecOperation[] | null): string | null {
  const trimmed = text.trim();
  if (!trimmed || operations === null) return null;
  const hint = operationHint(trimmed);
  const known = operations.some((operation) =>
    hint && 'operationId' in hint
      ? operation.operationId === hint.operationId
      : operation.method === hint?.method && operation.path === hint?.path,
  );
  return known ? null : `This version has no operation called “${trimmed}”. Pick one from the list, or clear the box.`;
}

// --- the check call -----------------------------------------------------------------------------------

/** One ignore rule of this check: a rule code, where it applies, and why. */
export interface IgnoreRule {
  code: string;
  /** Only at this JSON Pointer into the exchange. */
  pointer?: string;
  /** Only in this operation (operationId, or `METHOD /path`). */
  operation?: string;
  reason: string;
}

/** Where an ignore rule applies, as the dialog offers it. */
export type IgnoreScope = 'pointer' | 'operation' | 'everywhere';

/** What the check is made against and how. */
export interface CheckTarget {
  project: string;
  version: string;
  /** The project is a Catalog item. */
  catalog?: boolean;
  profile: Profile;
  mode: Mode;
  ignore: readonly IgnoreRule[];
}

/**
 * The spec reference of a project version.
 *
 * @param project - The project's handle.
 * @param version - The version label (a draft's included).
 * @param catalog - Whether the project is a Catalog item.
 * @returns `project/{slug}/{version}`, or `catalog/{slug}/{version}`.
 */
export function specReference(project: string, version: string, catalog = false): string {
  return `${catalog ? 'catalog' : 'project'}/${project}/${version}`;
}

/**
 * The body of `POST …/contracts/check`.
 *
 * @param target - The version, strictness, reading and ignore rules.
 * @param payload - Exchanges, or raw text with how to read it.
 * @returns The request body.
 */
export function checkBody(target: CheckTarget, payload: CheckPayload): Json {
  return {
    spec: specReference(target.project, target.version, target.catalog),
    ...('exchanges' in payload
      ? { exchanges: { format: 'apiome.contract.exchange/v1', exchanges: payload.exchanges } }
      : { input: payload.input, ...(payload.source ? { source: payload.source } : {}) }),
    profile: target.profile,
    mode: target.mode,
    ...(target.ignore.length ? { ignore: target.ignore.map((rule) => ({ ...rule })) } : {}),
  };
}

// --- the report ---------------------------------------------------------------------------------------

/** An exchange's verdict. */
export type Verdict = 'passed' | 'failed' | 'unchecked';

/** A finding's severity. */
export type Severity = 'error' | 'warning' | 'info';

/** An operation as the report names it. */
export interface OperationRef {
  operationId: string | null;
  method: string;
  path: string;
}

/** One finding (only the fields the page reads). */
export interface Finding {
  code: string;
  severity: Severity;
  part: string;
  exchangePointer: string;
  specPointer: string | null;
  message: string;
  expected?: unknown;
  actual?: unknown;
  ignored: { reason: string; rule: number } | null;
}

/** A part of an exchange that could not be checked. */
export interface UncheckedPart {
  part: string;
  exchangePointer: string;
  reason: string;
}

/** How an exchange was matched to an operation. */
export interface Resolution {
  /** `matched`, `no-path`, `no-method`, `ambiguous` or `hint-mismatch`. */
  outcome: string;
  reason: string;
  /** `request` (found from the method and path) or `hint` (picked by hand). */
  source: string;
  operation: OperationRef | null;
  /** `no-method`: the methods the path has. */
  methods: string[];
  /** `ambiguous`: the operations that tie. */
  candidates: OperationRef[];
}

/** One exchange of the report. */
export interface ReportEntry {
  index: number;
  name: string | null;
  method: string | null;
  target: string | null;
  verdict: Verdict;
  expect: string;
  resolution: Resolution;
  findings: Finding[];
  unchecked: UncheckedPart[];
  /** Why the verdict is what it is, when the report says. */
  reason: string | null;
}

/** The report of one check. */
export interface CheckReport {
  verdict: Verdict;
  /** The version label the check resolved to. */
  versionLabel: string | null;
  byVerdict: Record<Verdict, number>;
  entries: ReportEntry[];
}

const VERDICT_VALUES: readonly string[] = ['passed', 'failed', 'unchecked'];
const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null);

/** Read an operation reference. */
function readOperation(raw: unknown): OperationRef | null {
  if (!isObject(raw)) return null;
  const method = text(raw.method);
  const path = text(raw.path);
  return method && path ? { method: method.toUpperCase(), path, operationId: text(raw.operationId) } : null;
}

/** Read one finding. */
function readFinding(raw: unknown): Finding | null {
  if (!isObject(raw)) return null;
  const code = text(raw.code);
  if (!code) return null;
  const severity = raw.severity === 'warning' || raw.severity === 'info' ? raw.severity : 'error';
  const ignored = isObject(raw.ignored) ? { reason: text(raw.ignored.reason) ?? '', rule: Number(raw.ignored.rule) || 0 } : null;
  return {
    code,
    severity,
    part: text(raw.part) ?? 'exchange',
    exchangePointer: text(raw.exchangePointer) ?? '',
    specPointer: text(raw.specPointer),
    message: text(raw.message) ?? code,
    ...('expected' in raw ? { expected: raw.expected } : {}),
    ...('actual' in raw ? { actual: raw.actual } : {}),
    ignored,
  };
}

/**
 * Read apiome-rest's answer.
 *
 * @param body - The parsed response.
 * @returns The report, or `null` when the answer is not a check report.
 */
export function readReport(body: unknown): CheckReport | null {
  if (!isObject(body) || !Array.isArray(body.exchanges) || !VERDICT_VALUES.includes(body.verdict as string)) return null;
  const entries = body.exchanges.flatMap((raw, position): ReportEntry[] => {
    if (!isObject(raw)) return [];
    const resolution = isObject(raw.resolution) ? raw.resolution : {};
    const request = isObject(raw.request) ? raw.request : {};
    return [
      {
        index: typeof raw.index === 'number' ? raw.index : position,
        name: text(raw.name),
        method: text(request.method),
        target: text(request.target),
        verdict: VERDICT_VALUES.includes(raw.verdict as string) ? (raw.verdict as Verdict) : 'unchecked',
        expect: text(raw.expect) ?? 'valid',
        resolution: {
          outcome: text(resolution.outcome) ?? 'no-path',
          reason: text(resolution.reason) ?? '',
          source: text(resolution.source) ?? 'request',
          operation: readOperation(resolution.operation),
          methods: Array.isArray(resolution.methods) ? resolution.methods.filter((item): item is string => typeof item === 'string') : [],
          candidates: Array.isArray(resolution.candidates)
            ? resolution.candidates.flatMap((item) => readOperation(item) ?? [])
            : [],
        },
        findings: Array.isArray(raw.findings) ? raw.findings.flatMap((item) => readFinding(item) ?? []) : [],
        unchecked: Array.isArray(raw.unchecked)
          ? raw.unchecked.flatMap((item) =>
              isObject(item)
                ? [{ part: text(item.part) ?? 'exchange', exchangePointer: text(item.exchangePointer) ?? '', reason: text(item.reason) ?? '' }]
                : [],
            )
          : [],
        reason: text(raw.reason),
      },
    ];
  });
  const byVerdict: Record<Verdict, number> = { passed: 0, failed: 0, unchecked: 0 };
  for (const entry of entries) byVerdict[entry.verdict] += 1;
  return {
    verdict: body.verdict as Verdict,
    versionLabel: isObject(body.spec) ? text(body.spec.versionLabel) : null,
    byVerdict,
    entries,
  };
}

// --- reading a result -----------------------------------------------------------------------------------

/** How each verdict reads, and the badge status that colours it. */
export const VERDICT_TEXT: Record<Verdict, { label: string; status: string }> = {
  passed: { label: 'Passed', status: 'passed' },
  failed: { label: 'Failed', status: 'failed' },
  unchecked: { label: 'Unchecked', status: 'warn' },
};

/** How each severity reads. */
export const SEVERITY_LABEL: Record<Severity, string> = { error: 'Error', warning: 'Warning', info: 'Note' };

/**
 * An operation as the page names it.
 *
 * @param operation - The operation.
 * @returns Its operationId, else `METHOD /path`.
 */
export function operationName(operation: OperationRef): string {
  return operation.operationId ?? `${operation.method} ${operation.path}`;
}

/**
 * How the operation was found, for the line beside it.
 *
 * @param resolution - The resolution.
 * @returns E.g. `matched by path and method`.
 */
export function resolutionText(resolution: Resolution): string {
  if (resolution.outcome === 'hint-mismatch') return 'the operation you picked; the request points elsewhere';
  return resolution.source === 'hint' ? 'the operation you picked' : 'matched by path and method';
}

/** The four tiles of a result. */
export interface ResultTiles {
  errors: number;
  warnings: number;
  unchecked: number;
  ignored: number;
}

/**
 * Count an exchange's findings for the tiles. An ignored finding counts as ignored only.
 *
 * @param entry - The exchange.
 * @returns Errors, warnings, unchecked parts and ignored findings.
 */
export function resultTiles(entry: ReportEntry): ResultTiles {
  const live = entry.findings.filter((finding) => !finding.ignored);
  return {
    errors: live.filter((finding) => finding.severity === 'error').length,
    warnings: live.filter((finding) => finding.severity === 'warning').length,
    unchecked: entry.unchecked.length,
    ignored: entry.findings.length - live.length,
  };
}

/** Findings of one part of the exchange. */
export interface FindingGroup {
  /** `request` or `response`. */
  side: 'request' | 'response';
  part: string;
  /** `Response · body`. */
  title: string;
  findings: Finding[];
}

/** The order the parts are drawn in (the mockup's Notes → Failed). */
const PART_ORDER = ['path', 'query', 'header', 'cookie', 'security', 'status', 'body'];

/** How a part reads in a group's title. */
const PART_LABEL: Record<string, string> = { header: 'headers', cookie: 'cookies' };

/**
 * Which side of the exchange a pointer is in.
 *
 * @param pointer - A JSON Pointer into the exchange.
 * @returns `response` for a pointer under `/response`, else `request`.
 */
export function sideOf(pointer: string): 'request' | 'response' {
  return pointer.startsWith('/response') ? 'response' : 'request';
}

/**
 * Group an exchange's findings by part: the request's first (path, query, headers, body), then the
 * response's (status, headers, body). Order inside a group is the report's.
 *
 * @param findings - The findings.
 * @returns The groups that hold a finding.
 */
export function groupFindings(findings: readonly Finding[]): FindingGroup[] {
  const groups = new Map<string, FindingGroup>();
  for (const finding of findings) {
    const side = sideOf(finding.exchangePointer);
    const key = `${side}/${finding.part}`;
    const group = groups.get(key) ?? {
      side,
      part: finding.part,
      title: `${side === 'request' ? 'Request' : 'Response'} · ${PART_LABEL[finding.part] ?? finding.part}`,
      findings: [],
    };
    group.findings.push(finding);
    groups.set(key, group);
  }
  const rank = (group: FindingGroup) => {
    const part = PART_ORDER.indexOf(group.part);
    return (group.side === 'request' ? 0 : 100) + (part < 0 ? PART_ORDER.length : part);
  };
  return [...groups.values()].sort((a, b) => rank(a) - rank(b));
}

/** The longest fragment or value a finding shows, in characters. */
const MAX_SHOWN = 600;

/**
 * A value as the finding shows it: JSON, shortened.
 *
 * @param value - Any JSON value.
 * @returns Indented JSON of at most {@link MAX_SHOWN} characters (an ellipsis marks a cut).
 */
export function shownValue(value: unknown): string {
  const rendered = typeof value === 'string' ? JSON.stringify(value) : (JSON.stringify(value, null, 2) ?? String(value));
  return rendered.length > MAX_SHOWN ? `${rendered.slice(0, MAX_SHOWN)}…` : rendered;
}

/**
 * The fragment of the spec a finding points at.
 *
 * A pointer to a keyword (`…/properties/amount/type`) shows the schema that holds it, named by its
 * property — `"amount": { "type": "integer" }` — because the keyword's value alone says too little.
 *
 * @param document - The version's parsed OpenAPI document, or `null` when it could not be read.
 * @param specPointer - The finding's JSON Pointer into the spec.
 * @returns The fragment as text, or `null` when the document does not hold the pointer.
 */
export function specFragment(document: unknown, specPointer: string | null): string | null {
  if (!specPointer || !isObject(document)) return null;
  const tokens = pointerTokens(specPointer);
  const walk = (count: number): unknown => {
    let node: unknown = document;
    for (const token of tokens.slice(0, count)) {
      if (Array.isArray(node)) node = node[Number(token)];
      else if (isObject(node)) node = node[token];
      else return undefined;
    }
    return node;
  };
  let depth = tokens.length;
  let node = walk(depth);
  // A keyword's own value (a type name, a number, a `required` list) is shown with its schema.
  if (depth > 0 && (node === undefined || !isObject(node))) {
    depth -= 1;
    node = walk(depth);
  }
  if (node === undefined) return null;
  const name = depth > 0 ? tokens[depth - 1] : null;
  const named = name !== null && depth > 1 && tokens[depth - 2] === 'properties';
  return named ? `${JSON.stringify(name)}: ${shownValue(node)}` : shownValue(node);
}

/** One mark in a body editor. */
export interface BodyMarker extends TextRange {
  severity: Severity;
  message: string;
}

/**
 * The marks an exchange's body findings leave in a body editor.
 *
 * @param bodyText - The body as it is in the editor (JSON).
 * @param findings - The exchange's findings.
 * @param side - Which body the editor holds.
 * @returns One mark per live body finding of that side that the text still holds.
 */
export function bodyMarkers(bodyText: string, findings: readonly Finding[], side: 'request' | 'response'): BodyMarker[] {
  const prefix = `/${side}/body/json`;
  return findings.flatMap((finding) => {
    if (finding.ignored || !finding.exchangePointer.startsWith(prefix)) return [];
    const range = locatePointer(bodyText, finding.exchangePointer.slice(prefix.length));
    return range ? [{ ...range, severity: finding.severity, message: `${finding.message} (${finding.code})` }] : [];
  });
}

/**
 * The ignore rule a finding and a scope make.
 *
 * @param finding - The finding.
 * @param scope - Only at the finding's pointer, anywhere in its operation, or everywhere.
 * @param operation - The exchange's resolved operation, or `null`.
 * @param reason - Why the finding does not matter.
 * @returns The rule.
 */
export function ignoreRule(finding: Finding, scope: IgnoreScope, operation: OperationRef | null, reason: string): IgnoreRule {
  return {
    code: finding.code,
    ...(scope === 'pointer' && finding.exchangePointer ? { pointer: finding.exchangePointer } : {}),
    ...(scope === 'operation' && operation ? { operation: operationName(operation) } : {}),
    reason: reason.trim(),
  };
}

// --- the same, from anywhere ----------------------------------------------------------------------------

/** What the command block is built from. Never a payload: only what names the check. */
export interface CommandState {
  project: string;
  version: string;
  /** The project is a Catalog item. */
  catalog?: boolean;
  operation: string;
  profile: Profile;
  mode: Mode;
  ignore: readonly IgnoreRule[];
  /** The file the payload would be read from, e.g. `exchange.json` or the uploaded file's name. */
  file: string;
  /** How the file is read, when it is not detected as exchange JSON. */
  from: PasteSource | null;
}

/** The exit codes line under the `apiome` command. */
export const EXIT_CODES = 'Exit 0 passed · 9 failed · 8 unchecked with --fail-on-unchecked.';

/**
 * The file a payload tab stands for in the command.
 *
 * @param source - What the payload is.
 * @param uploaded - The uploaded file's name, when there is one.
 * @returns The file name.
 */
export function commandFile(source: PasteSource | null, uploaded: string | null): string {
  if (uploaded && !/\s/.test(uploaded) && !/ files$/.test(uploaded)) return uploaded;
  if (source === 'curl') return 'request.curl';
  if (source === 'http') return 'exchange.http';
  if (source === 'har') return 'capture.har';
  return 'exchange.json';
}

/**
 * The same check on each surface a pipeline uses.
 *
 * @param state - What names the check.
 * @returns The `apiome` command, a curl of the REST call and the GitHub Action step.
 */
export function checkCommandSurfaces(state: CommandState): CommandSurface[] {
  const project = state.project || '<project>';
  const version = state.version || '<version>';
  const scoped = state.ignore.filter((rule) => rule.pointer || rule.operation);
  const args = [
    `--${state.catalog ? 'catalog' : 'project'} ${shellQuote(project)} --version ${shellQuote(version)}`,
    ...(state.from && state.from !== 'json' ? [`--from ${state.from}`] : []),
    ...(state.operation ? [`--operation ${shellQuote(state.operation)}`] : []),
    `--profile ${state.profile} --mode ${state.mode}`,
    ...state.ignore.map((rule) => `--ignore ${shellQuote(`${rule.code}:${rule.reason}`)}`),
  ];
  const raw = state.from !== null && state.from !== 'json';
  // The payload is named, never printed: the file's contents go where the placeholder is.
  const body = [
    `{"spec":${JSON.stringify(specReference(project, version, state.catalog))}`,
    raw ? `"input":<the text of ${state.file}, as a JSON string>,"source":"${state.from}"` : `"exchanges":<the contents of ${state.file}>`,
    `"profile":"${state.profile}","mode":"${state.mode}"`,
    ...(state.ignore.length ? [`"ignore":${JSON.stringify(state.ignore)}`] : []),
  ].join(',') + '}';
  return [
    {
      id: 'apiome',
      label: 'apiome',
      text: shellLines(`apiome contract check ${shellQuote(state.file)}`, args),
      notes: [
        EXIT_CODES,
        ...(scoped.length
          ? ['--ignore takes a rule code and a reason: here it ignores the rule everywhere, not only where this page does.']
          : []),
      ],
    },
    {
      id: 'curl',
      label: 'curl',
      text: shellLines('curl -X POST "$APIOME_BASE_URL/v1/tenants/$APIOME_TENANT_ID/contracts/check"', [
        '-H "Authorization: Bearer $APIOME_API_KEY"',
        '-H "Content-Type: application/json"',
        '-d @check.json',
      ]),
      notes: [`check.json: ${body}`],
    },
    {
      id: 'action',
      label: 'GitHub Action',
      text: [
        '- uses: apiome/apiome/contract-action@main',
        '  with:',
        '    path: contracts',
        `    version: ${version}`,
        `    profile: ${state.profile}`,
        '    api-key: ${{ secrets.APIOME_CONTRACTS_KEY }}',
        '    tenant: {tenant}',
      ].join('\n'),
      notes: ['The action runs contract files. Save this check as a contract case, keep the file in contracts/, and it runs on every pull request.'],
    },
  ];
}

// --- Save as a contract case ---------------------------------------------------------------------------

/** The longest case name apiome-rest stores. */
export const MAX_CASE_NAME = 200;

/**
 * The name a case starts with.
 *
 * @param entry - The checked exchange.
 * @returns The exchange's own name, else its operation, else its method and target.
 */
export function defaultCaseName(entry: ReportEntry): string {
  if (entry.name) return entry.name;
  if (entry.resolution.operation) return operationName(entry.resolution.operation);
  return [entry.method, entry.target].filter(Boolean).join(' ') || 'A checked exchange';
}

/**
 * The case a checked exchange is saved as.
 *
 * @param exchange - The exchange as it was sent to the check.
 * @param name - The case's name.
 * @param expect - `valid`, or `invalid` when the spec must reject the payload.
 * @returns The case for `POST …/contracts/{slug}/cases`.
 */
export function caseOf(exchange: Json, name: string, expect: 'valid' | 'invalid'): Json {
  return { ...exchange, name: name.trim(), expect };
}
