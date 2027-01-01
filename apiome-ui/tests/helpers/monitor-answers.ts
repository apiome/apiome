/**
 * Answers of the monitor API (`GET /v1/monitor/batch`) for the Operations page's tests
 * (OPS-1.8, #8179): one hour of a calm service with one slow stretch, on one grid.
 */
import type { PanelAnswer } from '../../src/app/monitor/operations/operationsModel';

/** 12:00 UTC on 2026-12-24: the end of the hour the answers cover. */
export const ANSWERS_END = Date.UTC(2026, 11, 24, 12, 0);
const MIN = 60_000;
/** 61 times a minute apart: 11:00 … 12:00. */
export const ANSWER_TIMES = Array.from({ length: 61 }, (_, i) => ANSWERS_END - (60 - i) * MIN);

const head = (panel: string, kind: string, unit = 'n') => ({
  panel,
  kind,
  status: 'ok' as const,
  unit,
  start: ANSWER_TIMES[0],
  end: ANSWERS_END,
  step: MIN,
});
/**
 * How the slow stretch is drawn: `square` is calm or hot and nothing between, which is what a test
 * can count on; `smooth` rises, holds and decays over a little noise, as a real hour looks, for
 * the docs fixture.
 */
export type AnswerShape = 'square' | 'smooth';
let shape: AnswerShape = 'square';

/** How much of the slow stretch a time has, 0 to 1. */
function heat(i: number): number {
  if (shape === 'square') return i >= 30 && i <= 40 ? 1 : 0;
  if (i < 28) return 0;
  if (i < 31) return (i - 27) / 4;
  if (i <= 38) return 1;
  return Math.exp(-(i - 38) / 3);
}
/** A value at every time: calm, with a bump from 11:30 to 11:40. */
const wave = (calm: number, hot: number) =>
  ANSWER_TIMES.map((_, i) => {
    const noise = shape === 'smooth' ? 1 + 0.04 * Math.sin(i * 0.9) + 0.03 * Math.sin(i * 0.37 + 1) : 1;
    return Math.round((calm + (hot - calm) * heat(i)) * noise * 1000) / 1000;
  });
/** A level at every time: `at` while the stretch is at its worst, 1 on its way in and out. */
const levels = (at: number) =>
  ANSWER_TIMES.map((_, i) => (heat(i) > 0.8 ? at : heat(i) > 0.15 && at > 0 ? 1 : 0));
const CALM_COUNTS = [4, 30, 90, 160, 80, 20, 6, 2, 0, 0, 0, 0];
const HOT_COUNTS = [2, 8, 20, 60, 90, 70, 40, 30, 50, 20, 4, 0];
/** More routes for the docs fixture: route, requests, p50, p99, the p99 before, 5xx, statements. */
const MORE_ROUTES: [string, number, number, number, number, number, number][] = [
  ['/v1/import/{tenant_slug}', 7200, 279, 2900, 1180, 0.9, 9.4],
  ['/v1/diff/{tenant_slug}/{project_slug}', 14_400, 171, 1400, 630, 0.5, 14.1],
  ['/v1/search/{tenant_slug}', 38_500, 79, 720, 310, 0.4, 13.9],
  ['/v1/versions/{tenant_slug}/{project_slug}', 57_600, 38, 310, 150, 0.2, 8.5],
];
const series = (panel: string, unit: string, lines: [string, string, number[]][], more: Partial<PanelAnswer> = {}) => ({
  ...head(panel, 'series', unit),
  chart: 'line',
  times: ANSWER_TIMES,
  series: lines.map(([id, name, values]) => ({ id, name, values, previous: values.map((v) => v * 0.9) })),
  ...more,
});

/**
 * What the `database` panel says of PostgreSQL.
 *
 * @param state `ok` or `unreachable`.
 * @param lastReading When it last answered, in epoch milliseconds, or `null`.
 * @returns The panel's rows.
 */
export function databaseRow(state: 'ok' | 'unreachable', lastReading: number | null): Pick<PanelAnswer, 'rows'> {
  const last_reading = lastReading === null ? null : new Date(lastReading).toISOString();
  return { rows: [{ id: 'postgres', cells: { database: 'PostgreSQL', state, last_reading } }] };
}

const SERVICES: [string, string][] = [
  ['studio', 'UI'],
  ['browse', 'Browse'],
  ['rest', 'REST'],
  ['mcp', 'MCP'],
  ['mock', 'Mock'],
  ['apiome-worker', 'Worker'],
  ['apiome-scheduler', 'Scheduler'],
];

