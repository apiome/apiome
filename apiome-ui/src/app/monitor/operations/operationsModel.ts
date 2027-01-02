/**
 * The Operations page's arithmetic (OPS-1.8, #8179): React-free and DOM-free.
 *
 * What the page shows is worked out here from what the monitor API answered (OPS-1.6, #8177), so
 * the parts a reader cannot check by eye are unit-tested directly
 * (`tests/monitor-operations-model.test.ts`):
 *
 * - **the address**: which range, zoom and comparison a copied address opens ({@link parseView},
 *   {@link viewSearch});
 * - **what is asked for**: the query of a view, and how often it is asked again
 *   ({@link viewQuery}, {@link refreshEvery});
 * - **the key figures** and their change against the period before ({@link keyFigures});
 * - **the sections** and their panels ({@link OPERATIONS_SECTIONS});
 * - **Machines and storage, and Safety net** (OPS-1.10, #8181): which disk the forecast is of, the
 *   30 nights of backups with the missed ones, and the certificates that end soon
 *   ({@link diskToForecast}, {@link backupNights}, {@link certificateRows});
 * - **the alert rules** (OPS-1.20, #8193): which of them are off target at the end of the range
 *   ({@link alertsFigure});
 * - **the tables** (OPS-1.21, #8194): the slowest routes, the statements that take the most database
 *   time, and the containers ({@link routeRows}, {@link statementRows}, {@link containerRows});
 * - **the track record** (OPS-1.18, #8191): its figures, its 90 days and how many of them are
 *   recorded, the deploys of each week and the incidents ({@link recordFigures}, {@link recordDays},
 *   {@link recordCoverage}, {@link deployWeeks}, {@link incidentRows});
 * - **product use** (OPS-1.19, #8192): its five figures, how old the count is, the sign-up steps with
 *   the biggest loss named, and free workspaces by projects used ({@link productFigures},
 *   {@link countAge}, {@link productCountLine}, {@link signUpSteps}, {@link freePlanUse});
 * - **the states**: a metrics database that is down, a PostgreSQL that does not answer, a service
 *   that is not being collected, no worker answering ({@link metricsDatabaseDown},
 *   {@link databaseState}, {@link servicesNotCollected}, {@link noWorkerSince}).
 *
 * The design is `docs/mockups/ops-dashboard/index.html`: same panels, order and words.
 */

import {
  NO_READING,
  OPS_FORMAT,
  forecast,
  isReading,
  type HealthLevel,
  type HealthRow,
  type MultipleItem,
  type OpsEvent,
  type OpsUnit,
  type PanelSpan,
  type Reading,
  type TimeSeries,
  type TimeSpan,
} from '@/app/components/ui/opsCharts';
import type { ChartSeriesTone } from '@/app/components/ui/mcp/charts/chartTokens';

// ---------------------------------------------------------------------------------------------
// The view: range, zoom and comparison, and the address that holds them
// ---------------------------------------------------------------------------------------------

/** The ranges the page offers, shortest first: the monitor API's own. */
export const OPERATIONS_RANGES = [
  { id: '1h', label: '1h', ms: 3_600_000 },
  { id: '6h', label: '6h', ms: 6 * 3_600_000 },
  { id: '24h', label: '24h', ms: 24 * 3_600_000 },
  { id: '7d', label: '7d', ms: 7 * 86_400_000 },
  { id: '30d', label: '30d', ms: 30 * 86_400_000 },
] as const;

/** A range's id. */
export type RangeId = (typeof OPERATIONS_RANGES)[number]['id'];

/** The range a page opens with when its address names none. */
export const DEFAULT_RANGE: RangeId = '6h';

/** The shortest zoom the monitor API answers: one minute. */
export const MIN_ZOOM_MS = 60_000;

/** What the page shows: held in the address, so a moment can be sent to somebody. */
export interface OperationsView {
  /** The range, ending now. */
  range: RangeId;
  /** The zoom inside it, in epoch milliseconds, or `null`. */
  zoom: TimeSpan | null;
  /** Draw the period before as well. */
  compare: boolean;
}

/**
 * How long a range is.
 *
 * @param range The range.
 * @returns Its length in milliseconds.
 */
export function rangeMs(range: RangeId): number {
  return OPERATIONS_RANGES.find((each) => each.id === range)?.ms ?? 6 * 3_600_000;
}

/**
 * A zoom the monitor API can answer: at least a minute long, and not after now.
 *
 * @param zoom The span asked for.
 * @param now The current time, in epoch milliseconds.
 * @returns The span, widened about its middle to a minute and moved back to end by `now`; `null`
 *   when it is not a span at all.
 */
export function answerableZoom(zoom: TimeSpan | null, now: number): TimeSpan | null {
  if (!zoom || !Number.isFinite(zoom[0]) || !Number.isFinite(zoom[1]) || !(zoom[1] > zoom[0])) return null;
  let [a, b] = [Math.round(zoom[0]), Math.round(zoom[1])];
  if (b - a < MIN_ZOOM_MS) {
    const middle = (a + b) / 2;
    a = Math.round(middle - MIN_ZOOM_MS / 2);
    b = a + MIN_ZOOM_MS;
  }
  if (b > now) {
    a -= b - now;
    b = now;
  }
  return [a, b];
}

/** Anything a query can be read from: `URLSearchParams`, or Next's `searchParams` object. */
export type SearchSource = { get(name: string): string | null } | Record<string, string | string[] | undefined>;

/** One value of a query, whichever shape it came in. */
function searchValue(source: SearchSource, name: string): string | null {
  if (typeof (source as { get?: unknown }).get === 'function') {
    return (source as { get(name: string): string | null }).get(name);
  }
  const value = (source as Record<string, string | string[] | undefined>)[name];
  return Array.isArray(value) ? (value[0] ?? null) : (value ?? null);
}

/**
 * The view an address opens.
 *
 * `?range=24h&from=1798700000000&to=1798703600000&compare=1`: every part is optional, and a part
 * that makes no sense is left out rather than refused, so an old or mistyped address still opens
 * the page.
 *
 * @param source The address's query.
 * @param now The current time, in epoch milliseconds.
 * @param opensOn The range the dashboard opens with when the address names none.
 * @returns The view.
 */
export function parseView(source: SearchSource, now: number, opensOn: RangeId = DEFAULT_RANGE): OperationsView {
  const asked = searchValue(source, 'range');
  const range = OPERATIONS_RANGES.find((each) => each.id === asked)?.id ?? opensOn;
  const from = Number(searchValue(source, 'from') ?? NaN);
  const to = Number(searchValue(source, 'to') ?? NaN);
  const zoom = Number.isFinite(from) && Number.isFinite(to) ? answerableZoom([from, to], now) : null;
  return { range, zoom, compare: searchValue(source, 'compare') === '1' };
}

/**
 * The query that holds a view, for the address.
 *
 * @param view The view.
 * @param opensOn The range the dashboard opens with: it is left out of the address.
 * @returns `''` for the page as it opens, or `?range=…&from=…&to=…&compare=1`.
 */
export function viewSearch(view: OperationsView, opensOn: RangeId = DEFAULT_RANGE): string {
  const query = new URLSearchParams();
  if (view.range !== opensOn) query.set('range', view.range);
  if (view.zoom) {
    query.set('from', String(Math.round(view.zoom[0])));
    query.set('to', String(Math.round(view.zoom[1])));
  }
  if (view.compare) query.set('compare', '1');
  const text = query.toString();
  return text ? `?${text}` : '';
}

/**
 * The time range of a view, as the monitor API takes it.
 *
 * @param view The view.
 * @returns `range`, or `start` and `end` for a zoom.
 */
export function viewQuery(view: OperationsView): Record<string, string> {
  if (view.zoom) {
    return { start: new Date(view.zoom[0]).toISOString(), end: new Date(view.zoom[1]).toISOString() };
  }
  return { range: view.range };
}

/**
 * How often a view is asked for again while the page is open, in milliseconds.
 *
 * A short range moves every few seconds; a 30-day view has a three-hour step and nothing new to
 * show for minutes. A zoom is a fixed span: it is not asked for again.
 *
 * @param view The view.
 * @returns The interval, or `null` for a view that does not refresh.
 */
export function refreshEvery(view: OperationsView): number | null {
  if (view.zoom) return null;
  return { '1h': 15_000, '6h': 30_000, '24h': 60_000, '7d': 300_000, '30d': 300_000 }[view.range];
}

/**
 * How often the page asks whether PostgreSQL answers (OPS-1.23, #8196), whatever the view: a 30-day
 * view, or a zoom, must say that the database is unreachable as soon as the last hour does. Every
 * interval of {@link refreshEvery} is a multiple of it, so the two share their requests.
 */
export const DATABASE_CHECK_MS = 15_000;

// ---------------------------------------------------------------------------------------------
// What the monitor API answers
// ---------------------------------------------------------------------------------------------

/** A panel's status: it answered, the range holds no reading, or its source did not answer. */
export type PanelStatus = 'ok' | 'no_data' | 'unavailable';

/** One series of a `series` panel. */
export interface AnswerSeries {
  id: string;
  name: string;
  values: Reading[];
  previous?: Reading[];
  /** A product-use count: its number at the last good count, whatever range is asked for. */
  latest?: number | null;
  /** A product-use count: the last one covers too few workspaces to be shown. */
  too_few?: boolean;
  /** A share: how many workspaces `latest` is. */
  count?: number | null;
  /** A share: how many workspaces it is a share of. The cost to run: how many the bill is divided by. */
  of?: number | null;
}

/** One row of a `table` panel. */
export interface AnswerRow {
  id: string;
  unit?: string;
  cells: Record<string, number | string | null | undefined>;
  trend?: Reading[];
  /** A product-use count: it covers too few workspaces, or people, to be shown. Its cell is `null`. */
  too_few?: boolean;
  /** Behind each share in `cells`, by column: how many workspaces it is. */
  counts?: Record<string, number | null | undefined>;
}

/** One event of the timeline. */
export interface AnswerEvent {
  id: string;
  t: number;
  kind: string;
  service: string;
  summary: string;
  version?: string | null;
  note?: string | null;
}

/** One panel's answer (`GET /v1/monitor/batch`). The fields after `step` depend on `kind`. */
export interface PanelAnswer {
  panel: string;
  kind: string;
  status: PanelStatus;
  detail?: string;
  title?: string;
  unit?: string;
  start?: number;
  end?: number;
  step?: number;
  /** PostgreSQL's last reading, in epoch milliseconds: set while it does not answer, on its panels. */
  stopped_at?: number;
  /** Product use, counted once an hour: when the last good count was made, in epoch milliseconds. */
  counted_at?: number;
  /** Product use: a run has failed since that count, or the next one is overdue. */
  old?: boolean;
  chart?: string;
  limit?: { value: number; label: string };
  times?: number[];
  series?: AnswerSeries[];
  uppers?: number[];
  counts?: (number[] | null)[];
  columns?: { id: string; name: string; unit: string }[];
  rows?: AnswerRow[];
  events?: AnswerEvent[];
  /** `active_workspaces_did`: how many workspaces were active, which each share is of. */
  of?: number | null;
  /** `backups`: the last practised restore. */
  restore?: { backup_id?: string | null; practised_at: string; result?: string | null };
}

/**
 * Whether something is a panel's answer, as far as the page relies on it.
 *
 * @param value What was received.
 * @returns `true` for an object with a panel name and a known status.
 */
export function isPanelAnswer(value: unknown): value is PanelAnswer {
  if (!value || typeof value !== 'object') return false;
  const answer = value as Partial<PanelAnswer>;
  return (
    typeof answer.panel === 'string' &&
    (answer.status === 'ok' || answer.status === 'no_data' || answer.status === 'unavailable')
  );
}

// ---------------------------------------------------------------------------------------------
// The panels of the page, in the design's order
// ---------------------------------------------------------------------------------------------

