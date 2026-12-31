/**
 * Sample data for the operations chart gallery (OPS-1.7, #8178).
 *
 * The same simulated incident as `docs/mockups/ops-dashboard/index.html` — an export that fills
 * the queue, slows REST and fills the database — generated from the mockup's own smooth noise,
 * so the gallery can be laid side by side with the design. Two things differ on purpose:
 *
 * - **The clock is pinned** ({@link GALLERY_NOW}) and every label is in UTC, so the page and its
 *   screenshots are the same on every machine and every day.
 * - **There are gaps**: the metrics collector restarts for ten minutes during the incident, so the
 *   gallery shows that a gap is drawn as a gap.
 */

import type { HealthLevel, HealthRow, OpsEvent, Reading, TimeSeries } from '@/app/components/ui/opsCharts';

const M = 60_000;
const H = 60 * M;
const D = 24 * H;

/** The gallery's "now": 2026-12-24 18:00 UTC, the day the design was approved. */
export const GALLERY_NOW = Date.UTC(2026, 11, 24, 18, 0, 0);

/** When the incident starts, as in the mockup: 160 minutes before now. */
const T0 = GALLERY_NOW - 160 * M;

/** The collector's ten-minute restart: readings in here are missing. */
const GAP: readonly [number, number] = [T0 + 70 * M, T0 + 80 * M];

/** The ranges the gallery offers, in milliseconds. */
export const GALLERY_RANGES = { '1h': H, '6h': 6 * H, '24h': D } as const;

/** A range's id. */
export type GalleryRangeId = keyof typeof GALLERY_RANGES;

const hash = (a: number, b: number) => {
  const x = Math.sin(a * 127.1 + b * 311.7) * 43758.5453;
  return x - Math.floor(x);
};
const noise = (s: number, t: number, p: number) => {
  const u = t / p;
  const i = Math.floor(u);
  const f = u - i;
  const k = f * f * (3 - 2 * f);
  return (hash(s, i % 99991) * (1 - k) + hash(s, (i + 1) % 99991) * k) * 2 - 1;
};
const nz = (s: number, t: number) => 0.5 * noise(s, t, 5 * H) + 0.3 * noise(s + 1, t, 40 * M) + 0.2 * noise(s + 2, t, 4 * M);
const day = (t: number) => {
  const d = new Date(t);
  return 0.62 + 0.38 * Math.sin(((d.getUTCHours() + d.getUTCMinutes() / 60 - 8.5) / 24) * 2 * Math.PI);
};
const bump = (t: number, a: number, b: number, r = 9 * M, d = 16 * M) => {
  const x = t - T0 - a * M;
  const y = t - T0 - b * M;
  return x < 0 ? 0 : x < r ? x / r : y < 0 ? 1 : Math.exp(-y / d);
};
const inc = (t: number) => bump(t, 14, 58) * (1 + 0.22 * nz(700, t) + 0.1 * noise(703, t, 7 * M));
const jobs = (t: number) => bump(t, 2, 62) * (1 + 0.2 * nz(705, t) + 0.08 * noise(708, t, 9 * M));
const spike = (t: number) => Math.max(0, noise(77, t, 50 * M) - 0.72) * 2.2;
const rps = (t: number) => 210 * day(t) * (1 + 0.18 * nz(1, t));
const LAT = { p50: [34, 0.9], p95: [170, 3.1], p99: [410, 5.6] } as const;
const lat = (q: keyof typeof LAT) => (t: number) =>
  LAT[q][0] * (1 + 0.16 * nz(q.length + q.charCodeAt(1), t) + spike(t) * 0.5 + inc(t) * LAT[q][1]);
const err = (t: number) => Math.max(0.01, 0.06 + 0.05 * nz(9, t) + spike(t) * 0.1 + inc(t) * 2.3);
const lvl = (v: number): HealthLevel => (v > 0.75 ? 2 : v > 0.35 ? 1 : 0);

/** Is this moment inside the collector's restart? */
const missing = (t: number) => t >= GAP[0] && t < GAP[1];

