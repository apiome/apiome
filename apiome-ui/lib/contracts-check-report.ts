/**
 * The report of a payload check and how it reads — SCT-6.2 (#7404), shared since SCT-7.5 (#7416).
 *
 * Pure: the answer of apiome-rest (`apiome.contract.check-report/v1`) as typed entries, the verdict's
 * words, findings grouped by part, and the spec fragment a finding points at. The Check page reads it
 * through `lib/contracts-check.ts`; apiome-browse re-exports this file for **Check a payload** on
 * published API pages, so both show one findings view.
 *
 * Imports are relative: apiome-browse has no `@lib` alias, and its image copies this file and
 * `contracts-check-payload.ts` only.
 */

import { isObject, pointerTokens } from './contracts-check-payload';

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
  /** The JSON Schema keyword that failed, when a schema rule found it (`required`, `type`, …). */
  keyword?: string;
  /** The part of the spec the finding points at, when apiome-rest sent it (a schema check, SCT-9.3). */
  specFragment?: unknown;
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
  /**
   * `matched`, `no-path`, `no-method`, `ambiguous` or `hint-mismatch`; for an event message,
   * `matched`, `no-channel`, `no-message` or `ambiguous`.
   */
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
  /** An event message, checked against an AsyncAPI channel rather than an HTTP operation (SCT-8.1). */
  message: boolean;
  name: string | null;
  method: string | null;
  target: string | null;
  verdict: Verdict;
  expect: string;
  resolution: Resolution;
  /** For a schema case of a run (SCT-9.6): the schema its payload was checked against; else `null`. */
  schema: { name: string | null; pointer: string | null } | null;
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

/** The method the report gives an event message in place of an HTTP verb. */
export const MESSAGE_METHOD = 'MESSAGE';
const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null);

/** Read an operation reference. */
function readOperation(raw: unknown): OperationRef | null {
  if (!isObject(raw)) return null;
  const method = text(raw.method);
  const path = text(raw.path);
  return method && path ? { method: method.toUpperCase(), path, operationId: text(raw.operationId) } : null;
}

/**
 * Read one finding.
 *
 * @param raw - A finding of a report entry.
 * @returns The finding, or `null` when it has no rule code.
 */
export function readFinding(raw: unknown): Finding | null {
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
    ...(text(raw.keyword) ? { keyword: raw.keyword as string } : {}),
    ...(raw.specFragment !== undefined && raw.specFragment !== null ? { specFragment: raw.specFragment } : {}),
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
    const target = isObject(raw.target) ? raw.target : {};
    return [
      {
        index: typeof raw.index === 'number' ? raw.index : position,
        message: raw.protocol === 'message',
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
        schema: raw.kind === 'schema' ? { name: text(target.name), pointer: text(target.pointer) } : null,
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
  if (resolution.operation?.method === MESSAGE_METHOD) {
    return resolution.source === 'hint' ? 'the message it names' : 'matched by its channel, correlation id or payload';
  }
  // A GraphQL call (SCT-8.2) lands on a root field, whose name has no leading slash as an HTTP path has.
  if (resolution.operation && !resolution.operation.path.startsWith('/')) return 'the first field the document calls';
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
export function resultTiles(entry: Pick<ReportEntry, 'findings' | 'unchecked'>): ResultTiles {
  const live = entry.findings.filter((finding) => !finding.ignored);
  return {
    errors: live.filter((finding) => finding.severity === 'error').length,
    warnings: live.filter((finding) => finding.severity === 'warning').length,
    unchecked: entry.unchecked.length,
    ignored: entry.findings.length - live.length,
  };
}

/** Where a finding is: the request, the response, or — for an event message — the message. */
export type FindingSide = 'request' | 'response' | 'message';

/** Findings of one part of the exchange. */
export interface FindingGroup {
  side: FindingSide;
  part: string;
  /** `Response · body`. */
  title: string;
  findings: Finding[];
}

/** The order the parts are drawn in (the mockup's Notes → Failed). */
const PART_ORDER = ['path', 'query', 'header', 'key', 'cookie', 'security', 'status', 'body'];

/** How a part reads in a group's title. */
const PART_LABEL: Record<string, string> = { header: 'headers', cookie: 'cookies' };

/** How each side reads in a group's title. */
const SIDE_LABEL: Record<FindingSide, string> = { request: 'Request', response: 'Response', message: 'Message' };

/**
 * Which side of the exchange a pointer is in.
 *
 * @param pointer - A JSON Pointer into the exchange.
 * @returns `response` for a pointer under `/response`, `message` for one under `/message`, else
 *   `request`.
 */
export function sideOf(pointer: string): FindingSide {
  if (pointer === '/message' || pointer.startsWith('/message/')) return 'message';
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
      // A message's body is its payload.
      title: `${SIDE_LABEL[side]} · ${side === 'message' && finding.part === 'body' ? 'payload' : (PART_LABEL[finding.part] ?? finding.part)}`,
      findings: [],
    };
    group.findings.push(finding);
    groups.set(key, group);
  }
  const rank = (group: FindingGroup) => {
    const part = PART_ORDER.indexOf(group.part);
    return (group.side === 'response' ? 100 : 0) + (part < 0 ? PART_ORDER.length : part);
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
