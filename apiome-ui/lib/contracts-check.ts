/**
 * **Check a payload** — SCT-6.2 (#7404): the model of `/ade/dashboard/contracts/check`.
 *
 * Pure. What the page keeps in the address (project, version, operation, strictness, reading and
 * the payload tab — never a payload), the operations of the chosen version, the body of the check
 * call, the report apiome-rest answers (`apiome.contract.check-report/v1`) and how the page reads
 * it: the verdict, the resolved operation, findings grouped by part with the spec fragment beside
 * what was sent (`lib/contracts-check-report.ts`), the marks a body finding leaves in the body
 * editor, and the same check as an `apiome contract check` command, a curl of the REST call and the
 * GitHub Action step.
 *
 * Authority: `docs/mockups/contract-testing/check.html`. The payload itself is read in
 * `lib/contracts-check-payload.ts`.
 */

import { shellLines, shellQuote, type CommandSurface } from '@lib/command-block';
import { operationName, type Finding, type OperationRef, type ReportEntry, type Severity } from '@lib/contracts-check-report';
import {
  isObject,
  locatePointer,
  type CheckPayload,
  type Json,
  type OperationHint,
  type PasteSource,
  type TextRange,
} from '@lib/contracts-check-payload';
import { isHandoffKey } from '@lib/contracts-handoff';
import { CONTRACTS_ROUTE } from '@lib/contracts-overview';

// The report and how it reads are shared with apiome-browse (SCT-7.5).
export * from '@lib/contracts-check-report';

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

/** What a payload is checked against: an operation of the version, or one schema of it (SCT-9.5). */
export const AGAINST = ['operation', 'schema'] as const;
export type Against = (typeof AGAINST)[number];

/** How each choice reads. */
export const AGAINST_LABEL: Record<Against, string> = { operation: 'An operation', schema: 'A schema' };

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
  /**
   * What the payload is checked against (SCT-9.5); `''` when the address does not say, and the page
   * chooses: an operation, or a schema for a version with no operations.
   */
  against: Against | '';
  /** The schema picked under **A schema**: its key in the version, or a whole `registry/…` reference. */
  schema: string;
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
  const againstRaw = one('against');
  const against = (AGAINST as readonly string[]).includes(againstRaw) ? (againstRaw as Against) : '';
  if (againstRaw && !against) problems.push(`A payload is checked against an operation or a schema, not “${againstRaw}”.`);
  if (from && !isHandoffKey(from)) problems.push('The from parameter is not a key of an exchange, so nothing is filled in.');
  return {
    ...(isHandoffKey(from) ? { from } : {}),
    project: one('project'),
    version: one('version'),
    operation: one('operation'),
    profile: choice('profile', PROFILES, 'balanced', 'strictness'),
    mode: choice('mode', MODES, 'provider', 'reading'),
    source: choice('source', SOURCE_TABS, 'form', 'payload tab'),
    against,
    schema: one('schema'),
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
  if (state.against) query.set('against', state.against);
  if (state.against === 'schema' && state.schema) query.set('schema', state.schema);
  if (state.operation && state.against !== 'schema') query.set('operation', state.operation);
  if (state.profile && state.profile !== 'balanced') query.set('profile', state.profile);
  if (state.mode && state.mode !== 'provider') query.set('mode', state.mode);
  if (state.source && state.source !== 'form' && state.against !== 'schema') query.set('source', state.source);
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
 * The named schemas of a version's OpenAPI document, in the document's order.
 *
 * @param document - The parsed document.
 * @returns The names under `components.schemas` (`definitions` in Swagger 2.0); `[]` without any.
 */
export function schemaNamesOf(document: unknown): string[] {
  if (!isObject(document)) return [];
  const components = isObject(document.components) ? document.components.schemas : document.definitions;
  return isObject(components) ? Object.keys(components) : [];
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
  /** Only in a payload checked against this schema (a component's name; SCT-9.2). */
  schema?: string;
  reason: string;
}

/** Where an ignore rule applies, as the dialog offers it. */
export type IgnoreScope = 'pointer' | 'operation' | 'schema' | 'everywhere';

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

// --- reading a result in the editor --------------------------------------------------------------------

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
 * @param scope - Only at the finding's pointer, anywhere in its operation or its schema, or everywhere.
 * @param operation - The exchange's resolved operation, or `null`.
 * @param reason - Why the finding does not matter.
 * @param schema - The schema's name, for a payload checked against a schema.
 * @returns The rule.
 */
export function ignoreRule(
  finding: Finding,
  scope: IgnoreScope,
  operation: OperationRef | null,
  reason: string,
  schema: string | null = null,
): IgnoreRule {
  return {
    code: finding.code,
    ...(scope === 'pointer' && finding.exchangePointer ? { pointer: finding.exchangePointer } : {}),
    ...(scope === 'operation' && operation ? { operation: operationName(operation) } : {}),
    ...(scope === 'schema' && schema ? { schema } : {}),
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
  if (source === 'message') return 'messages.json';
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
