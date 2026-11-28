/**
 * **Generate a pact from a mock — more sources** (PFX-9.5, #7323): the model of the page's
 * **Use past traffic** and **Build from scenarios** panels (the fourth source, **Keep it current from
 * CI**, is `pact-recording.ts`, PFX-9.6).
 *
 * A recording (PFX-9.3) needs a run. Past traffic reads the capture history instead — one mock
 * version, the consumer, a window and a caller — and scenarios need no traffic at all: a matrix of
 * the spec's operations × the version's mock scenarios, each tick one interaction whose provider
 * state is the scenario. Both go to the same `POST …/pacts/generate` and come back as the same
 * report, so **Captured calls**, the strictness card and the review work unchanged.
 *
 * This module holds what the panels and their `/api/pact/from-mock/{traffic,scenarios}` proxies
 * decide without a component or a network call: the proxies' queries, the readers of REST's two
 * answers, the windows, the caller choices, the ticks and **The same, from anywhere**. A reader
 * returns `null` for an answer it cannot read; nothing here throws.
 */

import { tenantPath, type PactAction } from './pact-commands';
import {
  CALLER_NONE,
  GENERATE_PROXY_PATH,
  MAX_NAME_CHARS,
  MAX_PAIRS,
  isSessionId,
  isZonedInstant,
  type Checked,
  type FieldOverride,
  type Matching,
} from './pact-from-mock';

/** REST paths below `/v1/tenants/{slug}`. */
export const TRAFFIC_PROXY_PATH = 'pact-broker/pacts/generate/traffic';
export const SCENARIOS_PROXY_PATH = 'pact-broker/pacts/generate/scenarios';

/** Where the interactions come from (`ci`: Keep it current from CI, PFX-9.6). */
export const FROM_MOCK_SOURCES = ['record', 'traffic', 'scenarios', 'ci'] as const;
export type FromMockSource = (typeof FROM_MOCK_SOURCES)[number];

/** Whether a value names a source (the page's `?source=`). */
export function isFromMockSource(value: string): value is FromMockSource {
  return (FROM_MOCK_SOURCES as readonly string[]).includes(value);
}

/** The source cards, as the mockup words them (`badge`: the card's tag). */
export const SOURCE_CHOICES: Record<
  FromMockSource,
  { title: string; description: string; badge?: string }
> = {
  record: {
    title: 'Record a session',
    description: 'Start, run your app or its tests against the mock, stop.',
  },
  traffic: {
    title: 'Use past traffic',
    description: 'Pick a window and a caller from the capture history. Nothing to re-run.',
  },
  scenarios: {
    title: 'Build from scenarios',
    description: 'No traffic at all: operations × mock scenarios become interactions.',
  },
  ci: {
    title: 'Keep it current from CI',
    description: 'Every CI run against the mock publishes that build’s pact.',
    badge: 'Set once',
  },
};

/** Captured calls carry no environment label, so the history cannot be narrowed by one. */
export const ENVIRONMENT_UNAVAILABLE =
  'Captured calls carry no environment label yet, so the history cannot be narrowed by one.';