/** The event marks of the mockup. */
export const GALLERY_EVENTS: readonly OpsEvent[] = [
  { t: GALLERY_NOW - 26 * H, kind: 'deploy', label: 'REST 1.984.0' },
  { t: T0 - 7 * M, kind: 'deploy', label: 'REST 1.984.1' },
  { t: T0 + 22 * M, kind: 'alert', label: 'Oldest export waiting over 5 min' },
  { t: T0 + 58 * M, kind: 'change', label: 'Export pool raised from 2 to 4' },
];

/**
 * `n` evenly spaced times ending at now.
 *
 * @param width The range's width.
 * @param n How many readings.
 * @returns Ascending times.
 */
export function rangeTimes(width: number, n = 300): number[] {
  return Array.from({ length: n }, (_, i) => GALLERY_NOW - width + (width * i) / (n - 1));
}

/**
 * A series sampled at `times`, with its previous period, with or without the collector gap.
 *
 * @param id Id.
 * @param name Name.
 * @param f Value at a time.
 * @param times Times.
 * @param width The range's width (the previous period is this far back).
 * @param gappy Leave the collector's restart out.
 * @returns The series.
 */
function sample(id: string, name: string, f: (t: number) => number, times: readonly number[], width: number, gappy = true): TimeSeries {
  const at = (t: number): Reading => (gappy && missing(t) ? null : f(t));
  return { id, name, values: times.map(at), previous: times.map((t) => f(t - width)) };
}

/** Everything the gallery draws for one range. */
export interface GallerySample {
  times: number[];
  latency: TimeSeries[];
  errors: TimeSeries[];
  byResult: TimeSeries[];
  byClient: TimeSeries[];
  queue: TimeSeries[];
  health: HealthRow[];
  alerts: HealthRow[];
  heatTimes: number[];
  heatCounts: (number[] | null)[];
  heatP99: Reading[];
  containers: { name: string; values: Reading[] }[];
}

/** Latency bucket upper bounds, ms — the histogram's 12 buckets (#8173). */
export const LATENCY_BUCKETS = [5, 10, 20, 40, 80, 160, 320, 640, 1280, 2560, 5120, 10240] as const;

/**
 * Build the gallery's data for a range.
 *
 * @param width The range's width.
 * @param n Readings per series.
 * @returns The sample.
 */
