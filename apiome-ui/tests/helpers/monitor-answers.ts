/**
 * Answers of the monitor API (`GET /v1/monitor/batch`) for the Operations page's tests
 * (OPS-1.8, #8179): one hour of a calm service with one slow stretch, on one grid. The disk
 * forecast and the backups (OPS-1.10, #8181) are of 30 days, as the page asks for them, and the
 * track record (OPS-1.18, #8191) of 90. Product use (OPS-1.19, #8192) was counted at 11:37.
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
    series(
      'webhook_deliveries',
      'n',
      [
        ['delivered', 'Delivered', wave(12, 11)],
        ['retried', 'Retried', wave(0.6, 2.1)],
        ['gave_up', 'Gave up', wave(0.05, 0.35)],
      ],
      { chart: 'stack' },
    ),
    series('job_lease_expiries', 'n', [['expired', 'Leases expired', wave(0.2, 9)]], { limit: { value: 5, label: 'Alert' } }),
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
    series(
      'transactions',
      'perSec',
      [
        ['committed', 'Committed', wave(380, 360)],
        ['rolled_back', 'Rolled back', wave(3.8, 9.5)],
      ],
      { chart: 'stack' },
    ),
    series(
      'checkpoints',
      'n',
      [
        ['scheduled', 'On schedule', wave(12, 12)],
        ['forced', 'Forced by load', wave(0, 9)],
      ],
      { chart: 'stack' },
    ),
    series('temporary_files', 'mbs', [['spilled', 'Spilled to disk', wave(0.05, 3.2)]]),
    series(
      'rows_read',
      'perSec',
      [
        ['index', 'Through an index', wave(41_000, 40_000)],
        ['scan', 'By scanning the table', wave(2600, 40_600)],
      ],
      { chart: 'stack' },
    ),
    statementsAnswer(),
  ];
}

/**
 * The costliest statements (#8194): two of them have one name, one was not there in the range
 * before, and the last takes under a hundredth of the time.
 */
function statementsAnswer(): PanelAnswer {
  const statements: [id: string, name: string, calls: number, time: number, before: number | null, share: number][] = [
    ['-7036512490216634781', 'SELECT versions', 41, 118, 92, 38.4],
    ['2268713904417715532', 'UPDATE job', 9, 79, 34, 25.7],
    ['5590022138467200913', 'SELECT classes', 18, 52, 50.9, 16.9],
    ['810446302975521876', 'INSERT agent_invocations', 12, 30, 31.2, 9.8],
    ['-1184203377526189004', 'SELECT versions', 0.6, 26, null, 8.5],
    ['3920817765402219958', 'WITH job', 4, 2.1, 2.1, 0.7],
  ];
  return {
    ...head('top_statements', 'table'),
    columns: [],
    rows: statements.map(([id, statement, calls_per_second, time, time_previous, share]) => ({
      id,
      cells: { statement, calls_per_second, mean: time / calls_per_second, share, time, time_previous },
      trend: Array.from({ length: 24 }, (_, i) => Math.round(time * (0.8 + (i > 11 && i < 16 ? 1.1 : 0.05 * Math.sin(i))) * 10) / 10),
    })),
  };
}

const DAY = 86_400_000;
/** The disk forecast's times: 30 days to {@link ANSWERS_END}, three hours apart, as the monitor API steps them. */
export const DISK_TIMES = Array.from({ length: 241 }, (_, i) => ANSWERS_END - (240 - i) * (DAY / 8));
/** The night of {@link ANSWERS_END} and the 29 before it, oldest first. */
export const BACKUP_NIGHTS = Array.from({ length: 30 }, (_, i) => new Date(ANSWERS_END - (29 - i) * DAY).toISOString().slice(0, 10));
/** The night the sample backups skip: 12 December. */
export const MISSED_NIGHT = BACKUP_NIGHTS[17];

/**
 * The containers (#8194), by Compose service: the worker was killed for memory and started again, MCP
 * restarted once, and the proxy has no limit.
 */