/** Whether a value is a plain JSON object. */
function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** A string field, or `''`. */
function text(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

/** A non-negative whole number field, or `0`. */
function count(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? Math.floor(value) : 0;
}

/** A number with thousands separators: `1,840`. */
function grouped(value: number): string {
  return value.toLocaleString('en-US');
}

// --- the proxies' input ----------------------------------------------------------------------------

/**
 * Check a query against the parameters it may carry.
 *
 * @param params - The browser's query string.
 * @param required - Parameters that must be there (names up to {@link MAX_NAME_CHARS}).
 * @param optional - Parameters that may be, each with its own check.
 * @returns The REST query, or a 400's sentence naming the parameter.
 */
function pickQuery(
  params: URLSearchParams,
  required: readonly string[],
  optional: Record<string, (value: string) => string | null>,
): Checked<URLSearchParams> {
  const query = new URLSearchParams();
  const allowed = [...required, ...Object.keys(optional)];
  for (const [key, value] of params.entries()) {
    if (!allowed.includes(key))
      return {
        ok: false,
        error: `Unsupported parameter ${key}: this read accepts ${allowed.join(', ')}.`,
      };
    if (query.has(key))
      return { ok: false, error: `The ${key} parameter is given more than once.` };
    const problem = optional[key]
      ? optional[key](value)
      : !value || value.length > MAX_NAME_CHARS
        ? `The ${key} parameter is empty or too long.`
        : null;
    if (problem) return { ok: false, error: problem };
    query.set(key, value);
  }
  for (const key of required)
    if (!query.has(key)) return { ok: false, error: `The ${key} parameter is required.` };
  return { ok: true, value: query };
}

/** The parameters the traffic read takes. */
export const TRAFFIC_REQUIRED = ['project', 'version', 'consumer'] as const;

/**
 * Check the traffic proxy's query.
 *
 * @param params - The browser's query string.
 * @returns The REST query, or a 400's sentence naming the parameter.
 */
export function pickTrafficQuery(params: URLSearchParams): Checked<URLSearchParams> {
  const instant = (name: string) => (value: string) =>
    isZonedInstant(value)
      ? null
      : `The ${name} parameter must be an ISO-8601 instant with a time zone.`;
  return pickQuery(params, TRAFFIC_REQUIRED, {
    since: instant('since'),
    until: instant('until'),
    caller: (value) =>
      value === CALLER_NONE || isSessionId(value)
        ? null
        : `The caller parameter must be an API key id or ${CALLER_NONE}.`,
  });
}

/**
 * Check the scenarios proxy's query.
 *
 * @param params - The browser's query string.
 * @returns The REST query, or a 400's sentence naming the parameter.
 */
export function pickScenariosQuery(params: URLSearchParams): Checked<URLSearchParams> {
  return pickQuery(params, ['project', 'version'], {});
}

// --- past traffic ----------------------------------------------------------------------------------

/** The **From** choices of past traffic. */
export const TRAFFIC_WINDOWS = [
  { id: '1h', label: 'Last hour', ms: 60 * 60 * 1000 },
  { id: '24h', label: 'Last 24 hours', ms: 24 * 60 * 60 * 1000 },
  { id: '7d', label: 'Last 7 days', ms: 7 * 24 * 60 * 60 * 1000 },
  { id: 'all', label: 'Everything kept', ms: null },
] as const;
export type TrafficWindow = (typeof TRAFFIC_WINDOWS)[number]['id'];

/** The window the panel opens with, as the mockup does. */
export const DEFAULT_TRAFFIC_WINDOW: TrafficWindow = '24h';

/**
 * The start of a window.
 *
 * @param window - The window's id.
 * @param now - Milliseconds since the epoch, read by the caller (never while rendering).
 * @returns The ISO instant the window starts at, or `undefined` for everything kept.
 */
export function windowSince(window: TrafficWindow, now: number): string | undefined {
  const found = TRAFFIC_WINDOWS.find((item) => item.id === window);
  return found?.ms ? new Date(now - found.ms).toISOString() : undefined;
}

/** One caller of the window: an API key, or no key at all. */
export interface TrafficCaller {
  /** An API key id, or {@link CALLER_NONE}. */
  id: string;
  /** The key's name; `null` for a deleted key or no key. */
  name: string | null;
  calls: number;
}

/** What a past-traffic filter holds. */
export interface TrafficSummary {
  calls: number;
  sessions: number;
  callers: TrafficCaller[];
  /** How many calls one generation reads (the newest). */
  maxCalls: number;
  retentionDays: number | null;
}

/**
 * Read `GET …/pacts/generate/traffic`.
 *
 * @param body - REST's answer.
 * @returns The summary, or `null` when it cannot be read.
 */
export function readTrafficSummary(body: unknown): TrafficSummary | null {
  if (!isObject(body) || typeof body.calls !== 'number') return null;
  const callers = Array.isArray(body.callers) ? body.callers.filter(isObject) : [];
  return {
    calls: count(body.calls),
    sessions: count(body.sessions),
    callers: callers.flatMap((row) =>
      text(row.id)
        ? [{ id: text(row.id), name: text(row.name) || null, calls: count(row.calls) }]
        : [],
    ),
    maxCalls: count(body.max_calls),
    retentionDays: typeof body.retention_days === 'number' ? count(body.retention_days) : null,
  };
}

/**
 * How a caller reads in the **Caller** select.
 *
 * @param caller - The caller.
 * @returns `API key · orders-ui-ci (1,203 calls)`, `No API key (12 calls)`, ….
 */
export function callerLabel(caller: TrafficCaller): string {
  const calls = `${grouped(caller.calls)} ${caller.calls === 1 ? 'call' : 'calls'}`;
  if (caller.id === CALLER_NONE) return `No API key (${calls})`;
  return `API key · ${caller.name ?? 'a deleted key'} (${calls})`;
}

/**
 * The line under the past-traffic filters.
 *
 * @param summary - What the filter holds.
 * @returns `1,840 calls in range · 3 sessions · kept for 7 days`, with the cap when it applies.
 */
export function trafficLine(summary: TrafficSummary): string {
  const parts = [
    `${grouped(summary.calls)} ${summary.calls === 1 ? 'call' : 'calls'} in range`,
    `${grouped(summary.sessions)} ${summary.sessions === 1 ? 'consumer version' : 'consumer versions'}`,
  ];
  if (summary.retentionDays)
    parts.push(`kept for ${summary.retentionDays} ${summary.retentionDays === 1 ? 'day' : 'days'}`);
  if (summary.maxCalls && summary.calls > summary.maxCalls)
    parts.push(`the newest ${grouped(summary.maxCalls)} are used`);
  return parts.join(' · ');
}

// --- scenarios -------------------------------------------------------------------------------------

/** One scenario column. */
export interface MatrixScenario {
  name: string;
  description: string | null;
  builtin: boolean;
  stored: boolean;
}

/** One operation row. */
export interface MatrixOperation {
  /** `<METHOD> <spec path>`. */
  operation: string;
  method: string;
  path: string;
  summary: string | null;
}

/** One operation × scenario pair. */
export interface MatrixCell {
  operation: string;
  scenario: string;
  servable: boolean;
  status: number | null;
  /** How the answer was chosen (the first of a sequence), or `null`. */
  note: string | null;
  /** Why the pair is disabled, when it is. */
  reason: string | null;
}

/** Operations × scenarios of one mocked version. */
export interface ScenarioMatrix {
  defaultScenario: string;
  scenarios: MatrixScenario[];
  operations: MatrixOperation[];
  /** `${operation}\u0000${scenario}` → the cell. */
  cells: Map<string, MatrixCell>;
  operationsTotal: number;
  truncated: boolean;
  /** Why the stored scenarios could not all be read, or `null`. */
  settingsProblem: string | null;
  /** Why the spec could not be read (no operations then), or `null`. */
  specReason: string | null;
}

/**
 * The key of one pair, in {@link ScenarioMatrix.cells} and in the set of ticks.
 *
 * @param operation - `<METHOD> <spec path>`.
 * @param scenario - The scenario.
 * @returns The key.
 */
export function pairKey(operation: string, scenario: string): string {
  return `${operation}\u0000${scenario}`;
}

/**
 * Read `GET …/pacts/generate/scenarios`.
 *
 * @param body - REST's answer.
 * @returns The matrix, or `null` when it cannot be read.
 */
export function readScenarioMatrix(body: unknown): ScenarioMatrix | null {
  if (!isObject(body) || !Array.isArray(body.operations) || !Array.isArray(body.scenarios))
    return null;
  const cells = new Map<string, MatrixCell>();
  for (const raw of Array.isArray(body.cells) ? body.cells.filter(isObject) : []) {
    const cell: MatrixCell = {
      operation: text(raw.operation),
      scenario: text(raw.scenario),
      servable: raw.servable === true,
      status: typeof raw.status === 'number' ? raw.status : null,
      note: text(raw.note) || null,
      reason: text(raw.reason) || null,
    };
    if (cell.operation && cell.scenario) cells.set(pairKey(cell.operation, cell.scenario), cell);
  }
  return {
    defaultScenario: text(body.default_scenario) || 'happy-path',
    scenarios: body.scenarios.filter(isObject).flatMap((row) =>
      text(row.name)
        ? [
            {
              name: text(row.name),
              description: text(row.description) || null,
              builtin: row.builtin === true,
              stored: row.stored === true,
            },
          ]
        : [],
    ),
    operations: body.operations.filter(isObject).flatMap((row) =>
      text(row.operation)
        ? [
            {
              operation: text(row.operation),
              method: text(row.method),
              path: text(row.path),
              summary: text(row.summary) || null,
            },
          ]
        : [],
    ),
    cells,
    operationsTotal: count(body.operations_total),
    truncated: body.truncated === true,
    settingsProblem: text(body.settings_problem) || null,
    specReason: text(body.spec_reason) || null,
  };
}

/**
 * The cell of a pair; a pair the answer does not list is disabled and says so.
 *
 * @param matrix - The matrix.
 * @param operation - The operation.
 * @param scenario - The scenario.
 * @returns The cell.
 */
export function cellOf(matrix: ScenarioMatrix, operation: string, scenario: string): MatrixCell {
  return (
    matrix.cells.get(pairKey(operation, scenario)) ?? {
      operation,
      scenario,
      servable: false,
      status: null,
      note: null,
      reason: 'Apiome did not say whether the mock serves this pair.',
    }
  );
}

/**
 * The ticks the matrix opens with: every operation in the default scenario, where it is servable.
 *
 * @param matrix - The matrix.
 * @returns The ticked pair keys.
 */
export function defaultTicks(matrix: ScenarioMatrix): Set<string> {
  const ticks = new Set<string>();
  for (const row of matrix.operations) {
    if (ticks.size >= MAX_PAIRS) break;
    if (cellOf(matrix, row.operation, matrix.defaultScenario).servable)
      ticks.add(pairKey(row.operation, matrix.defaultScenario));
  }
  return ticks;
}

/**
 * The ticked pairs, in the matrix's order (operations, then scenarios), as REST reads them.
 *
 * @param matrix - The matrix.
 * @param ticks - The ticked pair keys.
 * @returns The pairs; a tick the matrix cannot serve is not sent (it cannot be ticked).
 */
export function tickedPairs(
  matrix: ScenarioMatrix,
  ticks: ReadonlySet<string>,
): Array<{ operation: string; scenario: string }> {
  const pairs: Array<{ operation: string; scenario: string }> = [];
  for (const row of matrix.operations)
    for (const column of matrix.scenarios) {
      const key = pairKey(row.operation, column.name);
      if (ticks.has(key) && cellOf(matrix, row.operation, column.name).servable)
        pairs.push({ operation: row.operation, scenario: column.name });
    }
  return pairs;
}

/**
 * The line under the matrix.
 *
 * @param pairs - How many pairs are ticked.
 * @param disabled - How many pairs the mock cannot serve.
 * @returns `4 interactions. Each scenario becomes the interaction’s provider state.` and the count off.
 */
export function scenarioCountLine(pairs: number, disabled: number): string {
  const ticked = `${pairs} ${pairs === 1 ? 'interaction' : 'interactions'}. Each scenario becomes the interaction’s provider state.`;
  if (!disabled) return ticked;
  return `${ticked} ${disabled} ${disabled === 1 ? 'pair' : 'pairs'} the mock cannot serve ${disabled === 1 ? 'is' : 'are'} marked — choose one to see why.`;
}

/**
 * How many pairs of the matrix the mock cannot serve.
 *
 * @param matrix - The matrix.
 * @returns The count.
 */
export function disabledCount(matrix: ScenarioMatrix): number {
  let disabled = 0;
  for (const row of matrix.operations)
    for (const column of matrix.scenarios)
      if (!cellOf(matrix, row.operation, column.name).servable) disabled += 1;
  return disabled;
}

// --- the same, from anywhere -----------------------------------------------------------------------

/** Why past traffic and scenarios have no command yet. */
export const NO_SOURCE_COMMAND: Record<'traffic' | 'scenarios', string> = {
  traffic:
    'apiome pact record makes a new run; generating from past traffic is the REST request for now.',
  scenarios:
    'apiome pact record makes a new run; building a pact from scenarios is the REST request for now.',
};

/**
 * What the page would do with past traffic or scenarios, for **The same, from anywhere**: the
 * generation request itself (no command generates from these sources yet, and the block says so).
 *
 * @param input - The source, the mock, the consumer and the choices.
 * @returns The action a `CommandBlock` renders.
 */
export function sourceCommandAction(input: {
  source: 'traffic' | 'scenarios';
  project: string;
  version: string;
  consumer: string;
  consumerVersion: string;
  provider: string;
  matching: Matching;
  /** Which response fields (PFX-9.8); `read` is sent as `fields: read`. */
  fields?: 'all' | 'read';
  overrides: FieldOverride[];
  leaveOut: string[];
  since?: string;
  caller?: string;
  pairs?: Array<{ operation: string; scenario: string }>;
  tenant?: string;
}): PactAction {
  const mock = {
    project: input.project.trim() || '<project>',
    version: input.version.trim() || '<version>',
    consumer: input.consumer.trim() || '<consumer>',
    consumer_version: input.consumerVersion.trim() || '<consumer version>',
  };
  const source =
    input.source === 'traffic'
      ? {
          traffic: {
            ...mock,
            ...(input.since ? { since: input.since } : {}),
            ...(input.caller ? { caller: input.caller } : {}),
          },
        }
      : { scenarios: { ...mock, pairs: input.pairs?.length ? input.pairs : [] } };
  return {
    verb: null,
    noCommandReason: NO_SOURCE_COMMAND[input.source],
    rest: {
      method: 'POST',
      path: tenantPath(input.tenant ?? '', `/${GENERATE_PROXY_PATH}`),
      body: {
        ...source,
        ...(input.provider.trim() ? { provider: input.provider.trim() } : {}),
        matching: input.matching,
        ...(input.fields === 'read' ? { fields: 'read' } : {}),
        ...(input.overrides.length ? { overrides: input.overrides } : {}),
        ...(input.leaveOut.length ? { leave_out: input.leaveOut } : {}),
      },
    },
  };
}