/** The key figures above the charts. */
export const KEY_FIGURES_PANEL = 'key_figures';
/** The timeline: every chart's event marks, and the list under the health strip. */
export const TIMELINE_PANEL = 'timeline';
/** Which services the metrics database is collecting. */
export const COLLECTORS_PANEL = 'collectors';

/** Whether PostgreSQL answers, told by the metrics database. */
export const DATABASE_PANEL = 'database';

/** Each alert rule over time: the strip in the Safety net, and the **Alerts firing** figure. */
export const ALERTS_PANEL = 'alerts_firing';

/** The track record's figures, above its charts. */
export const TRACK_RECORD_PANEL = 'track_record';
/** The track record's days: a chart, and what its figures say how many days they cover by. */
export const RECORD_DAYS_PANEL = 'days_on_target';

/** Product use in five figures, above its charts. */
export const PRODUCT_FIGURES_PANEL = 'product_figures';
/** Free workspaces by projects used: on the page only where the Free plan has a project limit. */
export const FREE_PLAN_PANEL = 'free_plan_use';

/** What watching costs, in figures: above the last section's charts (OPS-1.22, #8195). */
export const WATCHING_COST_PANEL = 'watching_cost';
/** How many numbers are kept of each source, and how often each is read: the table of sources. */
export const NUMBER_SOURCES_PANEL = 'number_sources';

/**
 * Where a panel's numbers come from (OPS-1.22, #8195). The monitor API counts what is kept of each
 * under the same id (`number_sources`); `history` collects nothing, so it has no count there.
 */
export type SourceId =
  | 'services'
  | 'postgres'
  | 'statements'
  | 'containers'
  | 'machine'
  | 'proxy'
  | 'probe'
  | 'counts'
  | 'browser'
  | 'history'
  | 'self';

/** One source, in the page's words. */
export interface SourceSpec {
  /** Its id, as a panel names it and as the monitor API counts it. */
  id: SourceId;
  /** Its name in a panel's header. */
  name: string;
  /** What it is. */
  what: string;
  /** What reading it adds to the machine. */
  adds: string;
  /** How often it is read, where that is not a number of seconds the monitor API answers. */
  every?: string;
}

/** The sources, in the design's order: what each is, and what reading it adds to the machine. */
export const SOURCES: readonly SourceSpec[] = [
  {
    id: 'services',
    name: 'App counters',
    what: 'Counters each service keeps in memory and publishes on a private page',
    adds: 'A few numbers in memory per service; nothing new to run',
  },
  {
    id: 'postgres',
    name: 'PostgreSQL views',
    what: 'The statistics views PostgreSQL keeps anyway: activity, database, tables, input and output',
    adds: 'A few read-only queries by one small collector; no table of yours is scanned',
  },
  {
    id: 'statements',
    name: 'pg_stat_statements',
    what: 'Comes with PostgreSQL; needs one setting and a restart',
    adds: 'PostgreSQL times every statement as it runs: a small, steady cost, and the one source here that is not free',
  },
  {
    id: 'containers',
    name: 'cgroup files',
    what: 'Files the kernel already keeps for every container',
    adds: 'One small collector reading a few small files per container; no agent inside any of them',
  },
  {
    id: 'machine',
    name: 'Host files',
    what: 'Disk and pressure readings under /proc on the machine',
    adds: 'One small collector reading a few small files',
  },
  {
    id: 'proxy',
    name: 'Caddy',
    what: 'Its own metrics page, and the certificates it holds',
    adds: 'One local read of counters Caddy keeps, and of the dates in its certificates',
  },
  {
    id: 'probe',
    name: 'Outside probe',
    what: 'A script on another machine that requests each public address',
    adds: 'One request a minute per address',
  },
  {
    id: 'counts',
    name: 'Hourly count',
    what: 'A grouped count over tables Apiome already has',
    adds: 'A handful of counts an hour',
  },
  {
    id: 'browser',
    name: 'Browser beacon',
    what: 'The visitor’s browser reports its own timings, for 1 page view in 10 unless that is changed',
    adds: 'Nothing on the server but one small request to accept',
    every: 'each page view',
  },
  {
    id: 'self',
    name: 'Metrics database',
    what: 'What the metrics database reads of itself: its processor time, its memory and its files',
    adds: 'One read of its own counters; nothing outside it is asked',
  },
  {
    id: 'history',
    name: 'Stored history',
    what: 'Worked out from numbers already kept, and from Apiome’s own record of alerts, deploys, incidents and backups',
    adds: 'Arithmetic; nothing is collected',
    every: 'never',
  },
];

/**
 * A source, by its id.
 *
 * @param id The source a panel names.
 * @returns Its name and what it is.
 */
export function sourceOf(id: SourceId): SourceSpec {
  return SOURCES.find((source) => source.id === id) ?? SOURCES[0];
}

/** Asked for with the page, whatever is in view: the marks and the banners are on every screen. */
export const PAGE_PANELS: readonly string[] = [TIMELINE_PANEL, COLLECTORS_PANEL, DATABASE_PANEL];

/** How a panel is drawn. */
export interface PanelSpec {
  /** The monitor API's name for it. */
  id: string;
  /** Its title in the design. */
  title: string;
  /** Where its numbers come from: named in its header, and counted in the table of sources. */
  source: SourceId;
  /** What draws it. */
  draw:
    | 'strip'
    | 'alerts'
    | 'reachable'
    | 'heatmap'
    | 'chart'
    | 'routes'
    | 'statements'
    | 'containers'
    | 'matrix'
    | 'multiples'
    | 'forecast'
    | 'backups'
    | 'certificates'
    | 'days'
    | 'deploys'
    | 'incidents'
    | 'steps'
    | 'plan'
    | 'cohorts'
    | 'did'
    | 'sources';
  /** Grid columns of 12. */
  span: PanelSpan;
  /** Plot height, for a chart. */
  height?: number;
  /** Room kept before it is drawn, so the page does not jump when it is. */
  room: number;
  /** What it says when its answer holds no reading, where the usual words would mislead. */
  empty?: string;
  /** Start the value axis here, unless a reading is lower. */
  min?: number;
  /** Pin the top of the value axis. */
  max?: number;
  /** Each series' colour, by id; the others follow the categorical order. */
  tones?: Readonly<Record<string, ChartSeriesTone>>;
  /** Always ask for the period before: the panel shows a change against it. */
  alwaysCompare?: boolean;
  /** Other panels it draws from, asked for with it. */
  needs?: readonly string[];
  /** Draw only these series, in this order, under these names. */
  only?: readonly (readonly [id: string, name: string])[];
  /**
   * It is on the page only once its answer says that there is something to draw: a Free plan with a
   * project limit (`limit`), or a hosting bill to divide (`series`).
   */
  onlyWith?: 'limit' | 'series';
  /**
   * Counted once an hour from Apiome's own tables (OPS-1.16, #8189): it says how old its count is,
   * and waits while PostgreSQL does not answer.
   */
  counted?: boolean;
  /**
   * It is always asked for over this range, ending now, whatever the page shows: a forecast needs
   * its 30 days of history in a one-hour view too, the backups are of the last 30 nights, and the
   * track record is of 90 days whatever range it is asked for with.
   */
  fixedRange?: RangeId;
}

/** The Traffic section: what users feel. */
export const TRAFFIC_PANELS: readonly PanelSpec[] = [
  {
    id: 'service_health',
    title: 'Service health',
    source: 'services',
    draw: 'strip',
    span: 12,
    room: 7 * 20 + 22,
    needs: ['error_rate', 'latency_percentiles'],
  },
  {
    id: 'response_time_heatmap',
    title: 'Response time distribution, REST',
    source: 'services',
    draw: 'heatmap',
    span: 8,
    height: 270,
    room: 270,
    needs: ['latency_percentiles'],
  },
  { id: 'latency_percentiles', title: 'Latency percentiles', source: 'services', draw: 'chart', span: 4, height: 248, room: 270 },
  {
    id: 'requests_by_result',
    title: 'Requests per second by result',
    source: 'services',
    draw: 'chart',
    span: 4,
    room: 172,
    tones: { ok: 'blue', '4xx': 'amber', '5xx': 'red' },
  },
  { id: 'error_rate', title: 'Error rate (5xx)', source: 'services', draw: 'chart', span: 4, room: 150, tones: { '5xx': 'red' } },
  {
    id: 'requests_by_client',
    title: 'Requests per second by client',
    source: 'services',
    draw: 'chart',
    span: 4,
    room: 172,
    tones: { web: 'blue', mcp: 'amber', api_key: 'emerald', ci: 'violet', cli: 'orange' },
  },
  {
    id: 'error_budget',
    title: 'Error budget left, 30 days at 99.9%',
    source: 'history',
    draw: 'chart',
    span: 4,
    room: 150,
    max: 100,
    tones: { budget: 'blue' },
  },
  {
    id: 'error_budget_burn',
    title: 'How fast the budget is burning',
    source: 'history',
    draw: 'chart',
    span: 4,
    room: 172,
    tones: { hour: 'red', six_hours: 'amber' },
  },
  {
    id: 'requests_in_flight',
    title: 'Requests in flight by service',
    source: 'services',
    draw: 'chart',
    span: 4,
    room: 172,
    tones: { studio: 'blue', browse: 'orange', rest: 'emerald', mcp: 'amber', mock: 'pink' },
  },
  {
    id: 'sql_statements_per_request',
    title: 'SQL statements per request, p95',
    source: 'services',
    draw: 'chart',
    span: 6,
    room: 150,
    tones: { statements: 'blue' },
  },
  {
    id: 'open_streams',
    title: 'Open streams',
    source: 'services',
    draw: 'chart',
    span: 6,
    room: 172,
    tones: { mcp_sessions: 'amber', mock_streams: 'pink' },
  },
  {
    id: 'slowest_routes',
    title: 'Slowest routes in this range',
    source: 'services',
    draw: 'routes',
    span: 12,
    room: 260,
    alwaysCompare: true,
  },
];

/** What the probe's panels say without a reading: nothing else on the page runs on another machine. */
const NO_PROBE = 'No reading of the outside probe in this range. It runs on another machine, once it is set up there.';
/** What the browsers' panels say without a reading. */
const NO_TIMINGS = 'No page view was timed in this range. Browsers report 1 page view in 10, unless that is turned off.';

/** The Seen from outside section: a probe on another machine, and the visitors' browsers. */
export const OUTSIDE_PANELS: readonly PanelSpec[] = [
  {
    id: 'outside_reachable',
    title: 'Reachable from outside, by address',
    source: 'probe',
    draw: 'reachable',
    span: 6,
    room: 6 * 20 + 22,
    empty: NO_PROBE,
  },
  {
    id: 'outside_first_byte_steps',
    title: 'Time to first byte from outside, by step',
    source: 'probe',
    draw: 'chart',
    span: 6,
    room: 172,
    tones: { lookup: 'violet', connect: 'orange', handshake: 'amber', wait: 'blue' },
    empty: NO_PROBE,
  },
  {
    id: 'browser_page_load',
    title: 'Page load in the browser, p75',
    source: 'browser',
    draw: 'chart',
    span: 6,
    room: 172,
    tones: { ui: 'blue', browse: 'orange' },
    empty: NO_TIMINGS,
  },
  {
    id: 'browser_click_delay',
    title: 'Delay after a click in the browser, p75',
    source: 'browser',
    draw: 'chart',
    span: 6,
    room: 172,
    tones: { ui: 'blue', browse: 'orange' },
    empty: NO_TIMINGS,
  },
];

/** What the track record says while no day of it was recorded. */
const NO_RECORD = 'Nothing is recorded yet. The record starts once the alert rules have been worked out for the first time.';