/** The Jobs section (#8180): the queue grows while the slow stretch lasts. */
function jobsAnswers(): PanelAnswer[] {
  const kinds: [kind: string, waiting: number, oldest: number, run: number][] = [
    ['export.run', 110, 540, 62],
    ['convert.preview', 62, 410, 48],
    ['mcp.discovery', 24, 160, 31],
    ['sweep.repository_refresh', 18, 95, 12],
    ['import.spec', 14, 70, 9],
    ['lint.revision', 6, 30, 4],
  ];
  const outcomes: [id: string, name: string, calm: number, hot: number][] = [
    ['succeeded', 'Succeeded', 22, 13],
    ['failed', 'Failed', 0.4, 2.6],
    ['cancelled', 'Cancelled', 0.1, 0.1],
    ['timed_out', 'Timed out', 0, 0.6],
    ['memory_killed', 'Out of memory', 0, 0.1],
    ['released', 'Given back', 0.1, 1.9],
  ];
  const stages = ['Fetch', 'Parse', 'Convert', 'Validate', 'Write', 'Deliver'];
  const failures: [format: string, counts: number[]][] = [
    ['OpenAPI / Swagger', [23, 41, 2, 9, 5, 17]],
    ['RAML', [0, 19, 4, 0, 0, 0]],
    ['GraphQL', [11, 0, 0, 4, 0, 0]],
    ['Protocol Buffers', [8, 0, 0, 0, 0, 0]],
    ['WSDL', [0, 4, 0, 0, 2, 0]],
  ];
  return [
    series('jobs_waiting', 'n', kinds.map(([kind, waiting], n) => [kind, kind, wave(6 - n, waiting)]), { chart: 'stack' }),
    series('jobs_oldest_waiting', 's', kinds.map(([kind, , oldest], n) => [kind, kind, wave(8 - n, oldest)]), {
      limit: { value: 420, label: 'Alert' },
    }),
    series('worker_slots_in_use', 'pct', [
      ['export', 'export', wave(36, 100).map((v) => Math.min(100, v))],
      ['import', 'import', wave(25, 48)],
      ['scheduled', 'scheduled', wave(18, 24)],
    ]),
    series('job_run_time', 's', kinds.map(([kind, , , run], n) => [kind, kind, wave(12 - n, run)])),
    series('jobs_finished', 'n', outcomes.map(([id, name, calm, hot]) => [id, name, wave(calm, hot)]), { chart: 'stack' }),
    series('scheduler_lag', 's', [['lag', 'Lag', wave(2.2, 19)]], { limit: { value: 240, label: 'Alert' } }),
    {
      ...head('failures_by_stage', 'table'),
      columns: [
        { id: 'format', name: 'Format', unit: 'text' },
        ...stages.map((name) => ({ id: name.toLowerCase(), name, unit: 'n' })),
      ],
      rows: failures.map(([format, counts]) => ({
        id: format,
        cells: { format, ...Object.fromEntries(stages.map((name, i) => [name.toLowerCase(), counts[i]])) },
      })),
    },
  ];
}