function containersAnswer(): PanelAnswer {
  const DEPLOYED = 2.8 * 3600;
  type Row = [name: string, version: string, up: number, restarts: number, kills: number, cpu: number, memory: number, held: number | null];
  const containers: Row[] = [
    ['apiome-scheduler', '1.984.1', DEPLOYED, 0, 0, 3, 22, 0],
    ['apiome-worker', '1.984.1', 1.9 * 3600, 2, 1, 42, 58, 3.4],
    ['browse', '1.984.1', DEPLOYED, 0, 0, 9, 41, 0],
    ['caddy', '2.8-alpine', 41 * 86_400, 0, 0, 1.2, 0.4, null],
    ['mcp', '1.984.1', DEPLOYED, 1, 0, 12, 38, 0],
    ['mock', '1.984.1', DEPLOYED, 0, 0, 7, 29, 0],
    ['postgres', '0.8.3-pg16-bookworm', 41 * 86_400, 0, 0, 31, 62, 0.4],
    ['rest', '1.984.1', DEPLOYED, 0, 0, 34, 55, 0.6],
    ['studio', '1.984.1', DEPLOYED, 0, 0, 18, 47, 0],
    ['victoriametrics', 'v1.131.0', 41 * 86_400, 0, 0, 8, 37, 1.5],
  ];
  return {
    ...head('containers', 'table'),
    columns: [],
    rows: containers.map(([container, version, up, restarts, oom_kills, processor, memory, held_back]) => ({
      id: container,
      cells: { container, version, up, restarts, oom_kills, processor, memory, held_back },
    })),
  };
}

/** Machines and storage (#8181): ten containers, two disks and the proxy's network. */
function machinesAnswers(): PanelAnswer[] {
  const containers: [name: string, cpu: number, cpuHot: number, memory: number, memoryHot: number][] = [
    ['apiome-scheduler', 3, 4, 22, 22],
    ['apiome-worker', 42, 97, 58, 88],
    ['browse', 9, 12, 41, 43],
    ['caddy (of the machine)', 1.2, 2.4, 0.4, 0.4],
    ['mcp', 12, 31, 38, 44],
    ['mock', 7, 9, 29, 30],
    ['postgres', 31, 78, 62, 71],
    ['rest', 34, 91, 55, 68],
    ['studio', 18, 26, 47, 52],
    ['victoriametrics', 8, 9, 37, 38],
  ];
  // A disk that fills by 0.42 points a day over a daily wobble, and one that hardly moves.
  const disk = (now: number, perDay: number, wobble: number) =>
    DISK_TIMES.map((t, i) => Math.round((now - (perDay * (ANSWERS_END - t)) / DAY + wobble * Math.sin(i * 0.8)) * 100) / 100);
  return [
    // A container cannot use more than its limit: the noise of the smooth shape stops there.
    series('container_cpu', 'pct', containers.map(([name, cpu, hot]) => [name.split(' ')[0], name, wave(cpu, hot).map((v) => Math.min(100, v))])),
    series('container_memory', 'pct', containers.map(([name, , , memory, hot]) => [name.split(' ')[0], name, wave(memory, hot)])),
    {
      ...head('disk_used', 'series', 'pct'),
      start: DISK_TIMES[0],
      step: DAY / 8,
      chart: 'line',
      times: DISK_TIMES,
      series: [
        { id: '/', name: '/', values: disk(71, 0.42, 0.5) },
        { id: '/mnt/backups', name: '/mnt/backups', values: disk(38, 0.2, 0.2) },
      ],
    },
    series('proxy_network', 'mbs', [
      ['out', 'Out', wave(14, 23)],
      ['in', 'In', wave(3, 8)],
    ]),
    series('held_back', 'pct', [
      ['apiome-worker', 'apiome-worker', wave(3.4, 38)],
      ['postgres', 'postgres', wave(0.4, 11)],
      ['rest', 'rest', wave(0.6, 29)],
      ['studio', 'studio', wave(0, 0)],
    ]),
    series('time_waiting', 'pct', [
      ['processor', 'For a processor', wave(1.2, 10)],
      ['memory', 'For memory', wave(0.1, 0.9)],
      ['disk', 'For the disk', wave(0.8, 15)],
    ]),
    series('disk_response_time', 'ms', [
      ['read', 'Read', wave(1.1, 5)],
      ['write', 'Write', wave(2.3, 13)],
    ]),
    series(
      'event_loop_delay',
      'ms',
      [
        ['studio', 'UI', wave(6, 46)],
        ['browse', 'Browse', wave(4, 4)],
        ['mcp', 'MCP', wave(3, 11)],
        ['mock', 'Mock', wave(2, 2)],
      ],
      { limit: { value: 100, label: 'Warn' } },
    ),
    series('rest_threads_busy', 'pct', [['busy', 'Busy', wave(22, 92)]], { limit: { value: 90, label: 'Warn' } }),
    containersAnswer(),
  ];
}