/** The Track record section: the last 90 days, whatever range is on screen. */
export const RECORD_PANELS: readonly PanelSpec[] = [
  {
    id: RECORD_DAYS_PANEL,
    title: 'On target, day by day',
    source: 'history',
    draw: 'days',
    span: 8,
    room: 120,
    fixedRange: '30d',
    empty: NO_RECORD,
  },
  {
    id: 'deploys_per_week',
    title: 'Deploys per week',
    source: 'history',
    draw: 'deploys',
    span: 4,
    room: 154,
    fixedRange: '30d',
    empty: 'No deploy in the last 13 weeks.',
  },
  {
    id: 'incidents',
    title: 'Incidents',
    source: 'history',
    draw: 'incidents',
    span: 12,
    room: 110,
    fixedRange: '30d',
    empty: NO_RECORD,
  },
];

/** What a count says while the worker has never counted. */
export const NO_COUNT_YET = 'Nothing has been counted yet. The worker counts once an hour.';

/**
 * The Product use section (OPS-1.19, #8192): what people do with Apiome. Counts only: no workspace,
 * project or person is named by any of these panels.
 */
export const PRODUCT_PANELS: readonly PanelSpec[] = [
  {
    id: 'projects_by_format',
    title: 'Projects in the library, by format',
    source: 'counts',
    draw: 'chart',
    span: 6,
    height: 190,
    room: 212,
    counted: true,
    tones: { other: 'neutral' },
    empty: NO_COUNT_YET,
  },
  {
    id: 'active_workspaces',
    title: 'Workspaces that did something',
    source: 'counts',
    draw: 'chart',
    span: 6,
    height: 190,
    room: 212,
    counted: true,
    tones: { hour: 'blue', day: 'emerald', week: 'violet' },
    empty: NO_COUNT_YET,
  },
  {
    id: 'quality_scores',
    title: 'Quality score across all projects',
    source: 'counts',
    draw: 'chart',
    span: 4,
    room: 172,
    min: 40,
    max: 100,
    counted: true,
    tones: { median: 'blue', lowest_tenth: 'orange' },
    empty: NO_COUNT_YET,
  },
  {
    id: 'imports_by_outcome',
    title: 'Imports per hour by outcome',
    source: 'services',
    draw: 'chart',
    span: 4,
    room: 172,
    tones: { imported: 'blue', imported_with_warnings: 'amber', failed: 'red' },
  },
  { id: 'mcp_questions', title: 'Questions answered over MCP, per minute', source: 'services', draw: 'chart', span: 4, room: 172 },
  {
    id: 'sign_up_steps',
    title: 'From sign-up to first value, last 30 days',
    source: 'counts',
    draw: 'steps',
    span: 6,
    room: 150,
    counted: true,
    // The same in every view: the last good count. Its neighbour is on the page only once its
    // answer says that the Free plan has a limit, so it is asked for from here.
    fixedRange: '30d',
    needs: [FREE_PLAN_PANEL],
    empty: NO_COUNT_YET,
  },
  {
    id: FREE_PLAN_PANEL,
    title: 'Free workspaces, by projects used',
    source: 'counts',
    draw: 'plan',
    span: 6,
    room: 150,
    counted: true,
    fixedRange: '30d',
    onlyWith: 'limit',
    empty: NO_COUNT_YET,
  },
];

/** The Jobs section: the worker, the scheduler and the queue. */
export const JOBS_PANELS: readonly PanelSpec[] = [
  { id: 'jobs_waiting', title: 'Waiting jobs by type', source: 'services', draw: 'chart', span: 6, height: 190, room: 212 },
  { id: 'jobs_oldest_waiting', title: 'Oldest waiting job by type', source: 'services', draw: 'chart', span: 6, height: 190, room: 212 },
  { id: 'worker_slots_in_use', title: 'Worker slots in use', source: 'services', draw: 'chart', span: 4, room: 172, max: 100 },
  { id: 'job_run_time', title: 'Run time by type, p95', source: 'services', draw: 'chart', span: 4, room: 172 },
  {
    id: 'jobs_finished',
    title: 'Finished per minute by outcome',
    source: 'services',
    draw: 'chart',
    span: 4,
    room: 172,
    tones: {
      succeeded: 'blue',
      failed: 'red',
      cancelled: 'neutral',
      timed_out: 'orange',
      memory_killed: 'violet',
      released: 'amber',
    },
  },
  {
    id: 'scheduler_lag',
    title: 'Scheduler lag',
    source: 'services',
    draw: 'chart',
    span: 4,
    height: 225,
    room: 225,
    tones: { lag: 'violet' },
  },
  { id: 'failures_by_stage', title: 'Failures by format and stage', source: 'services', draw: 'matrix', span: 8, room: 225 },
  {
    id: 'webhook_deliveries',
    title: 'Webhook deliveries per minute by outcome',
    source: 'services',
    draw: 'chart',
    span: 6,
    room: 172,
    tones: { delivered: 'blue', retried: 'amber', gave_up: 'red' },
  },
  {
    id: 'job_lease_expiries',
    title: 'Jobs whose lease ran out, per hour',
    source: 'services',
    draw: 'chart',
    span: 6,
    room: 172,
    tones: { expired: 'red' },
  },
];

/** The Database section: PostgreSQL. */
export const DATABASE_PANELS: readonly PanelSpec[] = [
  {
    id: 'connections_by_service',
    title: 'Connections by service',
    source: 'postgres',
    draw: 'chart',
    span: 6,
    height: 190,
    room: 212,
    // A service has the colour it has in Traffic; eight need every tone there is.
    tones: {
      rest: 'emerald',
      worker: 'violet',
      scheduler: 'red',
      mcp: 'amber',
      mock: 'pink',
      ui: 'blue',
      browse: 'orange',
      other: 'neutral',
    },
  },
  { id: 'statement_time', title: 'Time spent by statement', source: 'statements', draw: 'chart', span: 6, height: 190, room: 212 },
  { id: 'lock_waits', title: 'Sessions waiting on a lock', source: 'postgres', draw: 'chart', span: 4, room: 150, tones: { waiting: 'red' } },
  {
    id: 'cache_hit_ratio',
    title: 'Cache hit ratio',
    source: 'postgres',
    draw: 'chart',
    span: 4,
    room: 150,
    min: 90,
    max: 100,
    tones: { hit_ratio: 'blue' },
  },
  {
    id: 'longest_transaction',
    title: 'Longest open transaction',
    source: 'postgres',
    draw: 'chart',
    span: 4,
    room: 150,
    tones: { longest: 'orange' },
  },
  { id: 'write_ahead_log', title: 'Write-ahead log', source: 'postgres', draw: 'chart', span: 4, room: 150, tones: { wal: 'emerald' } },
  { id: 'dead_rows', title: 'Dead rows by table', source: 'postgres', draw: 'chart', span: 4, room: 172 },
  { id: 'table_sizes', title: 'Size by table', source: 'postgres', draw: 'chart', span: 4, room: 172, tones: { other: 'neutral' } },
  {
    id: 'transactions',
    title: 'Transactions per second',
    source: 'postgres',
    draw: 'chart',
    span: 3,
    room: 172,
    tones: { committed: 'blue', rolled_back: 'red' },
  },
  {
    id: 'checkpoints',
    title: 'Checkpoints per hour',
    source: 'postgres',
    draw: 'chart',
    span: 3,
    room: 172,
    tones: { scheduled: 'blue', forced: 'red' },
  },
  {
    id: 'temporary_files',
    title: 'Temporary files written',
    source: 'postgres',
    draw: 'chart',
    span: 3,
    room: 150,
    tones: { spilled: 'orange' },
  },
  {
    id: 'rows_read',
    title: 'Rows read per second, by how',
    source: 'postgres',
    draw: 'chart',
    span: 3,
    room: 172,
    tones: { index: 'blue', scan: 'red' },
  },
  {
    id: 'top_statements',
    title: 'Statements that take the most database time',
    source: 'statements',
    draw: 'statements',
    span: 12,
    room: 250,
    alwaysCompare: true,
  },
];

/** The Machines and storage section: each container against its limit, the disks and the network. */
export const MACHINES_PANELS: readonly PanelSpec[] = [
  { id: 'container_cpu', title: 'Processor by container, % of its limit', source: 'containers', draw: 'multiples', span: 12, room: 190 },
  { id: 'container_memory', title: 'Memory by container, % of its limit', source: 'containers', draw: 'multiples', span: 12, room: 190 },
  {
    id: 'disk_used',
    title: 'Disk used, with 30-day forecast',
    source: 'machine',
    draw: 'forecast',
    span: 8,
    height: 190,
    room: 190,
    fixedRange: '30d',
  },
  {
    id: 'proxy_network',
    title: 'Network at the proxy',
    source: 'containers',
    draw: 'chart',
    span: 4,
    height: 168,
    room: 190,
    tones: { out: 'blue', in: 'orange' },
  },
  {
    id: 'held_back',
    title: 'Held back at its processor limit',
    source: 'containers',
    draw: 'chart',
    span: 4,
    room: 172,
    // By Compose service: a service has the colour it has in Traffic and Database.
    tones: {
      rest: 'emerald',
      'apiome-worker': 'violet',
      postgres: 'red',
      studio: 'blue',
      browse: 'orange',
      mcp: 'amber',
      mock: 'pink',
    },
  },
  {
    id: 'time_waiting',
    title: 'Time work stood waiting, whole machine',
    source: 'machine',
    draw: 'chart',
    span: 4,
    room: 172,
    tones: { processor: 'blue', memory: 'red', disk: 'amber' },
  },
  {
    id: 'disk_response_time',
    title: 'Disk response time',
    source: 'machine',
    draw: 'chart',
    span: 4,
    room: 172,
    tones: { read: 'blue', write: 'orange' },
  },
  {
    id: 'event_loop_delay',
    title: 'Event loop delay, p99',
    source: 'services',
    draw: 'chart',
    span: 6,
    room: 172,
    tones: { studio: 'blue', browse: 'orange', mcp: 'amber', mock: 'pink' },
  },
  {
    id: 'rest_threads_busy',
    title: 'REST worker threads busy',
    source: 'services',
    draw: 'chart',
    span: 6,
    room: 172,
    max: 100,
    tones: { busy: 'emerald' },
  },
  { id: 'containers', title: 'Containers', source: 'containers', draw: 'containers', span: 12, room: 320 },
];

/** The Safety net section: what fails quietly, weeks before anybody feels it. */
export const SAFETY_PANELS: readonly PanelSpec[] = [
  { id: ALERTS_PANEL, title: 'Alerts firing', source: 'history', draw: 'alerts', span: 12, room: 10 * 20 + 22 },
  { id: 'backups', title: 'Backups, last 30 nights', source: 'history', draw: 'backups', span: 6, room: 150, fixedRange: '30d' },
  { id: 'certificates', title: 'Certificate days left', source: 'proxy', draw: 'certificates', span: 6, room: 150 },
  {
    id: 'proxy_refusals',
    title: 'Refused at the proxy, per minute',
    source: 'proxy',
    draw: 'chart',
    span: 6,
    room: 172,
    // The design's orange and amber are one hue apart here: violet keeps the three bands apart.
    tones: { '404': 'neutral', '413': 'violet', '429': 'amber' },
  },
  {
    id: 'sign_ins',
    title: 'Sign-ins per minute',
    source: 'services',
    draw: 'chart',
    span: 6,
    room: 172,
    tones: { succeeded: 'blue', failed: 'red' },
  },
];

/** What the metrics database's own charts say before it has read itself. */
const NO_SELF_READING = 'No reading in this range yet. The metrics database reads itself every 15 seconds.';

/**
 * The Cost of watching section (OPS-1.22, #8195): where every number comes from, and what the metrics
 * database itself uses, each against its budget. The budget is the limit line of the answer: a setting.
 */