/** The Database section (#8180): a slow stretch holds connections, locks and a long transaction. */
function databaseAnswers(): PanelAnswer[] {
  return [
    series(
      'connections_by_service',
      'n',
      [
        ['rest', 'REST', wave(11, 24)],
        ['worker', 'Worker', wave(4, 9)],
        ['scheduler', 'Scheduler', wave(2, 2)],
        ['mcp', 'MCP', wave(3, 5)],
        ['mock', 'Mock', wave(2, 3)],
        ['ui', 'UI', wave(3, 4)],
        ['browse', 'Browse', wave(1, 2)],
        ['other', 'Other', wave(1, 1)],
      ],
      { chart: 'stack', limit: { value: 80, label: 'max_connections' } },
    ),
    series(
      'statement_time',
      'ms',
      [
        ['11', 'SELECT versions', wave(64, 210)],
        ['12', 'UPDATE job (claim)', wave(38, 260)],
        ['13', 'SELECT classes', wave(31, 74)],
        ['14', 'INSERT agent_invocations', wave(22, 30)],
        ['15', 'SELECT projects', wave(14, 20)],
      ],
      { chart: 'stack' },
    ),
    series('lock_waits', 'n', [['waiting', 'Waiting', wave(0, 13)]]),
    {
      ...head('cache_hit_ratio', 'series', 'pct'),
      chart: 'line',
      times: ANSWER_TIMES,
      series: [
        {
          id: 'hit_ratio',
          name: 'Hit ratio',
          values: ANSWER_TIMES.map((_, i) => 99.4 - 4.6 * heat(i)),
          previous: ANSWER_TIMES.map(() => 99.1),
        },
      ],
    },
    series('longest_transaction', 's', [['longest', 'Longest', wave(3, 88)]], { limit: { value: 150, label: 'Warn' } }),
    series('write_ahead_log', 'mbs', [['wal', 'WAL', wave(1.9, 8.4)]]),
    series(
      'dead_rows',
      'pct',
      [
        ['job', 'job', wave(9, 17)],
        ['agent_invocations', 'agent_invocations', wave(7, 8)],
        ['versions', 'versions', wave(3, 4)],
      ],
      { limit: { value: 25, label: 'Vacuum' } },
    ),
    series(
      'table_sizes',
      'gb',
      [
        ['stored_documents', 'stored_documents', wave(24, 24)],
        ['agent_invocations', 'agent_invocations', wave(11, 11)],
        ['quality_snapshots', 'quality_snapshots', wave(4, 4)],
        ['other', 'Other', wave(9, 9)],
      ],
      { chart: 'stack' },
    ),
  ];
}

/**
 * Every panel the page asks for, answered.
 *
 * @param drawn How the slow stretch is drawn (default `square`).
 * @returns The answers by panel name.
 */