/** The last two times have no level yet: the rules are worked out up to the last whole minute. */
const unfinished = (values: number[]) => values.map((value, i) => (i > values.length - 3 ? null : value));

/**
 * The alert rules (#8193), in the monitor API's order: four fire in the slow stretch, the
 * certificate warns throughout, and the others never leave quiet.
 */
function alertsAnswer(): PanelAnswer {
  const rules: [id: string, name: string, values: number[]][] = [
    ['database_unreachable', 'Database unreachable', levels(0)],
    ['job_waiting', 'Job waiting over 7 min', levels(2)],
    ['job_leases_expiring', 'Job leases expiring', levels(2)],
    ['scheduler_lag', 'Scheduler lag over 4 min', levels(0)],
    ['no_worker', 'No worker answering', levels(0)],
    ['slow_requests', 'p99 over 1 s', levels(2)],
    ['failed_requests', '5xx over 1%', levels(2)],
    ['disk_full', 'Disk over 90%', levels(0)],
    ['certificate_ending', 'Certificate under 30 days', ANSWER_TIMES.map(() => 1)],
    ['backup_missed', 'Backup missed', levels(0)],
  ];
  return {
    ...head('alerts_firing', 'series', 'level'),
    chart: 'strip',
    times: ANSWER_TIMES,
    series: rules.map(([id, name, values]) => ({ id, name, values: unfinished(values) })),
  };
}

/** Safety net (#8181): one night missed, a restore practised 19 days ago, one certificate ending soon. */
function safetyAnswers(): PanelAnswer[] {
  const certificates: [hostname: string, days: number][] = [
    ['mock.example.com', 22.4],
    ['docs.acme.example', 41.2],
    ['studio.example.com', 58.1],
    ['api.example.com', 64.6],
    ['mcp.example.com', 64.6],
    ['app.example.com', 71.3],
    ['browse.example.com', 71.3],
  ];
  return [
    alertsAnswer(),
    {
      ...head('backups', 'table'),
      columns: [
        { id: 'night', name: 'Night', unit: 'text' },
        { id: 'state', name: 'State', unit: 'text' },
        { id: 'size_bytes', name: 'Size', unit: 'bytes' },
        { id: 'duration_seconds', name: 'Took', unit: 's' },
      ],
      rows: BACKUP_NIGHTS.map((night, i) => {
        const gigabytes = 20 + i * 0.21 + ((i * 7) % 5) * 0.11;
        const taken = night !== MISSED_NIGHT;
        return {
          id: night,
          cells: {
            night,
            state: taken ? 'taken' : 'missed',
            size_bytes: taken ? Math.round(gigabytes * 1024 ** 3) : null,
            duration_seconds: taken ? Math.round((6 + gigabytes / 4) * 60) : null,
          },
        };
      }),
      restore: {
        backup_id: 'full-2026-12-05',
        practised_at: new Date(ANSWERS_END - 19 * DAY - 2 * 3_600_000).toISOString(),
        result: 'pass',
      },
    },
    {
      ...head('certificates', 'table'),
      columns: [
        { id: 'hostname', name: 'Hostname', unit: 'text' },
        { id: 'days_left', name: 'Days left', unit: 'n' },
      ],
      rows: certificates.map(([hostname, days_left]) => ({ id: hostname, cells: { hostname, days_left } })),
    },
    series(
      'proxy_refusals',
      'n',
      [
        ['404', '404 internal path', wave(1.6, 31)],
        ['413', '413 body too large', wave(0.3, 0.4)],
        ['429', '429 rate limited', wave(4, 6)],
      ],
      { chart: 'stack' },
    ),
    series(
      'sign_ins',
      'n',
      [
        ['succeeded', 'Succeeded', wave(3.4, 3)],
        ['failed', 'Failed', wave(0.5, 7.5)],
      ],
      { chart: 'stack' },
    ),
  ];
}