export const COST_PANELS: readonly PanelSpec[] = [
  {
    id: NUMBER_SOURCES_PANEL,
    title: 'Where every number comes from',
    source: 'history',
    draw: 'sources',
    span: 12,
    room: 440,
    // What is kept now: the same in every view, so it is asked for with the others that are.
    fixedRange: '30d',
  },
  {
    id: 'metrics_database_processor',
    title: 'Metrics database processor, % of one core',
    source: 'self',
    draw: 'chart',
    span: 4,
    room: 150,
    min: 0,
    tones: { metrics_database: 'blue' },
    empty: NO_SELF_READING,
  },
  {
    id: 'metrics_database_memory',
    title: 'Metrics database memory',
    source: 'self',
    draw: 'chart',
    span: 4,
    room: 150,
    min: 0,
    tones: { metrics_database: 'blue' },
    empty: NO_SELF_READING,
  },
  {
    id: 'history_on_disk',
    title: 'History on disk',
    source: 'self',
    draw: 'chart',
    span: 4,
    room: 150,
    min: 0,
    tones: { history: 'blue' },
    empty: NO_SELF_READING,
  },
];

/** One section of the page: a heading, what it is about, and its panels. */
export interface SectionSpec {
  /** Names it in the page: `ops-<id>-heading`, `monitor-<id>`. */
  id: string;
  /** Its heading. */
  title: string;
  /** What it is about, beside the heading. */
  about: string;
  /** The panel of its own key figures, drawn above its panels. */
  figures?: string;
  /** Its panels, in the design's order. */
  panels: readonly PanelSpec[];
}

/** The page's sections, in the design's order. */
export const OPERATIONS_SECTIONS: readonly SectionSpec[] = [
  { id: 'traffic', title: 'Traffic', about: 'what users feel', panels: TRAFFIC_PANELS },
  {
    id: 'outside',
    title: 'Seen from outside',
    about: 'a probe on another machine, and the browser itself',
    panels: OUTSIDE_PANELS,
  },
  {
    id: 'record',
    title: 'Track record',
    about: 'the last 90 days',
    figures: TRACK_RECORD_PANEL,
    panels: RECORD_PANELS,
  },
  {
    id: 'product',
    title: 'Product use',
    about: 'what people do with Apiome',
    figures: PRODUCT_FIGURES_PANEL,
    panels: PRODUCT_PANELS,
  },
  { id: 'jobs', title: 'Jobs', about: 'worker, scheduler and queue', panels: JOBS_PANELS },
  { id: 'database', title: 'Database', about: 'PostgreSQL', panels: DATABASE_PANELS },
  { id: 'machines', title: 'Machines and storage', about: 'each container against its limit', panels: MACHINES_PANELS },
  { id: 'safety', title: 'Safety net', about: 'alerts, backups, certificates and the public edge', panels: SAFETY_PANELS },
  {
    id: 'cost',
    title: 'Cost of watching',
    about: 'budgets for the metrics database, and this page timing itself',
    figures: WATCHING_COST_PANEL,
    panels: COST_PANELS,
  },
];

/** Every panel of every section. */
export const SECTION_PANELS: readonly PanelSpec[] = OPERATIONS_SECTIONS.flatMap((section) => section.panels);

/** The drawings of panels that something else than the metrics database answers. */
const OTHER_SOURCES: ReadonlySet<PanelSpec['draw']> = new Set(['backups', 'alerts', 'days', 'deploys', 'incidents']);

/**
 * One dashboard of the monitor site, as far as asking for its panels goes: Operations, or Adoption
 * (OPS-1.25, #8200).
 */
export interface Dashboard {
  /** Names it in the page: `operations`, `adoption`. */
  id: string;
  /** Its address. */
  path: string;
  /** What the switch calls it. */
  name: string;
  /** The range it opens with when its address names none. */
  opensOn: RangeId;
  /** The panel of the figures above its charts. */
  figures: string;
  /** Its sections, in the design's order. */
  sections: readonly SectionSpec[];
  /** Every panel of every section. */
  panels: readonly PanelSpec[];
  /**
   * The panels the metrics database answers: when every one of them is unavailable, it is down. The
   * backups are read from the backup directory, and the track record and the alert rules of a past
   * zoom from what PostgreSQL recorded: none of them says anything of it either way.
   */
  metricsPanels: readonly string[];
  /** Panels whose answer always carries the period before, whatever the compare switch says. */
  alwaysCompared: ReadonlySet<string>;
  /** The panels asked for over a range of their own, whatever the page shows. */
  fixedRanges: ReadonlyMap<string, RangeId>;
  /** What is asked for with a panel that is not one of a section: the figures draw from others. */
  needs: ReadonlyMap<string, readonly string[]>;
}

/**
 * A dashboard, from its sections.
 *
 * @param spec Its id, address, name, opening range, figures panel and sections.
 * @param more.compared The figures always carry the period before.
 * @param more.fixed Panels outside the sections that have a range of their own.
 * @param more.needs What is asked for with the figures, by panel.
 * @returns The dashboard.
 */
export function dashboard(
  spec: Pick<Dashboard, 'id' | 'path' | 'name' | 'opensOn' | 'figures' | 'sections'>,
  more: { compared?: boolean; fixed?: Readonly<Record<string, RangeId>>; needs?: Readonly<Record<string, readonly string[]>> } = {},
): Dashboard {
  const panels = spec.sections.flatMap((section) => section.panels);
  return {
    ...spec,
    panels,
    metricsPanels: [
      spec.figures,
      COLLECTORS_PANEL,
      ...panels.filter((panel) => !OTHER_SOURCES.has(panel.draw)).map((panel) => panel.id),
    ],
    alwaysCompared: new Set([
      ...(more.compared ? [spec.figures] : []),
      ...panels.filter((panel) => panel.alwaysCompare).map((panel) => panel.id),
    ]),
    fixedRanges: new Map([
      ...Object.entries(more.fixed ?? {}),
      ...panels.flatMap((panel) => (panel.fixedRange ? [[panel.id, panel.fixedRange] as const] : [])),
    ]),
    needs: new Map(Object.entries(more.needs ?? {})),
  };
}

/** The Operations dashboard: whether users are being served well now. */
export const OPERATIONS: Dashboard = dashboard(
  {
    id: 'operations',
    path: '/monitor',
    name: 'Operations',
    opensOn: DEFAULT_RANGE,
    figures: KEY_FIGURES_PANEL,
    sections: OPERATIONS_SECTIONS,
  },
  {
    compared: true,
    fixed: {
      // Asked for with the rest of the track record, so that they arrive together.
      [TRACK_RECORD_PANEL]: '30d',
      // The last good count, and the sessions open now: the same in every view.
      [PRODUCT_FIGURES_PANEL]: '30d',
      // What watching costs now: the same in every view.
      [WATCHING_COST_PANEL]: '30d',
    },
    needs: { [KEY_FIGURES_PANEL]: [ALERTS_PANEL], [TRACK_RECORD_PANEL]: [RECORD_DAYS_PANEL] },
  },
);

/** The panels of Operations that the metrics database answers. */
export const METRICS_PANELS: readonly string[] = OPERATIONS.metricsPanels;

/** Panels of Operations whose answer always carries the period before. */
export const ALWAYS_COMPARED: ReadonlySet<string> = OPERATIONS.alwaysCompared;

/**
 * What one panel is asked for with.
 *
 * @param view The view on screen.
 * @param name The panel.
 * @param of The dashboard on screen.
 * @returns The time range as the monitor API takes it, and whether the period before is wanted. A
 *   panel with a range of its own has that range and no period before, in every view.
 */
export function panelQuery(
  view: OperationsView,
  name: string,
  of: Dashboard = OPERATIONS,
): { time: Record<string, string>; compare: boolean } {
  const fixed = of.fixedRanges.get(name);
  if (fixed) return { time: { range: fixed }, compare: false };
  return { time: viewQuery(view), compare: of.alwaysCompared.has(name) || view.compare };
}

/** The most panels the monitor API answers in one request. */
export const MAX_PANELS_PER_REQUEST = 40;

/**
 * Panels as the requests that ask for them: no request names more than the monitor API answers.
 *
 * @param names The panels of one time range and comparison.
 * @returns The names in the same order, {@link MAX_PANELS_PER_REQUEST} at most in each part.
 */
export function inRequests(names: readonly string[]): string[][] {
  const parts: string[][] = [];
  for (let i = 0; i < names.length; i += MAX_PANELS_PER_REQUEST) parts.push(names.slice(i, i + MAX_PANELS_PER_REQUEST));
  return parts;
}

/**
 * The panels to ask for, given the slots in view.
 *
 * @param inView The ids of the slots on screen, or near it.
 * @param of The dashboard on screen.
 * @returns Those panels and the ones they draw from, with the page's own, without repeats.
 */
export function panelsToAsk(inView: Iterable<string>, of: Dashboard = OPERATIONS): string[] {
  const names = new Set<string>(PAGE_PANELS);
  for (const id of inView) {
    names.add(id);
    of.needs.get(id)?.forEach((name) => names.add(name));
    of.panels.find((panel) => panel.id === id)?.needs?.forEach((name) => names.add(name));
  }
  return [...names];
}

/**
 * Whether a panel has its place on the page.
 *
 * @param spec The panel.
 * @param answer Its answer, or `undefined` before it arrives.
 * @returns `false` for a panel that is there only with something to draw
 *   ({@link PanelSpec.onlyWith}) while its answer has not said that there is: a Free plan without a
 *   project limit, or no hosting bill to divide. Such a panel is not on the page before its answer.
 */
export function onPage(spec: PanelSpec, answer: PanelAnswer | undefined): boolean {
  if (spec.onlyWith === 'limit') return freePlanUse(answer) !== null;
  if (spec.onlyWith === 'series') return (answer?.series?.length ?? 0) > 0;
  return true;
}

// ---------------------------------------------------------------------------------------------
// Key figures
// ---------------------------------------------------------------------------------------------

/** What a tile says before its answer arrives. */
export const LOADING = 'Loading…';

/** One tile above the charts. */
export interface KeyFigure {
  /** The row's id. */
  id: string;
  /** What it is. */
  label: string;
  /** The number, in words when there is none. */
  value: string;
  /** The line under it: the change against the period before, or a note. */
  note: string;
}

/** The seven key figures, in the design's order. */
export const KEY_FIGURES: readonly { id: string; label: string }[] = [
  { id: 'availability', label: 'Availability' },
  { id: 'requests_per_second', label: 'Requests per second' },
  { id: 'worst_p99', label: 'Worst p99' },
  { id: 'longest_wait', label: 'Longest wait in the queue' },
  { id: 'peak_connections', label: 'Peak connections' },
  { id: ALERTS_PANEL, label: 'Alerts firing' },
  { id: 'last_backup', label: 'Last backup' },
];

/**
 * A figure against the period before, in the design's words.
 *
 * @param current The figure in this range.
 * @param previous The figure in the range before.
 * @param points Compare by difference (percentage points) rather than by ratio.
 * @returns `"▲ 12% against previous"`, `"▼ 0.02 points against previous"`, `"▲ 4 times the
 *   previous"`, `"same as previous"`, or `''` when there is nothing to compare with.
 */
export function againstPrevious(current: Reading | undefined, previous: Reading | undefined, points = false): string {
  if (!isReading(current) || !isReading(previous)) return '';
  if (points) {
    const difference = current - previous;
    if (Math.abs(difference) < 0.005) return 'same as previous';
    return `${difference > 0 ? '▲' : '▼'} ${Math.abs(difference).toFixed(2)} points against previous`;
  }
  if (previous === 0) return current === 0 ? 'same as previous' : '';
  const change = (current / previous - 1) * 100;
  if (Math.abs(change) < 0.5) return 'same as previous';
  if (change >= 300) return `▲ ${Math.round(current / previous)} times the previous`;
  return `${change > 0 ? '▲' : '▼'} ${Math.abs(change).toFixed(0)}% against previous`;
}

/** A cell that holds a number, or `null`. */
export function numberCell(row: AnswerRow | undefined, column: string): number | null {
  const cell = row?.cells[column];
  return typeof cell === 'number' && Number.isFinite(cell) ? cell : null;
}