export function monitorAnswers(drawn: AnswerShape = 'square'): Record<string, PanelAnswer> {
  shape = drawn;
  const answers: PanelAnswer[] = [
    {
      ...head('key_figures', 'table'),
      columns: [],
      rows: [
        { id: 'availability', unit: 'pct', cells: { figure: 'Availability', value: 99.912, previous: 99.951 } },
        { id: 'requests_per_second', unit: 'perSec', cells: { figure: 'Requests per second', value: 182.4, previous: 160 } },
        { id: 'worst_p99', unit: 'ms', cells: { figure: 'Worst p99', value: 2310, previous: 420 } },
        { id: 'longest_wait', unit: 's', cells: { figure: 'Longest wait in the queue', value: 412, previous: 410 } },
        { id: 'peak_connections', unit: 'n', cells: { figure: 'Peak connections', value: 37, previous: 21, of: 40 } },
        { id: 'last_backup', unit: 's', cells: { figure: 'Last backup', value: 25_920, note: '1 night missed in 30' } },
      ],
    },
    {
      ...head('timeline', 'events'),
      events: [
        { id: 'e1', t: ANSWERS_END - 45 * MIN, kind: 'deploy', service: 'rest', summary: 'REST 1.984.1', version: '1.984.1' },
        { id: 'e2', t: ANSWERS_END - 28 * MIN, kind: 'threshold', service: 'rest', summary: 'p99 over 1 s' },
        { id: 'e3', t: ANSWERS_END - 15 * MIN, kind: 'change', service: 'worker', summary: 'Export pool raised from 2 to 4', note: 'by Ada' },
      ],
    },
    { ...head('database', 'table'), columns: [], ...databaseRow('ok', null) },
    series('collectors', 'pct', SERVICES.map(([id, name]) => [id, name, wave(100, 100)])),
    {
      ...series(
        'service_health',
        'level',
        SERVICES.map(([id, name]) => [
          id,
          name,
          drawn === 'smooth' ? levels(id === 'rest' ? 2 : id === 'studio' || id === 'mcp' ? 1 : 0) : id === 'rest' ? wave(0, 1) : wave(0, 0),
        ]),
      ),
      chart: 'strip',
    },
    {
      ...head('response_time_heatmap', 'heatmap', 'ms'),
      times: ANSWER_TIMES,
      uppers: [5, 10, 20, 40, 80, 160, 320, 640, 1280, 2560, 5120, 10240],
      counts: ANSWER_TIMES.map((_, i) => CALM_COUNTS.map((calm, b) => Math.round(calm + (HOT_COUNTS[b] - calm) * heat(i)))),
    },
    series(
      'latency_percentiles',
      'ms',
      [
        ['p50', 'p50', wave(34, 80)],
        ['p95', 'p95', wave(170, 900)],
        ['p99', 'p99', wave(410, 2310)],
      ],
      { limit: { value: 1000, label: 'Target p99' } },
    ),
    series(
      'requests_by_result',
      'perSec',
      [
        ['ok', '2xx and 3xx', wave(174, 160)],
        ['4xx', '4xx', wave(8, 8)],
        ['5xx', '5xx', wave(0.1, 4)],
      ],
      { chart: 'stack' },
    ),
    series('error_rate', 'pct', [['5xx', '5xx', wave(0.06, 2.3)]], { limit: { value: 1, label: 'Alert' } }),
    series('error_budget', 'pct', [['budget', 'Budget', ANSWER_TIMES.map((_, i) => (i < 30 ? 88 : 88 - Math.min(10, i - 30) * 1.9))]]),
    series(
      'error_budget_burn',
      'x',
      [
        ['hour', 'Over the last hour', wave(0.6, 23)],
        ['six_hours', 'Over the last 6 hours', wave(0.6, 4)],
      ],
      { limit: { value: 14.4, label: 'Page someone at' } },
    ),
    series('requests_in_flight', 'n', SERVICES.slice(0, 5).map(([id, name], n) => [id, name, wave(4 + n, 9 + n * 6)])),
    series('sql_statements_per_request', 'n', [['statements', 'Statements', wave(19, 25)]], {
      limit: { value: 50, label: 'Warn' },
    }),
    series('open_streams', 'n', [
      ['mcp_sessions', 'MCP sessions', wave(64, 66)],
      ['mock_streams', 'Mock event streams', wave(31, 30)],
    ]),
    {
      ...head('slowest_routes', 'table'),
      columns: [],
      rows: [
        {
          id: '/v1/export/{tenant_slug}/{project_slug}/{version}',
          cells: {
            route: '/v1/export/{tenant_slug}/{project_slug}/{version}',
            requests: 9360,
            p50: 410,
            p95: 1900,
            p99: 4200,
            p99_previous: 1640,
            errors: 1.2,
            statements: 23.4,
          },
          trend: [1600, 1650, null, 1700, 4200, 4100, 1800],
        },
        {
          id: '/v1/projects/{tenant_slug}',
          cells: { route: '/v1/projects/{tenant_slug}', requests: 147_600, p50: 21, p95: 60, p99: 96, errors: 0, statements: 3 },
          trend: [90, 92, 96, 95, 94, 96, 96],
        },
        ...(drawn === 'smooth'
          ? MORE_ROUTES.map(([route, requests, p50, p99, before, errors, statements]) => ({
              id: route,
              cells: { route, requests, p50, p95: p99 * 0.6, p99, p99_previous: before, errors, statements },
              trend: [before, before * 1.02, before * 0.98, before, p99, p99 * 0.9, before * 1.1],
            }))
          : []),
      ].sort((a, b) => b.cells.p99 - a.cells.p99),
    },
    ...jobsAnswers(),
    ...databaseAnswers(),
  ];
  return Object.fromEntries(answers.map((answer) => [answer.panel, answer]));
}

/** The panels PostgreSQL feeds: `from_postgres` in `apiome-rest/src/app/monitor_panels.py`. */
const POSTGRES_PANELS = [
  'jobs_waiting',
  'jobs_oldest_waiting',
  'job_run_time',
  'scheduler_lag',
  'connections_by_service',
  'statement_time',
  'lock_waits',
  'cache_hit_ratio',
  'longest_transaction',
  'write_ahead_log',
  'dead_rows',
  'table_sizes',
];

/**
 * Stop PostgreSQL: what it feeds has no reading after `last`, and the `database` panel says so.
 *
 * @param answers The answers to change (as {@link monitorAnswers} made them).
 * @param last Its last reading, in epoch milliseconds.
 */
export function stopPostgres(answers: Record<string, PanelAnswer>, last: number): void {
  Object.assign(answers.database, databaseRow('unreachable', last));
  for (const name of POSTGRES_PANELS) {
    const answer = answers[name];
    answer.stopped_at = last;
    answer.series!.forEach((each) => (each.values = each.values.map((value, i) => (ANSWER_TIMES[i] > last ? null : value))));
  }
}

/** A fetch answer with `status` and a JSON `body` (jsdom has no `Response`). */
export function jsonAnswer(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
}

/** The panel names a request to `/api/monitor/batch` asked for. */
export function askedPanels(url: string): string[] {
  return new URL(url, 'http://localhost').searchParams.getAll('panel');
}