/** Seen from outside (#8191): the app and the API slow, then failed; the web app's pages load slowly. */
function outsideAnswers(): PanelAnswer[] {
  const addresses: [id: string, worst: number][] = [
    ['app', 1],
    ['browse', 0],
    ['api', 2],
    ['mcp', 1],
    ['mock', 0],
    ['docs', 0],
  ];
  return [
    series('outside_reachable', 'level', addresses.map(([id, worst]) => [id, id, levels(worst)]), { chart: 'strip' }),
    series(
      'outside_first_byte_steps',
      'ms',
      [
        ['lookup', 'Name lookup', wave(11, 11)],
        ['connect', 'Connect', wave(17, 18)],
        ['handshake', 'Secure handshake', wave(29, 31)],
        ['wait', 'Waiting for Apiome', wave(38, 90)],
      ],
      { chart: 'stack' },
    ),
    series(
      'browser_page_load',
      'ms',
      [
        ['ui', 'Web app', wave(1450, 2700)],
        ['browse', 'Browse', wave(1080, 1190)],
      ],
      { limit: { value: 2500, label: 'Good under' } },
    ),
    series(
      'browser_click_delay',
      'ms',
      [
        ['ui', 'Web app', wave(112, 230)],
        ['browse', 'Browse', wave(68, 70)],
      ],
      { limit: { value: 200, label: 'Good under' } },
    ),
  ];
}

/** The day of {@link ANSWERS_END} and the 89 before it, oldest first. */
export const RECORD_DAYS = Array.from({ length: 90 }, (_, i) => new Date(ANSWERS_END - (89 - i) * DAY).toISOString().slice(0, 10));

/** The design's three incidents: days ago, minutes until back to normal and until noticed, and the three lines. */
const INCIDENTS: [ago: number, back: number, noticed: number, saw: string, cause: string, changed: string][] = [
  [0, 44, 8, 'Exports queued and REST slow', 'Export pool too small for one bulk export', 'Pool raised from 2 to 4'],
  [23, 18, 3, 'Sign-in failed for some people', 'A deploy carried a wrong setting', 'Rolled back; the setting is now checked at start'],
  [61, 71, 12, 'Browse could not be reached', 'A certificate renewal failed', 'Alert added at 30 days left'],
];

/** The track record (#8191): 90 days with three incidents, and 13 weeks of deploys of which two needed a fix. */
function recordAnswers(): PanelAnswer[] {
  const MONDAY = Date.UTC(2026, 11, 21);
  const deploys = [3, 2, 5, 4, 3, 4, 2, 5, 3, 4, 2, 5, 3];
  const figures: [id: string, value: number, note: string | null][] = [
    ['time_on_target', 99.8969, '133 minutes off'],
    ['incidents', 3, null],
    ['noticed_after', 480, 'median'],
    ['back_after', 2640, 'median'],
    ['deploys', 45, '3.5 a week'],
    ['deploys_needing_fix', 2, '4% of them'],
  ];
  return [
    { ...head('track_record', 'table'), columns: [], rows: figures.map(([id, value, note]) => ({ id, cells: { value, note } })) },
    {
      ...head('days_on_target', 'table'),
      columns: [],
      rows: RECORD_DAYS.map((day, i) => {
        const back = INCIDENTS.find(([ago]) => ago === 89 - i)?.[1] ?? 0;
        const cells = { day, state: back ? 'off_target' : 'on_target', minutes_off: back, incidents: back ? 1 : 0, longest: back };
        return { id: day, cells };
      }),
    },
    {
      ...head('deploys_per_week', 'table'),
      columns: [],
      rows: deploys.map((count, i) => {
        const week = new Date(MONDAY - (12 - i) * 7 * DAY).toISOString().slice(0, 10);
        return { id: week, cells: { week, deploys: count, needed_fix: i === 4 || i === 9 ? 1 : 0 } };
      }),
    },
    {
      ...head('incidents', 'table'),
      columns: [],
      rows: INCIDENTS.map(([ago, back, noticed, saw, cause, changed]) => {
        const started = ANSWERS_END - ago * DAY - 90 * MIN;
        return {
          id: `incident-${ago}`,
          cells: {
            started: new Date(started).toISOString(),
            ended: new Date(started + back * MIN).toISOString(),
            noticed_after: noticed * 60,
            back_after: back * 60,
            saw,
            cause,
            changed,
          },
        };
      }),
    },
  ];
}

/** When the worker last counted product use: 11:37, 23 minutes before {@link ANSWERS_END}. */
export const COUNTED_AT = ANSWERS_END - 23 * MIN;

/** The panels counted once an hour: `build=_build_counted_series` and the like in `monitor_panels.py`. */
export const COUNTED_PANELS = [
  'product_figures',
  'projects_by_format',
  'active_workspaces',
  'quality_scores',
  'sign_up_steps',
  'free_plan_use',
];