/**
 * How old the rules' newest reading may be and still be about the end of the range. The monitor API
 * works the rules out up to the last whole minute, so on a short range the last times have none yet.
 * On a long one the newest step may have only begun: there the step before it still counts.
 */
const ALERTS_CURRENT_MS = 5 * 60_000;

/**
 * The alert rules that are not quiet at the end of the range: how many, and which.
 *
 * A rule that warns counts like one that fires, as in the design: both are off target.
 *
 * @param answer The `alerts_firing` panel's answer, or `undefined` before it arrives.
 * @returns The value, and the rules' names under it (`none` when every rule is quiet). Without a
 *   reading near the end of the range there is no count: what was known long before is not "now".
 */
export function alertsFigure(answer: PanelAnswer | undefined): Pick<KeyFigure, 'value' | 'note'> {
  if (!answer) return { value: LOADING, note: '' };
  if (answer.status === 'unavailable') return { value: 'Unavailable', note: '' };
  const times = answer.times ?? [];
  const rules = answer.series ?? [];
  let last = times.length - 1;
  while (last >= 0 && !rules.some((rule) => isReading(rule.values[last]))) last--;
  const step = times.length > 1 ? times[1] - times[0] : 0;
  const age = last < 0 ? Infinity : times[times.length - 1] - times[last];
  if (age > Math.max(ALERTS_CURRENT_MS, step)) return { value: NO_READING, note: '' };
  const off = rules.filter((rule) => (rule.values[last] ?? 0) >= 1).map((rule) => rule.name);
  return { value: String(off.length), note: off.join(', ') || 'none' };
}

/**
 * The seven tiles above the charts.
 *
 * @param answer The `key_figures` panel's answer, or `undefined` before it arrives.
 * @param alerts The `alerts_firing` panel's answer, which the **Alerts firing** tile is counted from.
 * @returns One tile per figure, always seven: a figure without a reading says so.
 */
export function keyFigures(answer: PanelAnswer | undefined, alerts: PanelAnswer | undefined): KeyFigure[] {
  const rows = new Map((answer?.rows ?? []).map((row) => [row.id, row]));
  return KEY_FIGURES.map(({ id, label }) => {
    if (id === ALERTS_PANEL) return { id, label, ...alertsFigure(alerts) };
    if (!answer) return { id, label, value: LOADING, note: '' };
    const row = rows.get(id);
    const value = numberCell(row, 'value');
    const previous = numberCell(row, 'previous');
    if (answer.status === 'unavailable') return { id, label, value: 'Unavailable', note: '' };
    if (value === null) return { id, label, value: NO_READING, note: '' };
    switch (id) {
      case 'availability':
        return { id, label, value: `${value.toFixed(3)}%`, note: againstPrevious(value, previous, true) };
      case 'requests_per_second':
        return { id, label, value: OPS_FORMAT.n(value), note: againstPrevious(value, previous) };
      case 'worst_p99':
        return { id, label, value: OPS_FORMAT.ms(value), note: againstPrevious(value, previous) };
      case 'longest_wait':
        return { id, label, value: OPS_FORMAT.s(value), note: againstPrevious(value, previous) };
      case 'peak_connections': {
        const most = numberCell(row, 'of');
        const text = most ? `${Math.round(value)} of ${Math.round(most)}` : String(Math.round(value));
        return { id, label, value: text, note: againstPrevious(value, previous) };
      }
      default: {
        const note = row?.cells.note;
        return { id, label, value: `${OPS_FORMAT.s(value)} ago`, note: typeof note === 'string' ? note : '' };
      }
    }
  });
}

// ---------------------------------------------------------------------------------------------
// Charts
// ---------------------------------------------------------------------------------------------

/** The units the chart kit formats; anything else is a plain number. */
const KIT_UNITS: ReadonlySet<string> = new Set(['n', 'ms', 's', 'pct', 'mbs', 'gb', 'mb', 'x', 'perSec', 'usd']);

/**
 * A panel's unit as the chart kit knows it.
 *
 * @param unit The unit the monitor API named.
 * @returns That unit, or `n`.
 */
export function kitUnit(unit: string | undefined): OpsUnit {
  return unit && KIT_UNITS.has(unit) ? (unit as OpsUnit) : 'n';
}

/**
 * A series panel's series, as a time chart draws them.
 *
 * @param spec The panel.
 * @param answer Its answer.
 * @returns The series, each with its colour. A count that covers too few workspaces to be shown
 *   says so in its name: its line is a gap, and the legend must not leave the reader guessing why.
 *   A share names the counts behind its last number (`4 weeks later: 16 of 39`). A panel that draws
 *   only some series ({@link PanelSpec.only}) has those, in its order, under its names.
 */
export function chartSeries(spec: PanelSpec, answer: PanelAnswer): TimeSeries[] {
  const all = answer.series ?? [];
  const drawn = spec.only
    ? spec.only.flatMap(([id, name]) => all.filter((series) => series.id === id).map((series) => ({ ...series, name })))
    : all;
  return drawn.map((series) => ({
    id: series.id,
    name: series.too_few
      ? `${series.name} (too few to say)`
      : isReading(series.count) && isReading(series.of)
        ? `${series.name}: ${wholeNumber(series.count)} of ${wholeNumber(series.of)}`
        : series.name,
    values: series.values,
    previous: series.previous,
    tone: spec.tones?.[series.id],
  }));
}

/**
 * Where a chart's value axis starts.
 *
 * @param spec The panel.
 * @param answer Its answer.
 * @returns The panel's own start, or `undefined` (the chart's choice) when it has none or a reading
 *   is under it: a bad hour is drawn, not cut off.
 */
export function axisStart(spec: PanelSpec, answer: PanelAnswer): number | undefined {
  const start = spec.min;
  if (start === undefined) return undefined;
  const under = (value: Reading) => isReading(value) && value < start;
  const lower = (answer.series ?? []).some((each) => each.values.some(under) || (each.previous ?? []).some(under));
  return lower ? undefined : start;
}

/** A table of counts, as the matrix chart takes it. */
export interface MatrixCounts {
  rowHeading: string;
  rows: string[];
  columns: string[];
  counts: number[][];
}

/**
 * A `table` panel whose first column names the row and whose others are counts.
 *
 * @param answer The panel's answer.
 * @returns Its names and counts, in the order the monitor API gave them.
 */
export function matrixCounts(answer: PanelAnswer): MatrixCounts {
  const [heading, ...columns] = (answer.columns ?? []).filter((column) => !column.id.endsWith('_previous'));
  const rows = answer.rows ?? [];
  return {
    rowHeading: heading?.name ?? '',
    rows: rows.map((row) => String(row.cells[heading?.id ?? ''] ?? row.id)),
    columns: columns.map((column) => column.name),
    counts: rows.map((row) => columns.map((column) => numberCell(row, column.id) ?? 0)),
  };
}

/**
 * A strip's rows: the services' health, the alert rules, or the addresses seen from outside.
 *
 * @param answer The `service_health`, `alerts_firing` or `outside_reachable` panel's answer.
 * @returns One row per series, whatever it reads: 0 healthy (quiet, in time), 1 slow (warning), 2
 *   failing (firing), `null` not read.
 */
export function healthRows(answer: PanelAnswer): HealthRow[] {
  return (answer.series ?? []).map((series) => ({
    name: series.name,
    levels: series.values.map((value): HealthLevel => (!isReading(value) ? null : value >= 2 ? 2 : value >= 1 ? 1 : 0)),
  }));
}

/**
 * One series of another panel, when it is on the same times as this one.
 *
 * The health strip's readout and the heatmap's p99 line are drawn from the percentiles and the
 * error rate. Both answers are on one grid when they were asked for together; when they were not
 * (one is a refresh ahead of the other), there is no line rather than a shifted one.
 *
 * @param times The times of the panel that draws.
 * @param other The other panel's answer.
 * @param seriesId The series wanted.
 * @returns Its values, or `null`.
 */
export function alignedSeries(
  times: readonly number[] | undefined,
  other: PanelAnswer | undefined,
  seriesId: string,
): Reading[] | null {
  if (!times || other?.status !== 'ok' || !other.times) return null;
  if (other.times.length !== times.length || other.times[0] !== times[0]) return null;
  if (other.times[times.length - 1] !== times[times.length - 1]) return null;
  return other.series?.find((series) => series.id === seriesId)?.values ?? null;
}

/**
 * The timeline's events as every time chart marks them.
 *
 * @param answer The `timeline` panel's answer.
 * @returns The marks, oldest first. A threshold crossing is drawn as an alert.
 */
export function eventMarks(answer: PanelAnswer | undefined): OpsEvent[] {
  if (answer?.status !== 'ok') return [];
  return (answer.events ?? []).map((event) => ({
    t: event.t,
    kind: event.kind === 'deploy' ? 'deploy' : event.kind === 'threshold' ? 'alert' : 'change',
    label: event.note ? `${event.summary} (${event.note})` : event.summary,
  }));
}

// ---------------------------------------------------------------------------------------------
// Machines and storage
// ---------------------------------------------------------------------------------------------

/**
 * A series panel's series, as small multiples draw them.
 *
 * @param answer The panel's answer.
 * @returns One small chart per series.
 */
export function multipleItems(answer: PanelAnswer): MultipleItem[] {
  return (answer.series ?? []).map((series) => ({ name: series.name, values: series.values }));
}

/** The value a disk is to be acted on by, in percent: the design's line. */
export const DISK_ACT_BY = 90;

/** The disk the forecast panel draws. */
export interface DiskToForecast {
  /** Its mount point. */
  name: string;
  /** Its readings. */
  values: Reading[];
  /** Why this one, for the panel's source line: empty when the machine reports one disk. */
  why: string;
}

/**
 * The disk to forecast, of the ones the machine reports.
 *
 * One chart, so one disk: the one that needs acting on first. That is a disk already at the line
 * (the fullest of them), else the one whose trend reaches it soonest, else the fullest.
 *
 * @param answer The `disk_used` panel's answer, over 30 days.
 * @param threshold The line, in percent.
 * @returns The disk, or `null` when none has a reading.
 */
export function diskToForecast(answer: PanelAnswer, threshold = DISK_ACT_BY): DiskToForecast | null {
  const times = answer.times ?? [];
  const disks = (answer.series ?? [])
    .map((series) => ({ series, result: forecast(times, series.values, threshold) }))
    .filter((disk) => disk.result.now !== null);
  if (disks.length === 0) return null;
  const fullest = (a: (typeof disks)[number], b: (typeof disks)[number]) => (b.result.now ?? 0) - (a.result.now ?? 0);
  const over = disks.filter((disk) => disk.result.state === 'over').sort(fullest);
  const heading = disks
    .filter((disk) => disk.result.state === 'heading')
    .sort((a, b) => (a.result.crossing ?? 0) - (b.result.crossing ?? 0));
  const chosen = over[0] ?? heading[0] ?? [...disks].sort(fullest)[0];
  const first = over.length === 0 && heading.length > 0;
  return {
    name: chosen.series.name,
    values: chosen.series.values,
    why:
      disks.length === 1
        ? chosen.series.name
        : `${chosen.series.name}, ${first ? 'the first to fill' : 'the fullest'} of ${disks.length} disks`,
  };
}

// ---------------------------------------------------------------------------------------------
// Safety net
// ---------------------------------------------------------------------------------------------

const DAY_MS = 86_400_000;

/** One night of the backups panel. A night is a UTC day. */
export interface BackupNight {
  /** The day, `2026-12-24`. */
  night: string;
  /** The day as it is printed, `24 Dec`. */
  day: string;
  /** A full backup was taken, none was and the night is over, or there is nothing to say yet. */
  state: 'taken' | 'missed' | 'none';
  /** The backup's size in megabytes, or `null`. */
  megabytes: number | null;
  /** How long it took, in seconds, or `null` (a backup older than the field). */
  seconds: number | null;
  /** The night in words: `24 Dec: 21.3 GB, 11 min`, `23 Dec: no backup`. */
  words: string;
}