export function gallerySample(width: number, n = 300): GallerySample {
  const times = rangeTimes(width, n);
  const p99 = lat('p99');
  const share = (t: number, i: number) => {
    const mu = Math.log2(lat('p50')(t) / 5);
    const z = i + 0.5 - mu;
    const w = 1.15 + inc(t) * 0.5;
    return Math.exp(-(z * z) / (2 * w * w)) + inc(t) * 0.34 * Math.exp(-((i - 8.6) ** 2) / 1.6) + 0.012 * Math.exp(-((i - 6.5) ** 2) / 3);
  };
  const heatTimes = rangeTimes(width, 90);
  const KINDS: [string, number, number][] = [['Import', 9, 0.25], ['Export', 14, 1], ['Auto-export', 20, 0.55], ['Lint', 5, 0.12]];
  const SERVICES: [string, (t: number) => HealthLevel][] = [
    ['UI', (t) => lvl(inc(t) * 0.6)],
    ['Browse', () => 0],
    ['REST', (t) => lvl(inc(t))],
    ['MCP', (t) => lvl(inc(t) * 0.45)],
    ['Mock', () => 0],
    ['Worker', (t) => lvl(jobs(t))],
    ['Scheduler', () => 0],
  ];
  const CONT: [string, number][] = [['caddy', 12], ['ui', 24], ['browse', 14], ['rest', 38], ['mcp', 16], ['mock', 9], ['worker', 31], ['scheduler', 5], ['postgres', 34], ['minio', 7]];
  const extra: Record<string, number> = { rest: 38, postgres: 49, ui: 12 };

  return {
    times,
    latency: [
      sample('p50', 'p50', lat('p50'), times, width),
      sample('p95', 'p95', lat('p95'), times, width),
      sample('p99', 'p99', p99, times, width),
    ],
    errors: [sample('5xx', '5xx', err, times, width)],
    byResult: [
      sample('ok', '2xx and 3xx', (t) => rps(t) * (0.955 - inc(t) * 0.03), times, width),
      sample('4xx', '4xx', (t) => rps(t) * 0.042 * (1 + 0.4 * nz(4, t)), times, width),
      sample('5xx', '5xx', (t) => (rps(t) * err(t)) / 100, times, width),
    ].map((s, i) => ({ ...s, tone: (['indigo', 'amber', 'red'] as const)[i] })),
    byClient: (
      [['Web app', 0.46], ['MCP agents', 0.21], ['API keys', 0.16], ['CI actions', 0.09], ['Command line', 0.08]] as const
    ).map(([name, k], i) => sample(`client-${i}`, name, (t) => rps(t) * k * (1 + 0.25 * nz(40 + i * 5, t)), times, width, false)),
    queue: KINDS.map(([name, b, k], i) =>
      sample(`queue-${i}`, name, (t) => Math.max(0, b * 0.22 * (1 + 0.6 * nz(100 + i * 7, t)) + jobs(t) * k * 150), times, width, false),
    ),
    health: SERVICES.map(([name, f]) => ({
      name,
      // The mock's probe was down for the collector restart too: its row shows the gap.
      levels: times.map((t) => (name === 'Mock' && missing(t) ? null : f(t))),
    })),
    alerts: (
      [
        ['Job waiting over 5 min', (t: number) => (jobs(t) > 0.35 ? 2 : 0)],
        ['Job leases expiring', (t: number) => (jobs(t) > 0.85 ? 2 : 0)],
        ['p99 over 1 s', (t: number) => (p99(t) > 1000 ? 2 : 0)],
        ['5xx over 1%', (t: number) => (err(t) > 1 ? 2 : 0)],
        ['Certificate under 30 days', () => 1],
        ['Disk over 90%', () => 0],
      ] as const
    ).map(([name, f]) => ({ name, levels: times.map((t) => f(t) as HealthLevel) })),
    heatTimes,
    heatCounts: heatTimes.map((t) =>
      missing(t) ? null : LATENCY_BUCKETS.map((_, i) => Math.round(share(t, i) * rps(t) * 60 * (0.82 + 0.36 * hash(i * 7 + 3, Math.floor(t / M))))),
    ),
    heatP99: heatTimes.map((t) => (missing(t) ? null : p99(t))),
    containers: CONT.map(([name, c], i) => ({
      name,
      values: times.map((t) =>
        Math.min(100, Math.max(1, c * day(t) * 1.2 * (1 + 0.35 * nz(500 + i * 5, t)) + inc(t) * (extra[name] ?? 2) + (name === 'worker' ? jobs(t) * 61 : 0))),
      ),
    })),
  };
}

/** The matrix of the mockup: failures by format and stage. */
export const FAILURE_MATRIX = (() => {
  const rows = ['OpenAPI', 'AsyncAPI', 'GraphQL', 'Protobuf', 'Avro', 'RAML', 'WSDL', 'Postman'];
  const columns = ['Fetch', 'Parse', 'Convert', 'Validate', 'Write', 'Deliver'];
  const counts = rows.map((_, i) =>
    columns.map((__, j) => Math.round(hash(i + 3, j + 9) ** 4 * 11 + (i === 0 && j > 3 ? 19 : 0) + (i === 5 && j === 1 ? 13 : 0))),
  );
  return { rows, columns, counts };
})();

/** Disk use over the last 30 days, one reading every 8 hours. */
export const DISK_HISTORY = (() => {
  const a = GALLERY_NOW - 30 * D;
  const times = Array.from({ length: 90 }, (_, i) => a + ((GALLERY_NOW - a) * i) / 89);
  const values = times.map((t) => 58 + ((t - a) / (30 * D)) * 13 + 0.8 * nz(600, t) + (t > T0 ? 1.6 : 0));
  return { times, values };
})();

/**
 * The stress test: `panels` single-series charts of `points` readings each.
 *
 * @param width The range's width.
 * @param panels How many charts.
 * @param points Readings per chart.
 * @returns The charts' series.
 */
export function stressSeries(width: number, panels = 30, points = 300): { times: number[]; series: TimeSeries[][] } {
  const times = rangeTimes(width, points);
  const series = Array.from({ length: panels }, (_, p) => [
    sample(`s${p}`, `Series ${p + 1}`, (t) => 50 + 40 * nz(1000 + p * 11, t) + inc(t) * 20, times, width, false),
  ]);
  return { times, series };
}