/**
 * Product use (#8192), in the design's numbers: eight formats, three spans of activity, five sign-up
 * steps of which the fourth loses the most, and a Free plan of five projects. Too few people
 * connected an agent to be told how many.
 */
function productAnswers(): PanelAnswer[] {
  const count = { counted_at: COUNTED_AT, old: false };
  /** A number that was `less` lower until the count of 11:37. */
  const counted = (now: number, less: number) => ANSWER_TIMES.map((t) => (t < COUNTED_AT ? now - less : now));
  const countedSeries = (panel: string, lines: [id: string, name: string, now: number, less: number][], more: Partial<PanelAnswer> = {}) => {
    const answer = series(panel, 'n', lines.map(([id, name, now, less]) => [id, name, counted(now, less)]), more);
    return { ...answer, ...count, series: answer.series.map((each, i) => ({ ...each, latest: lines[i][2] })) };
  };
  const formats: [id: string, name: string, now: number, less: number][] = [
    ['openapi', 'OpenAPI', 742, 3],
    ['json-schema', 'JSON Schema', 164, 1],
    ['asyncapi', 'AsyncAPI', 131, 0],
    ['protobuf', 'Protobuf', 118, 1],
    ['graphql', 'GraphQL', 96, 0],
    ['arazzo', 'Arazzo', 58, 0],
    ['avro', 'Avro', 47, 0],
    ['other', 'Other', 31, 0],
  ];
  const steps: [id: string, name: string, people: number | null][] = [
    ['signed_up', 'Signed up', 312],
    ['first_import', 'Imported a first spec', 221],
    ['quality_score', 'Saw its quality score', 199],
    ['second_version', 'Imported a second version', 118],
    ['agent', 'Connected an agent over MCP', null],
  ];
  const used = [44, 61, 38, 27, 19, 34];
  return [
    {
      ...head('product_figures', 'table'),
      ...count,
      columns: [],
      rows: [
        { id: 'workspaces', cells: { figure: 'Workspaces', value: 258, note: '35 on a paid plan' } },
        { id: 'projects', cells: { figure: 'Projects in the library', value: 1387, note: null } },
        { id: 'versions', cells: { figure: 'Versions on record', value: 9412, note: null } },
        { id: 'quality_score', cells: { figure: 'Median quality score', value: 81.3, note: null } },
        { id: 'left_out', cells: { figure: 'Workspaces left out', value: 2, note: 'the owner’s own, in no count' } },
        { id: 'agents', cells: { figure: 'Agents connected now', value: 64, note: 'over MCP' } },
      ],
    },
    countedSeries('projects_by_format', formats, { chart: 'stack' }),
    countedSeries('active_workspaces', [
      ['hour', 'In the last hour', 38, -4],
      ['day', 'In the last day', 96, 1],
      ['week', 'In the last 7 days', 151, 0],
    ]),
    countedSeries('quality_scores', [
      ['median', 'Median', 81.3, 0.2],
      ['lowest_tenth', 'Lowest tenth', 58, 0],
    ]),
    series(
      'imports_by_outcome',
      'n',
      [
        ['imported', 'Imported', wave(31, 22)],
        ['imported_with_warnings', 'Imported with warnings', wave(6, 8)],
        ['failed', 'Failed', wave(1.4, 6.4)],
      ],
      { chart: 'stack' },
    ),
    series(
      'mcp_questions',
      'n',
      [
        ['spec.describe_operation', 'spec.describe_operation', wave(14, 13)],
        ['spec.search', 'spec.search', wave(9, 9)],
        ['spec.describe', 'spec.describe', wave(6, 5)],
        ['spec.list', 'spec.list', wave(4, 4)],
        ['contract_check', 'contract_check', wave(2, 2)],
      ],
      { chart: 'stack' },
    ),
    {
      ...head('sign_up_steps', 'table'),
      ...count,
      columns: [],
      rows: steps.map(([id, step, people]) => ({ id, cells: { step, people }, ...(people === null ? { too_few: true } : {}) })),
    },
    {
      ...head('free_plan_use', 'table'),
      ...count,
      columns: [],
      limit: { value: 5, label: 'Free plan' },
      rows: used.map((workspaces, n) => ({ id: String(n), cells: { used: `${n} of 5${n === 5 ? ', the limit' : ''}`, workspaces } })),
    },
  ];
}

/**
 * Cost of watching (#8195): the metrics database under each of its budgets, and 1,840 numbers kept,
 * most of them its own.
 */