const UTC_DAY_FORMAT = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' });

/**
 * A UTC day as it is printed.
 *
 * @param day The day, `2026-12-24`.
 * @returns `24 Dec`, or the text itself when it is not a day.
 */
function utcDayText(day: string): string {
  const at = Date.parse(`${day}T00:00:00Z`);
  return Number.isFinite(at) ? UTC_DAY_FORMAT.format(at) : day;
}

/**
 * The nights of the backups panel, oldest first.
 *
 * @param answer The `backups` panel's answer.
 * @returns One entry per night the monitor API sent.
 */
export function backupNights(answer: PanelAnswer): BackupNight[] {
  return (answer.rows ?? []).map((row) => {
    const night = String(row.cells.night ?? row.id);
    const day = utcDayText(night);
    const state = row.cells.state === 'taken' ? 'taken' : row.cells.state === 'missed' ? 'missed' : 'none';
    const bytes = numberCell(row, 'size_bytes');
    const megabytes = state === 'taken' && bytes !== null ? bytes / 1_048_576 : null;
    const seconds = state === 'taken' ? numberCell(row, 'duration_seconds') : null;
    const size = megabytes === null ? 'size not recorded' : OPS_FORMAT.mb(megabytes);
    const words =
      state === 'missed'
        ? `${day}: no backup`
        : state === 'none'
          ? `${day}: nothing yet`
          : `${day}: ${size}${seconds === null ? '' : `, ${OPS_FORMAT.s(seconds)}`}`;
    return { night, day, state, megabytes, seconds, words };
  });
}

/** A count of nights in words, as the design writes it: `No night`, `One night`, `3 nights`. */
function nightsInWords(count: number): string {
  return count === 0 ? 'No night' : count === 1 ? 'One night' : `${count} nights`;
}

/**
 * The line under the backups: the nights missed, and the last practised restore.
 *
 * @param answer The `backups` panel's answer.
 * @param now The current time, in epoch milliseconds.
 * @returns `"One night missed. Last restore practised 19 days ago."`; a restore that failed, or
 *   passed over its targets, is said; so is one that was never practised.
 */
export function backupSummary(answer: PanelAnswer, now: number): string {
  const missed = backupNights(answer).filter((night) => night.state === 'missed').length;
  const practised = answer.restore ? Date.parse(answer.restore.practised_at) : NaN;
  if (!Number.isFinite(practised)) return `${nightsInWords(missed)} missed. No restore has been practised.`;
  // Whole days of the calendar, in UTC as the nights are: a restore on the 5th is 19 days before the 24th.
  const days = Math.max(0, Math.floor(now / DAY_MS) - Math.floor(practised / DAY_MS));
  const when = days === 0 ? 'today' : days === 1 ? 'yesterday' : `${days} days ago`;
  const result = answer.restore?.result;
  const how = result === 'fail' ? ', and it failed' : result === 'warn' ? ', over its time or data-loss target' : '';
  return `${nightsInWords(missed)} missed. Last restore practised ${when}${how}.`;
}

/** Under this many days left, a certificate is marked. */
export const CERTIFICATE_SOON_DAYS = 30;

/** The days a full bar stands for: a certificate's whole life. */
export const CERTIFICATE_BAR_DAYS = 90;

/** One certificate, as the panel prints it. */
export interface CertificateRow {
  hostname: string;
  /** Days left, as the text says them. */
  text: string;
  /** Under {@link CERTIFICATE_SOON_DAYS} left, or ended: marked with an icon and words. */
  soon: boolean;
  /** The bar's length, 0 to 100. */
  share: number;
}

/**
 * The certificates, the soonest to end first.
 *
 * @param answer The `certificates` panel's answer.
 * @returns One row per hostname.
 */
export function certificateRows(answer: PanelAnswer): CertificateRow[] {
  return (answer.rows ?? [])
    .map((row) => ({ hostname: String(row.cells.hostname ?? row.id), days: numberCell(row, 'days_left') }))
    .filter((row): row is { hostname: string; days: number } => row.days !== null)
    .sort((a, b) => a.days - b.days || a.hostname.localeCompare(b.hostname))
    .map(({ hostname, days }) => {
      const whole = Math.floor(days);
      return {
        hostname,
        text: days < 0 ? 'Ended' : whole === 0 ? 'Under a day' : whole === 1 ? '1 day' : `${whole} days`,
        soon: days < CERTIFICATE_SOON_DAYS,
        share: Math.min(100, Math.max(0, (days / CERTIFICATE_BAR_DAYS) * 100)),
      };
    });
}

/**
 * The line under the certificates: which of them end soon, in words.
 *
 * @param rows The certificates.
 * @returns `"Under 30 days left: mock.example.com. The proxy should have renewed it."`, or that
 *   every one has 30 days or more.
 */
export function certificateSummary(rows: readonly CertificateRow[]): string {
  const soon = rows.filter((row) => row.soon).map((row) => row.hostname);
  if (soon.length === 0) return `Every certificate has ${CERTIFICATE_SOON_DAYS} days or more.`;
  return `Under ${CERTIFICATE_SOON_DAYS} days left: ${listInWords(soon)}. The proxy should have renewed ${
    soon.length === 1 ? 'it' : 'them'
  } by now.`;
}

// ---------------------------------------------------------------------------------------------
// The tables: the slowest routes, the costliest statements and the containers
// ---------------------------------------------------------------------------------------------

/** A cell's number as text, or the words for none. */
function cellText(unit: OpsUnit, value: number | null): string {
  return value === null ? NO_READING : OPS_FORMAT[unit](value);
}

/**
 * A sparkline in words, for a reader who cannot see the line.
 *
 * @param what What the line is of.
 * @param trend Its values, in milliseconds.
 * @returns `"p99 from 1.6 s to 1.8 s, highest 4.2 s"`, or `"no readings"`.
 */
function trendInWords(what: string, trend: readonly Reading[]): string {
  const read = trend.filter(isReading);
  if (read.length === 0) return 'no readings';
  const [first, last, top] = [read[0], read[read.length - 1], Math.max(...read)].map(OPS_FORMAT.ms);
  return `${what} from ${first} to ${last}, highest ${top}`;
}

/**
 * A row's figure against the range before, as a table cell.
 *
 * @param current The figure in this range.
 * @param previous The figure in the range before.
 * @returns `"▲ 156%"`, `"New in this range"` when there was none before, or the words for no reading.
 */
function againstCell(current: number | null, previous: number | null): string {
  if (current !== null && previous === null) return 'New in this range';
  return againstPrevious(current, previous).replace(' against previous', '') || NO_READING;
}

/** One row of the slowest routes table, as text. */
export interface RouteRow {
  route: string;
  perSecond: string;
  p50: string;
  p99: string;
  /** The p99 over the range, for the sparkline. */
  trend: Reading[];
  /** The trend in words, for a reader who cannot see the line. */
  trendWords: string;
  against: string;
  errors: string;
  statements: string;
}

/**
 * The slowest routes, as the table prints them.
 *
 * @param answer The `slowest_routes` panel's answer.
 * @returns One row per route, slowest first.
 */
export function routeRows(answer: PanelAnswer): RouteRow[] {
  const seconds = answer.start !== undefined && answer.end !== undefined ? (answer.end - answer.start) / 1000 : 0;
  return (answer.rows ?? []).map((row) => {
    const requests = numberCell(row, 'requests');
    const p99 = numberCell(row, 'p99');
    const trend = row.trend ?? [];
    return {
      route: String(row.cells.route ?? row.id),
      perSecond: requests === null || !(seconds > 0) ? NO_READING : (requests / seconds).toFixed(1),
      p50: cellText('ms', numberCell(row, 'p50')),
      p99: cellText('ms', p99),
      trend,
      trendWords: trendInWords('p99', trend),
      against: againstCell(p99, numberCell(row, 'p99_previous')),
      errors: cellText('pct', numberCell(row, 'errors')),
      statements: cellText('n', numberCell(row, 'statements')),
    };
  });
}

/** One row of the table of statements, as text. */
export interface StatementRow {
  /** PostgreSQL's id of the statement: two statements can have one name. */
  id: string;
  /** Its verb and first table. Never its text. */
  statement: string;
  callsPerSecond: string;
  mean: string;
  /** Its share of the database time, as text. */
  share: string;
  /** The share as the bar's length, 0 to 100. */
  bar: number;
  against: string;
  /** Its time a second over the range, for the sparkline. */
  trend: Reading[];
  /** The trend in words. */
  trendWords: string;
}

/**
 * The statements that take the most database time, as the table prints them.
 *
 * Only the cells named here are read. A statement is shown by the short name the collector gives
 * it, or by its id: a text with its parameter values has no way onto the page.
 *
 * @param answer The `top_statements` panel's answer.
 * @returns One row per statement, the costliest first.
 */
export function statementRows(answer: PanelAnswer): StatementRow[] {
  return (answer.rows ?? []).map((row) => {
    const share = numberCell(row, 'share');
    const trend = row.trend ?? [];
    return {
      id: row.id,
      statement: String(row.cells.statement ?? row.id),
      callsPerSecond: cellText('n', numberCell(row, 'calls_per_second')),
      mean: cellText('ms', numberCell(row, 'mean')),
      share: share === null ? NO_READING : share > 0 && share < 1 ? 'under 1%' : `${share.toFixed(0)}%`,
      bar: Math.min(100, Math.max(0, share ?? 0)),
      against: againstCell(numberCell(row, 'time'), numberCell(row, 'time_previous')),
      trend,
      trendWords: trendInWords('time per second', trend),
    };
  });
}

/** Something counted that should not have happened: marked when it did. */
export interface FlaggedCount {
  text: string;
  /** It happened: marked with an icon beside the number. */
  flagged: boolean;
}

/** One row of the table of containers, as text. */
export interface ContainerRow {
  /** Its name, as on the other panels. */
  container: string;
  version: string;
  /** Time since it was started. */
  up: string;
  restarts: FlaggedCount;
  oomKills: FlaggedCount;
  processor: string;
  memory: string;
  heldBack: string;
}

const DAY_SECONDS = 86_400;

/** How long a container has run: `2.8 h`, and from two days on `41 d`. */
function upText(seconds: number | null): string {
  if (seconds === null) return NO_READING;
  return seconds >= 2 * DAY_SECONDS ? `${Math.floor(seconds / DAY_SECONDS)} d` : OPS_FORMAT.s(seconds);
}

/** A count of restarts or kills, flagged from one on. */
function flaggedCount(value: number | null): FlaggedCount {
  if (value === null) return { text: NO_READING, flagged: false };
  const count = Math.round(value);
  return { text: String(count), flagged: count > 0 };
}

/**
 * The containers, as the table prints them.
 *
 * @param answer The `containers` panel's answer.
 * @returns One row per container, in the monitor API's order. One whose processor was read and that
 *   has no share of time held back has no processor limit, and says so.
 */
export function containerRows(answer: PanelAnswer): ContainerRow[] {
  return (answer.rows ?? []).map((row) => {
    const processor = numberCell(row, 'processor');
    const heldBack = numberCell(row, 'held_back');
    return {
      container: String(row.cells.container ?? row.id),
      version: String(row.cells.version ?? 'Not known'),
      up: upText(numberCell(row, 'up')),
      restarts: flaggedCount(numberCell(row, 'restarts')),
      oomKills: flaggedCount(numberCell(row, 'oom_kills')),
      processor: cellText('pct', processor),
      memory: cellText('pct', numberCell(row, 'memory')),
      heldBack: heldBack === null && processor !== null ? 'No limit' : cellText('pct', heldBack),
    };
  });
}

/**
 * A sparkline's path: the values across a box, broken at every gap.
 *
 * @param values The values; `null` is a gap.
 * @param width The box's width.
 * @param height The box's height.
 * @returns The path's `d`, or `''` with nothing to draw.
 */