function costAnswers(): PanelAnswer[] {
  const budget = (value: number) => ({ limit: { value, label: 'Budget' } });
  const sources: [id: string, numbers: number, every: number | null][] = [
    ['services', 412, 15],
    ['postgres', 96, 30],
    ['statements', 40, 30],
    ['containers', 208, 15],
    ['machine', 18, 15],
    ['proxy', 21, 15],
    ['probe', 30, 60],
    ['counts', 58, 3600],
    ['browser', 5, null],
    ['self', 952, 15],
  ];
  return [
    {
      ...head('watching_cost', 'table'),
      columns: [],
      rows: [
        { id: 'numbers_kept', unit: 'n', cells: { figure: 'Numbers kept over time', value: 1840 } },
        { id: 'readings_per_minute', unit: 'n', cells: { figure: 'Readings a minute', value: 7204.6 } },
        { id: 'history_kept_days', unit: 'n', cells: { figure: 'History kept for', value: 60 } },
        { id: 'history_on_disk', unit: 'mb', cells: { figure: 'History on disk', value: 410.2, budget: 2048 } },
        {
          id: 'metrics_database_processor',
          unit: 'pct',
          cells: { figure: 'Metrics database processor', value: 0.62, budget: 2 },
        },
        { id: 'metrics_database_memory', unit: 'mb', cells: { figure: 'Metrics database memory', value: 141.3, budget: 256 } },
      ],
    },
    {
      ...head('number_sources', 'table'),
      columns: [],
      rows: sources.map(([id, numbers, every]) => ({ id, cells: { source: id, numbers, every } })),
    },
    series(
      'metrics_database_processor',
      'pct',
      [['metrics_database', 'Metrics database', ANSWER_TIMES.map((_, i) => 0.5 + 0.2 * heat(i))]],
      budget(2),
    ),
    series(
      'metrics_database_memory',
      'mb',
      [['metrics_database', 'Metrics database', ANSWER_TIMES.map((_, i) => 138 + (i % 7))]],
      budget(256),
    ),
    series('history_on_disk', 'mb', [['history', 'History', ANSWER_TIMES.map((_, i) => 406 + i * 0.07)]], budget(2048)),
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
    series(
      'requests_by_client',
      'perSec',
      [
        ['web', 'Web app', wave(84, 79)],
        ['mcp', 'MCP agents', wave(38, 36)],
        ['api_key', 'API keys', wave(29, 27)],
        ['ci', 'CI actions', wave(16, 15)],
        ['cli', 'Command line', wave(15, 14)],
      ],
      { chart: 'stack' },
    ),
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
    ...outsideAnswers(),
    ...recordAnswers(),
    ...productAnswers(),
    ...jobsAnswers(),
    ...databaseAnswers(),
    ...machinesAnswers(),
    ...safetyAnswers(),
    ...costAnswers(),
  ];
  return Object.fromEntries(answers.map((answer) => [answer.panel, answer]));
}

/** The panels PostgreSQL feeds: `from_postgres` in `apiome-rest/src/app/monitor_panels.py`. */
const POSTGRES_PANELS = [
  'jobs_waiting',
  'jobs_oldest_waiting',
  'job_run_time',
  'scheduler_lag',
  'job_lease_expiries',
  'connections_by_service',
  'statement_time',
  'lock_waits',
  'cache_hit_ratio',
  'longest_transaction',
  'write_ahead_log',
  'dead_rows',
  'table_sizes',
  'transactions',
  'checkpoints',
  'temporary_files',
  'rows_read',
];

/** The track record's panels: `source="postgres"` in `apiome-rest/src/app/monitor_panels.py`. */
export const RECORD_PANELS = ['track_record', 'days_on_target', 'deploys_per_week', 'incidents'];

/**
 * Stop PostgreSQL: what it feeds has no reading after `last`, the track record, which is read from
 * it, is unavailable, and the `database` panel says so.
 *
 * @param answers The answers to change (as {@link monitorAnswers} made them).
 * @param last Its last reading, in epoch milliseconds.
 */
export function stopPostgres(answers: Record<string, PanelAnswer>, last: number): void {
  Object.assign(answers.database, databaseRow('unreachable', last));
  for (const panel of RECORD_PANELS) {
    answers[panel] = { panel, kind: 'table', status: 'unavailable', detail: 'PostgreSQL did not answer.' };
  }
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