export function sparkPath(values: readonly Reading[], width: number, height: number): string {
  const read = values.filter(isReading);
  if (read.length === 0) return '';
  const top = Math.max(...read) || 1;
  const x = (i: number) => (values.length > 1 ? 1 + (i / (values.length - 1)) * (width - 2) : width / 2);
  const y = (v: number) => height - 2 - (Math.max(0, v) / top) * (height - 4);
  let d = '';
  let open = false;
  values.forEach((value, i) => {
    if (!isReading(value)) {
      open = false;
      return;
    }
    const lone = !open && !isReading(values[i + 1]);
    d += `${open ? 'L' : 'M'}${x(i).toFixed(1)} ${y(value).toFixed(1)}${lone ? 'h0' : ''}`;
    open = true;
  });
  return d;
}

// ---------------------------------------------------------------------------------------------
// Track record
// ---------------------------------------------------------------------------------------------

/** The six figures of the track record, in the design's order. */
export const RECORD_FIGURES: readonly { id: string; label: string }[] = [
  { id: 'time_on_target', label: 'Time on target' },
  { id: 'incidents', label: 'Incidents' },
  { id: 'noticed_after', label: 'Noticed after' },
  { id: 'back_after', label: 'Back to normal after' },
  { id: 'deploys', label: 'Deploys' },
  { id: 'deploys_needing_fix', label: 'Deploys that needed a fix' },
];

/** A share with two decimals, rounded down: a minute off target in 90 days is not `100.00%`. */
export function shareRoundedDown(value: number): string {
  return `${(Math.floor(value * 100 + 1e-6) / 100).toFixed(2)}%`;
}

/**
 * The six tiles of the track record.
 *
 * @param answer The `track_record` panel's answer, or `undefined` before it arrives.
 * @returns One tile per figure, always six. Without an incident there is no time until one was
 *   noticed, and the tile says that rather than that a reading is missing.
 */
export function recordFigures(answer: PanelAnswer | undefined): KeyFigure[] {
  const rows = new Map((answer?.rows ?? []).map((row) => [row.id, row]));
  const incidents = numberCell(rows.get('incidents'), 'value');
  return RECORD_FIGURES.map(({ id, label }) => {
    if (!answer) return { id, label, value: LOADING, note: '' };
    if (answer.status === 'unavailable') return { id, label, value: 'Unavailable', note: '' };
    const row = rows.get(id);
    const value = numberCell(row, 'value');
    const note = typeof row?.cells.note === 'string' ? row.cells.note : '';
    const median = id === 'noticed_after' || id === 'back_after';
    if (value === null) {
      if (median && incidents === 0) return { id, label, value: 'No incident', note: '' };
      if (id === 'back_after' && incidents) return { id, label, value: 'Not yet', note: '' };
      return { id, label, value: NO_READING, note: '' };
    }
    if (id === 'time_on_target') return { id, label, value: shareRoundedDown(value), note };
    return { id, label, value: median ? OPS_FORMAT.s(value) : OPS_FORMAT.n(value), note };
  });
}

/** An incident that ran longer than this, in minutes, marks its day as a bad one. */
export const LONG_INCIDENT_MINUTES = 30;

/** One day of the track record. A day is a UTC day. */
export interface RecordDay {
  /** The day, `2026-12-24`. */
  id: string;
  /** The day as it is printed, `24 Dec`. */
  day: string;
  /** No incident, a short one, one over {@link LONG_INCIDENT_MINUTES}, or nothing was read. */
  state: 'on_target' | 'short' | 'long' | 'none';
  /** Its minutes off target, or `null` when nothing was read. */
  minutesOff: number | null;
  /** The day in words: `24 Dec: 44 minutes off target`. */
  words: string;
}

/** A count with its noun: `1 minute`, `3 minutes`. */
function counted(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? '' : 's'}`;
}

/**
 * The days of the track record, oldest first.
 *
 * @param answer The `days_on_target` panel's answer.
 * @returns One entry per day the monitor API sent: today and the 89 before it.
 */
export function recordDays(answer: PanelAnswer): RecordDay[] {
  return (answer.rows ?? []).map((row) => {
    const id = String(row.cells.day ?? row.id);
    const day = utcDayText(id);
    const minutesOff = numberCell(row, 'minutes_off');
    if (row.cells.state === 'off_target') {
      const state = (numberCell(row, 'longest') ?? 0) > LONG_INCIDENT_MINUTES ? 'long' : 'short';
      return { id, day, state, minutesOff, words: `${day}: ${counted(minutesOff ?? 0, 'minute')} off target` };
    }
    if (row.cells.state === 'on_target') return { id, day, state: 'on_target', minutesOff, words: `${day}: on target` };
    return { id, day, state: 'none', minutesOff: null, words: `${day}: nothing read` };
  });
}

/**
 * How many days the track record covers, when that is not all of them.
 *
 * @param answer The `days_on_target` panel's answer, or `undefined` before it arrives.
 * @returns `"Covers 36 of the 90 days, from 19 Nov: nothing was read on the others."`; `''` when it
 *   covers every day, or when nobody can tell.
 */
export function recordCoverage(answer: PanelAnswer | undefined): string {
  if (!answer || answer.status === 'unavailable') return '';
  const days = recordDays(answer);
  const read = days.filter((day) => day.state !== 'none');
  if (read.length === 0) return 'Covers no day yet.';
  if (read.length === days.length) return '';
  return `Covers ${read.length} of the ${days.length} days, from ${read[0].day}: nothing was read on the others.`;
}

/** One week of deploys. */
export interface DeployWeek {
  /** Its Monday, `2026-12-21`. */
  id: string;
  /** Its Monday as it is printed, `21 Dec`. */
  day: string;
  deploys: number;
  /** How many of them needed a fix. */
  fixed: number;
  /** The week in words: `Week of 21 Dec: 4 deploys, 1 needed a fix`. */
  words: string;
}

/**
 * The deploys of each week, oldest first.
 *
 * @param answer The `deploys_per_week` panel's answer.
 * @returns One entry per week the monitor API sent: this one and the 12 before it.
 */
export function deployWeeks(answer: PanelAnswer): DeployWeek[] {
  return (answer.rows ?? []).map((row) => {
    const id = String(row.cells.week ?? row.id);
    const day = utcDayText(id);
    const deploys = numberCell(row, 'deploys') ?? 0;
    const fixed = Math.min(deploys, numberCell(row, 'needed_fix') ?? 0);
    const words = `Week of ${day}: ${counted(deploys, 'deploy')}${fixed > 0 ? `, ${fixed} needed a fix` : ''}`;
    return { id, day, deploys, fixed, words };
  });
}

/** What a line of an incident says until somebody writes it in the admin console. */
export const NOT_WRITTEN = 'Not written yet';

/** One line somebody writes about an incident. */
export interface IncidentLine {
  text: string;
  /** Somebody wrote it; otherwise the text is {@link NOT_WRITTEN}. */
  written: boolean;
}

/** One row of the table of incidents, as text. */
export interface IncidentRow {
  id: string;
  /** The UTC day it started, as on the chart of days: `Today`, `1 Dec`. */
  day: string;
  saw: IncidentLine;
  noticed: string;
  back: string;
  cause: IncidentLine;
  changed: IncidentLine;
}

/**
 * The incidents, as the table prints them.
 *
 * @param answer The `incidents` panel's answer.
 * @param now The current time, in epoch milliseconds.
 * @returns One row per incident, newest first as the monitor API gives them.
 */
export function incidentRows(answer: PanelAnswer, now: number): IncidentRow[] {
  const today = new Date(now).toISOString().slice(0, 10);
  const line = (row: AnswerRow, column: string): IncidentLine => {
    const cell = row.cells[column];
    const text = typeof cell === 'string' ? cell.trim() : '';
    return text ? { text, written: true } : { text: NOT_WRITTEN, written: false };
  };
  return (answer.rows ?? []).map((row) => {
    const at = typeof row.cells.started === 'string' ? Date.parse(row.cells.started) : NaN;
    const started = Number.isFinite(at) ? new Date(at).toISOString().slice(0, 10) : '';
    const back = numberCell(row, 'back_after');
    return {
      id: row.id,
      day: !started ? 'Not known' : started === today ? 'Today' : utcDayText(started),
      saw: line(row, 'saw'),
      noticed: cellText('s', numberCell(row, 'noticed_after')),
      back: back === null ? 'Not yet' : OPS_FORMAT.s(back),
      cause: line(row, 'cause'),
      changed: line(row, 'changed'),
    };
  });
}

// ---------------------------------------------------------------------------------------------
// Product use
// ---------------------------------------------------------------------------------------------

/** What stands for a number that covers too few workspaces, or people, to be shown. */
export const TOO_FEW = 'Too few to say';

/** What stands for a number the last count does not hold. Never a zero. */
export const NO_COUNT = 'No count';

/** The five figures of product use, in the design's order. */
export const PRODUCT_FIGURES: readonly { id: string; label: string }[] = [
  { id: 'workspaces', label: 'Workspaces' },
  { id: 'projects', label: 'Projects in the library' },
  { id: 'versions', label: 'Versions on record' },
  { id: 'quality_score', label: 'Median quality score' },
  { id: 'agents', label: 'Agents connected now' },
];

/** A count as it is printed: whole, with its thousands apart (`9,412`). */
export function wholeNumber(value: number): string {
  return Math.round(value).toLocaleString('en-US');
}

/**
 * The five tiles of product use.
 *
 * @param answer The `product_figures` panel's answer, or `undefined` before it arrives.
 * @returns One tile per figure, always five. A number the count held back says {@link TOO_FEW}, and
 *   one it does not hold says {@link NO_COUNT}: neither is ever a zero.
 */
export function productFigures(answer: PanelAnswer | undefined): KeyFigure[] {
  const rows = new Map((answer?.rows ?? []).map((row) => [row.id, row]));
  const projects = numberCell(rows.get('projects'), 'value');
  return PRODUCT_FIGURES.map(({ id, label }) => {
    if (!answer) return { id, label, value: LOADING, note: '' };
    if (answer.status === 'unavailable') return { id, label, value: 'Unavailable', note: '' };
    const row = rows.get(id);
    if (row?.too_few) return { id, label, value: TOO_FEW, note: '' };
    const value = numberCell(row, 'value');
    // The sessions are read now, not counted: without them there is no reading.
    if (value === null) return { id, label, value: id === 'agents' ? NO_READING : NO_COUNT, note: '' };
    const told = typeof row?.cells.note === 'string' ? row.cells.note : '';
    switch (id) {
      case 'projects':
        return { id, label, value: wholeNumber(value), note: 'one spec is one project' };
      case 'versions':
        return { id, label, value: wholeNumber(value), note: projects ? `${(value / projects).toFixed(1)} a project` : '' };
      case 'quality_score':
        return { id, label, value: String(Math.round(value)), note: 'of 100' };
      default:
        return { id, label, value: wholeNumber(value), note: told };
    }
  });
}

/** How old a count is. */
export interface CountAge {
  /** When the last good count was made, in epoch milliseconds. */
  at: number;
  /** How long ago that is, in seconds. */
  seconds: number;
  /** A run has failed since, or the next one is overdue: the page is waiting for a new count. */
  old: boolean;
}

/**
 * How old a product-use answer's count is.
 *
 * @param answer One of the product-use panels' answers, or `undefined` before it arrives.
 * @param now The current time, in epoch milliseconds.
 * @returns The age, or `null` when nothing has been counted.
 */
export function countAge(answer: PanelAnswer | undefined, now: number): CountAge | null {
  const at = answer?.counted_at;
  if (typeof at !== 'number' || !Number.isFinite(at)) return null;
  return { at, seconds: Math.max(0, (now - at) / 1000), old: answer?.old === true };
}

/** An age in words: `under a minute ago`, `23 min ago`, `3.2 h ago`. */
function agoText(seconds: number): string {
  return seconds < 60 ? 'under a minute ago' : `${OPS_FORMAT.s(seconds)} ago`;
}

/**
 * A count's age, for the line beside a panel's title.
 *
 * @param answer The panel's answer.
 * @param now The current time, in epoch milliseconds.
 * @returns `"Counted 23 min ago"`, `"Counted 3.2 h ago, waiting for a new count"`; `''` when nothing
 *   has been counted.
 */
export function countedWords(answer: PanelAnswer | undefined, now: number): string {
  const age = countAge(answer, now);
  if (!age) return '';
  return `Counted ${agoText(age.seconds)}${age.old ? ', waiting for a new count' : ''}`;
}

/**
 * The line under the five figures: how old the count is, and how many workspaces it leaves out.
 *
 * @param answer The `product_figures` panel's answer, or `undefined` before it arrives.
 * @param now The current time, in epoch milliseconds.
 * @param clock Writes a time of day.
 * @returns `"Counted 23 min ago, at 11:37. 1 workspace is left out of every count."`; that the page
 *   is waiting for a new count when the last is old; that nothing has been counted yet; `''` while
 *   nobody can tell.
 */
export function productCountLine(answer: PanelAnswer | undefined, now: number, clock: (t: number) => string): string {
  if (!answer || answer.status === 'unavailable') return '';
  const age = countAge(answer, now);
  if (!age) return NO_COUNT_YET;
  const leftOut = numberCell(answer.rows?.find((row) => row.id === 'left_out'), 'value') ?? 0;
  return [
    `Counted ${agoText(age.seconds)}, at ${clock(age.at)}.`,
    age.old
      ? 'Waiting for a new count: a run failed since, or the next one is late. The numbers are still that count’s.'
      : '',
    leftOut >= 1 ? `${counted(Math.round(leftOut), 'workspace')} ${Math.round(leftOut) === 1 ? 'is' : 'are'} left out of every count.` : '',
  ]
    .filter(Boolean)
    .join(' ');
}

/**
 * What the figures say while PostgreSQL does not answer: the counts wait for it.
 *
 * @param answer The `product_figures` panel's answer, or `undefined` before it arrives.
 * @param clock Writes a time of day.
 * @returns The design's words, and when the last count was made if there is one.
 */
export function productWaitingLine(answer: PanelAnswer | undefined, clock: (t: number) => string): string {
  const at = answer?.counted_at;
  return `Waiting for the database. These numbers are counted from Apiome’s own tables, which can’t be read right now.${
    typeof at === 'number' && Number.isFinite(at) ? ` The last count was made at ${clock(at)}.` : ''
  }`;
}

/** What a counted panel says while PostgreSQL does not answer, in the design's words. */
export const WAITING_FOR_DATABASE =
  'Waiting for the database. This is counted from Apiome’s own tables, which can’t be read right now.';

/** One row of bars with a count: a sign-up step, or a number of projects used. */
export interface CountBar {
  id: string;
  /** What is counted: `Imported a first spec`, `3 of 5`. */
  name: string;
  /** The count, or `null` when it is held back or missing. */
  count: number | null;
  /** The count covers too few to be shown. */
  tooFew: boolean;
  /** The bar's length, 0 to 100. Nothing without a count. */
  share: number;
  /** The count as text: `221 · 71%`, `34`, or the words for none. */
  text: string;
}

/** A row's count: `null` when it is held back or missing. */
export function barCount(row: AnswerRow, column: string): Pick<CountBar, 'count' | 'tooFew'> {
  const tooFew = row.too_few === true;
  return { count: tooFew ? null : numberCell(row, column), tooFew };
}

/**
 * The sign-up steps, in order: how many of the accounts of the last 30 days took each.
 *
 * @param answer The `sign_up_steps` panel's answer.
 * @returns One row a step. Each bar is a share of the first step's people, and is named as that;
 *   when the first step is held back, the bars compare the steps that are shown and name no share.
 */
export function signUpSteps(answer: PanelAnswer): CountBar[] {
  const rows = (answer.rows ?? []).map((row) => ({ row, ...barCount(row, 'people') }));
  const first = rows[0]?.count ?? null;
  const whole = first ?? Math.max(0, ...rows.map((each) => each.count ?? 0));
  return rows.map(({ row, count, tooFew }) => {
    const name = String(row.cells.step ?? row.id);
    if (count === null) return { id: row.id, name, count, tooFew, share: 0, text: tooFew ? TOO_FEW : NO_COUNT };
    const share = whole > 0 ? Math.min(100, (count / whole) * 100) : 0;
    const of = first !== null && first > 0 ? ` · ${Math.round((count / first) * 100)}%` : '';
    return { id: row.id, name, count, tooFew, share, text: `${wholeNumber(count)}${of}` };
  });
}

/**
 * The line under the sign-up steps: where most people stop.
 *
 * Only two steps next to each other that are both shown are compared: what happened at a step that is
 * held back is not worked out from its neighbours.
 *
 * @param steps The steps, as {@link signUpSteps} made them.
 * @returns `"Most are lost between “Saw its quality score” and “Imported a second version”: 41% stop
 *   there."`, or the words for why no step can be named.
 */
export function signUpLoss(steps: readonly CountBar[]): string {
  if (steps.length === 0) return '';
  if (steps[0].count === 0) return 'Nobody signed up in these 30 days.';
  let worst: { from: string; to: string; loss: number } | null = null;
  for (let i = 1; i < steps.length; i++) {
    const [before, after] = [steps[i - 1].count, steps[i].count];
    if (before === null || after === null || before <= 0) continue;
    const loss = 1 - after / before;
    if (!worst || loss > worst.loss) worst = { from: steps[i - 1].name, to: steps[i].name, loss };
  }
  const held = steps.some((step) => step.tooFew) ? ' A step too few people took is not compared.' : '';
  if (!worst) return `No two steps next to each other are counted.${held}`;
  if (Math.round(worst.loss * 100) <= 0) return `Nobody stopped between the steps that are counted.${held}`;
  return `Most are lost between “${worst.from}” and “${worst.to}”: ${Math.round(worst.loss * 100)}% stop there.${held}`;
}

/** Free workspaces by projects used, as the panel draws them. */
export interface FreePlanUse {
  /** The Free plan's project limit. */
  limit: number;
  /** One row for each number of projects used, fewest first; the last is the limit. */
  rows: (CountBar & { atLimit: boolean })[];
  /** The line under the bars: how many have used every project the plan allows. */
  note: string;
}

/**
 * Free workspaces by projects used.
 *
 * @param answer The `free_plan_use` panel's answer, or `undefined` before it arrives.
 * @returns The rows, or `null` where the Free plan has no project limit (the answer names none),
 *   nothing has been counted, or nobody can tell: the panel is then not on the page at all.
 */
export function freePlanUse(answer: PanelAnswer | undefined): FreePlanUse | null {
  const limit = answer?.status === 'ok' ? answer.limit?.value : undefined;
  if (!answer || typeof limit !== 'number' || !(limit >= 1)) return null;
  const counts = (answer.rows ?? []).map((row) => ({ row, ...barCount(row, 'workspaces') }));
  const most = Math.max(0, ...counts.map((each) => each.count ?? 0));
  const rows = counts.map(({ row, count, tooFew }) => ({
    id: row.id,
    name: String(row.cells.used ?? row.id),
    count,
    tooFew,
    atLimit: row.id === String(limit),
    share: count !== null && most > 0 ? (count / most) * 100 : 0,
    text: count === null ? (tooFew ? TOO_FEW : NO_COUNT) : wholeNumber(count),
  }));
  const full = rows.find((row) => row.atLimit);
  const every = limit === 1 ? 'the one project' : `all ${limit} projects`;
  const note = !full
    ? ''
    : full.tooFew
      ? `Too few free workspaces have used ${every} to say how many.`
      : full.count === null
        ? ''
        : full.count === 0
          ? `No free workspace has used ${every}.`
          : full.count === 1
            ? `1 free workspace has used ${every}. A paid plan is for it.`
            : `${wholeNumber(full.count)} free workspaces have used ${every}. A paid plan is for them.`;
  return { limit, rows, note };
}

// ---------------------------------------------------------------------------------------------
// States
// ---------------------------------------------------------------------------------------------

/**
 * Whether the metrics database is down: every panel that reads it says it is unavailable.
 *
 * One panel alone that is unavailable says so in its own frame; the banner is for the day
 * nothing can be drawn.
 *
 * @param answers The answers the page holds.
 * @returns The reason in the monitor API's words, or `null` when at least one panel answered.
 */
export function metricsDatabaseDown(answers: Iterable<PanelAnswer | undefined>): string | null {
  let detail: string | null = null;
  let asked = 0;
  for (const answer of answers) {
    if (!answer || answer.kind === 'events') continue;
    asked++;
    if (answer.status !== 'unavailable') return null;
    detail ??= answer.detail ?? 'The metrics database did not answer.';
  }
  return asked > 0 ? detail : null;
}

/** Whether PostgreSQL answers. */
export interface DatabaseState {
  /** It answers. */
  answers: boolean;
  /** When it does not: its last reading, in epoch milliseconds, or `null` when nobody knows. */
  since: number | null;
}

/**
 * Whether PostgreSQL answers, and since when it does not.
 *
 * @param answer The `database` panel's answer.
 * @returns The state, or `null` when nobody can tell. `null` is not "it answers again": what was
 *   known before still stands.
 */
export function databaseState(answer: PanelAnswer | undefined): DatabaseState | null {
  const cells = answer?.status === 'ok' ? answer.rows?.find((row) => row.id === 'postgres')?.cells : undefined;
  if (cells?.state === 'ok') return { answers: true, since: null };
  if (cells?.state !== 'unreachable') return null;
  const since = typeof cells.last_reading === 'string' ? Date.parse(cells.last_reading) : NaN;
  return { answers: false, since: Number.isFinite(since) ? since : null };
}

/** Under this share of answered collections, a service counts as not collected. */
const COLLECTED_AT_LEAST = 50;

/**
 * The services the metrics database is not collecting at the end of the range.
 *
 * A service is named when the last two times of the range both hold no collection of it, or one
 * that mostly failed. Each time covers at least four collections, so one late reading is not an
 * outage. When nothing at all was collected in the range, nobody is named: there is nothing to
 * tell a stopped service from a new installation by.
 *
 * @param answer The `collectors` panel's answer.
 * @returns The services' names, in the design's order; empty when all answer or nothing is known.
 */
export function servicesNotCollected(answer: PanelAnswer | undefined): string[] {
  if (answer?.status !== 'ok' || !answer.series?.length) return [];
  const series = answer.series;
  if (!series.some((each) => each.values.some(isReading))) return [];
  const last = series[0].values.length - 1;
  const checked = last > 0 ? [last - 1, last] : [last];
  return series
    .filter((each) =>
      checked.every((i) => {
        const value = each.values[i];
        return !isReading(value) || value < COLLECTED_AT_LEAST;
      }),
    )
    .map((each) => each.name);
}

/**
 * Since when no worker has answered, at the end of the range.
 *
 * A stopped worker's line just ends, which at the edge of a six-hour chart is a pixel or two; the
 * panel says it in words as well.
 *
 * @param answer The `worker_slots_in_use` panel's answer.
 * @returns The last time a worker answered, in epoch milliseconds; `null` when one still does, or
 *   none did in the whole range.
 */
export function noWorkerSince(answer: PanelAnswer): number | null {
  const times = answer.times ?? [];
  const answered = (i: number) => (answer.series ?? []).some((each) => isReading(each.values[i]));
  for (let i = times.length - 1; i >= 0; i--) {
    if (answered(i)) return i === times.length - 1 ? null : times[i];
  }
  return null;
}

/**
 * A list of names as a sentence reads them.
 *
 * @param names The names.
 * @returns `"REST"`, `"REST and Mock"`, `"REST, Mock and Worker"`.
 */
export function listInWords(names: readonly string[]): string {
  if (names.length <= 1) return names[0] ?? '';
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
}
