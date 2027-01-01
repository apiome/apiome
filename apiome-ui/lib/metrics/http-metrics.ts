/**
 * Request metrics in the Prometheus format for the Next.js servers: apiome-ui and Browse (OPS-1.3, #8174).
 *
 * REST publishes them since OPS-1.2 (#8173, `apiome-rest/src/app/prometheus_metrics.py`), MCP and the mock
 * since OPS-1.3. This module gives the Next.js servers **the same names, labels and buckets**, so one query
 * covers every service:
 *
 * - `apiome_http_request_duration_seconds`: time to answer a request, a histogram by `route`, `method` and
 *   `status_class`, with REST's twelve buckets ({@link REQUEST_DURATION_BUCKETS});
 * - `apiome_http_requests_in_flight`: requests being answered now;
 * - `apiome_http_server_errors_total`: requests answered with a 5xx status, by `route` and `method`;
 * - `apiome_event_loop_delay_seconds`: how late the event loop runs a timer, a histogram without labels
 *   ({@link watchEventLoop}; OPS-1.12, #8185);
 * - `apiome_build_info`: always 1, with the server's release as `version` (OPS-1.13, #8186).
 *
 * A server adds counters of its own ({@link HttpMetrics.counter}); apiome-ui counts sign-ins.
 *
 * **How requests are seen.** Node publishes every request of every HTTP server on the
 * `http.server.request.start` diagnostics channel, before Next.js sees it ({@link watchRequests}). A
 * request is in flight until its response closes: answered, or the caller gone. So a stream that closes is
 * no longer counted at the next scrape.
 *
 * **Served privately.** {@link startMetricsServer} answers on `APIOME_METRICS_PORT`, a port of its own that
 * no proxy forwards to. Unset, nothing listens.
 *
 * **Labels are bounded.** A route is one of a few fixed names ({@link routeLabeler}), never the path asked
 * for; a method outside {@link KNOWN_METHODS} is `other`. No label holds a workspace, a user or a URL.
 *
 * **One per process.** Next.js bundles `instrumentation.ts` and each route apart, so each bundle has its own
 * copy of this module. The metrics live on `globalThis` ({@link httpMetrics}) so every copy records into one.
 *
 * Server-only (`node:http`, `node:diagnostics_channel`).
 */

import { subscribe, unsubscribe } from 'node:diagnostics_channel';
import { createServer, type IncomingMessage, type Server, type ServerResponse } from 'node:http';

/** Request-time bucket bounds in seconds, as REST's: 5 ms doubling eleven times to 10.24 s. `+Inf` follows. */
export const REQUEST_DURATION_BUCKETS: readonly number[] = [
  0.005, 0.01, 0.02, 0.04, 0.08, 0.16, 0.32, 0.64, 1.28, 2.56, 5.12, 10.24,
];

/** Event loop delay bucket bounds in seconds, as MCP's and the mock's: 1 ms doubling to 4.096 s. `+Inf` follows. */
export const LOOP_DELAY_BUCKETS: readonly number[] = [
  0.001, 0.002, 0.004, 0.008, 0.016, 0.032, 0.064, 0.128, 0.256, 0.512, 1.024, 2.048, 4.096,
];

/** Milliseconds between two readings of the event loop's delay. */
export const LOOP_DELAY_INTERVAL_MS = 50;

/** The HTTP methods that keep their name as a label; any other is {@link OTHER}. */
export const KNOWN_METHODS: ReadonlySet<string> = new Set(['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS']);

/** Any label value outside its closed set. */
export const OTHER = 'other';

/** The route of every request no fixed name covers: a page. */
export const PAGE_ROUTE = 'page';

/** The status recorded for a request whose caller went away before it was answered, as nginx logs it. */
export const CLIENT_CLOSED_REQUEST = 499;

/** The `Content-Type` of the text format the metrics database reads. */
export const CONTENT_TYPE = 'text/plain; version=0.0.4; charset=utf-8';

/** The Node diagnostics channel every HTTP server publishes a request's start on. */
export const REQUEST_START_CHANNEL = 'http.server.request.start';

/**
 * The `method` label.
 *
 * @param method - The request's method.
 * @returns Its name when it is a known one, else {@link OTHER}.
 */
export function methodLabel(method: string | undefined | null): string {
  const name = String(method ?? '').toUpperCase();
  return KNOWN_METHODS.has(name) ? name : OTHER;
}

/**
 * The `status_class` label.
 *
 * @param statusCode - The status answered.
 * @returns `2xx`, `4xx`, `5xx` …; {@link OTHER} out of range.
 */
export function statusClass(statusCode: number): string {
  const code = Math.trunc(Number(statusCode));
  return code >= 100 && code <= 599 ? `${Math.trunc(code / 100)}xx` : OTHER;
}

/** Which fixed `route` names a server gives. */
export interface RouteNames {
  /** Path prefixes that are a route each, most specific first (`/api/auth` before `/api`). */
  prefixes: readonly string[];
  /** Paths that are a route each (`/livez`). */
  exact?: readonly string[];
  /** A base path every request starts with, removed before matching (Browse's `NEXT_PUBLIC_BASE_PATH`). */
  basePath?: string;
}

/**
 * Build a server's `route` labeller.
 *
 * @param names - The server's fixed route names.
 * @returns A function from a request URL (`/api/projects/42?x=1`) to its label: the first prefix the path
 *   is under, an exact path, or {@link PAGE_ROUTE}. Never the path itself, so an unknown path adds no series.
 */
export function routeLabeler(names: RouteNames): (url: string | undefined) => string {
  const exact = new Set(names.exact ?? []);
  const basePath = (names.basePath ?? '').replace(/\/+$/, '');
  return (url) => {
    let path = String(url ?? '/').split(/[?#]/, 1)[0] || '/';
    if (basePath && (path === basePath || path.startsWith(`${basePath}/`))) path = path.slice(basePath.length) || '/';
    for (const prefix of names.prefixes) {
      if (path === prefix || path.startsWith(`${prefix}/`)) return prefix;
    }
    const trimmed = path.length > 1 ? path.replace(/\/+$/, '') : path;
    return exact.has(trimmed) ? trimmed : PAGE_ROUTE;
  };
}

/** One recorded request. */
export interface FinishedRequest {
  route: string;
  method: string;
  statusCode: number;
  seconds: number;
}

interface HistogramCell {
  labels: [string, string, string];
  buckets: number[];
  count: number;
  sum: number;
}

/** A counter a server adds: one name, one closed set of values for one label. */
export interface LabelledCounter {
  /** Add one for `value`; a value outside the counter's set is {@link OTHER}. */
  inc(value: string): void;
  /** The count for `value` (tests). */
  get(value: string): number;
}

interface CounterFamily {
  name: string;
  help: string;
  label: string;
  values: Map<string, number>;
}

/** Escape a label value for the text format. */
function escapeLabel(value: string): string {
  return value.replace(/\\/g, '\\\\').replace(/"/g, '\\"').replace(/\n/g, '\\n');
}

/** `{a="x",b="y"}` for the text format, labels in the order given. */
function labelText(pairs: ReadonlyArray<readonly [string, string]>): string {
  return pairs.length ? `{${pairs.map(([key, value]) => `${key}="${escapeLabel(value)}"`).join(',')}}` : '';
}

/** A number as the text format writes it. */
function numberText(value: number): string {
  if (value === Infinity) return '+Inf';
  return Number.isInteger(value) ? value.toFixed(1) : String(value);
}

/** A server's request metrics and its own counters, and their rendering in the text format. */
export class HttpMetrics {
  private inFlightCount = 0;
  private readonly histogram = new Map<string, HistogramCell>();
  private readonly serverErrors = new Map<string, { labels: [string, string]; count: number }>();
  private readonly counters = new Map<string, CounterFamily>();
  private readonly loopDelay = { buckets: LOOP_DELAY_BUCKETS.map(() => 0), count: 0, sum: 0 };

  /** The server's release, published as `apiome_build_info`; without one, it is not. */
  version: string | undefined;

  /** Requests being answered now. */
  get inFlight(): number {
    return this.inFlightCount;
  }

  /** Count one request as being answered. */
  started(): void {
    this.inFlightCount += 1;
  }

  /**
   * Record one request that is over, answered or not.
   *
   * @param request - Its route label, method, status (see {@link CLIENT_CLOSED_REQUEST}) and duration.
   */
  finished(request: FinishedRequest): void {
    this.inFlightCount = Math.max(0, this.inFlightCount - 1);
    const method = methodLabel(request.method);
    const status = statusClass(request.statusCode);
    const seconds = Math.max(0, Number(request.seconds) || 0);
    const key = `${request.route}\u0000${method}\u0000${status}`;
    const cell = this.histogram.get(key) ?? {
      labels: [request.route, method, status],
      buckets: REQUEST_DURATION_BUCKETS.map(() => 0),
      count: 0,
      sum: 0,
    };
    this.histogram.set(key, cell);
    REQUEST_DURATION_BUCKETS.forEach((bound, index) => {
      if (seconds <= bound) cell.buckets[index] += 1;
    });
    cell.count += 1;
    cell.sum += seconds;
    if (status === '5xx') {
      const errorKey = `${request.route}\u0000${method}`;
      const errors = this.serverErrors.get(errorKey) ?? { labels: [request.route, method], count: 0 };
      errors.count += 1;
      this.serverErrors.set(errorKey, errors);
    }
  }

  /**
   * Record how late the event loop ran a timer.
   *
   * @param seconds - The delay; below 0 counts as 0.
   */
  observeLoopDelay(seconds: number): void {
    const delay = Math.max(0, Number(seconds) || 0);
    LOOP_DELAY_BUCKETS.forEach((bound, index) => {
      if (delay <= bound) this.loopDelay.buckets[index] += 1;
    });
    this.loopDelay.count += 1;
    this.loopDelay.sum += delay;
  }

  /**
   * The counter `name`, made on first use: every value of `values` has a series from the start, at 0.
   *
   * @param name - Its name without `_total` (`apiome_auth_sign_ins`).
   * @param help - What it counts.
   * @param label - Its one label's name (`outcome`).
   * @param values - The label's closed set of values; anything else is counted as {@link OTHER}.
   * @returns The counter. A second call with the same name returns the same counter.
   */
  counter(name: string, help: string, label: string, values: readonly string[]): LabelledCounter {
    let family = this.counters.get(name);
    if (!family) {
      family = { name, help, label, values: new Map(values.map((value) => [value, 0])) };
      this.counters.set(name, family);
    }
    const counted = family;
    const known = (value: string) => (counted.values.has(value) ? value : OTHER);
    return {
      inc: (value) => {
        const label = known(value);
        counted.values.set(label, (counted.values.get(label) ?? 0) + 1);
      },
      get: (value) => counted.values.get(known(value)) ?? 0,
    };
  }

  /** Everything, in the Prometheus text format ({@link CONTENT_TYPE}). */
  render(): string {
    const lines: string[] = [];
    const duration = 'apiome_http_request_duration_seconds';
    lines.push(`# HELP ${duration} Time to answer a request, by route template, method and status class.`);
    lines.push(`# TYPE ${duration} histogram`);
    for (const cell of this.histogram.values()) {
      const [route, method, status] = cell.labels;
      const base: Array<[string, string]> = [['route', route], ['method', method], ['status_class', status]];
      REQUEST_DURATION_BUCKETS.forEach((bound, index) => {
        lines.push(`${duration}_bucket${labelText([...base, ['le', numberText(bound)]])} ${numberText(cell.buckets[index])}`);
      });
      lines.push(`${duration}_bucket${labelText([...base, ['le', '+Inf']])} ${numberText(cell.count)}`);
      lines.push(`${duration}_count${labelText(base)} ${numberText(cell.count)}`);
      lines.push(`${duration}_sum${labelText(base)} ${numberText(cell.sum)}`);
    }
    const errors = 'apiome_http_server_errors_total';
    lines.push(`# HELP ${errors} Requests answered with a 5xx status, by route template and method.`);
    lines.push(`# TYPE ${errors} counter`);
    for (const { labels, count } of this.serverErrors.values()) {
      lines.push(`${errors}${labelText([['route', labels[0]], ['method', labels[1]]])} ${numberText(count)}`);
    }
    lines.push('# HELP apiome_http_requests_in_flight Requests being answered now.');
    lines.push('# TYPE apiome_http_requests_in_flight gauge');
    lines.push(`apiome_http_requests_in_flight ${numberText(this.inFlightCount)}`);
    if (this.version) {
      lines.push('# HELP apiome_build_info The release this process runs, always 1.');
      lines.push('# TYPE apiome_build_info gauge');
      lines.push(`apiome_build_info${labelText([['version', this.version]])} ${numberText(1)}`);
    }
    const delay = 'apiome_event_loop_delay_seconds';
    lines.push(`# HELP ${delay} How late the event loop ran a timer.`);
    lines.push(`# TYPE ${delay} histogram`);
    LOOP_DELAY_BUCKETS.forEach((bound, index) => {
      lines.push(`${delay}_bucket${labelText([['le', numberText(bound)]])} ${numberText(this.loopDelay.buckets[index])}`);
    });
    lines.push(`${delay}_bucket${labelText([['le', '+Inf']])} ${numberText(this.loopDelay.count)}`);
    lines.push(`${delay}_count ${numberText(this.loopDelay.count)}`);
    lines.push(`${delay}_sum ${numberText(this.loopDelay.sum)}`);
    for (const family of this.counters.values()) {
      const name = `${family.name}_total`;
      lines.push(`# HELP ${name} ${family.help}`);
      lines.push(`# TYPE ${name} counter`);
      for (const [value, count] of family.values) {
        lines.push(`${name}${labelText([[family.label, value]])} ${numberText(count)}`);
      }
    }
    return `${lines.join('\n')}\n`;
  }
}

const GLOBAL_KEY = Symbol.for('apiome.httpMetrics');
const PUBLISHED_KEY = Symbol.for('apiome.httpMetrics.published');

/**
 * This process's metrics, shared by every bundle of the server (see the module comment).
 *
 * @returns The one {@link HttpMetrics} of the process.
 */
export function httpMetrics(): HttpMetrics {
  const store = globalThis as typeof globalThis & { [GLOBAL_KEY]?: HttpMetrics };
  store[GLOBAL_KEY] ??= new HttpMetrics();
  return store[GLOBAL_KEY];
}

/** What Node publishes on {@link REQUEST_START_CHANNEL}. */
export interface RequestStart {
  request: IncomingMessage;
  response: ServerResponse;
  server?: unknown;
}

/**
 * Record one request: in flight now, and recorded once its response closes.
 *
 * @param start - The request, its response and the server.
 * @param metrics - Where to record.
 * @param route - The server's route labeller ({@link routeLabeler}).
 * @param now - The clock, in milliseconds (tests).
 */
export function trackRequest(
  start: RequestStart,
  metrics: HttpMetrics,
  route: (url: string | undefined) => string,
  now: () => number = () => performance.now()
): void {
  const { request, response } = start;
  const began = now();
  metrics.started();
  let done = false;
  response.once('close', () => {
    if (done) return;
    done = true;
    try {
      metrics.finished({
        route: route(request.url),
        method: request.method ?? '',
        statusCode: response.headersSent ? response.statusCode : CLIENT_CLOSED_REQUEST,
        seconds: (now() - began) / 1000,
      });
    } catch (error) {
      // A metric must never fail the request it measures.
      console.warn('[metrics] could not record a request:', (error as Error)?.name ?? 'Error');
    }
  });
}

/** What {@link watchRequests} needs. */
export interface WatchOptions {
  /** The server's route labeller. */
  route: (url: string | undefined) => string;
  /** Where to record; the process's {@link httpMetrics} by default. */
  metrics?: HttpMetrics;
  /** A server whose requests are not counted: the metrics server itself. */
  ignore?: () => unknown;
}

/**
 * Count every request of this process's HTTP servers. Called once, at startup.
 *
 * @param options - The route labeller, and what to ignore.
 * @returns A function that stops watching (tests).
 */
export function watchRequests(options: WatchOptions): () => void {
  const metrics = options.metrics ?? httpMetrics();
  const listener = (message: unknown) => {
    const start = message as RequestStart;
    if (!start?.request || !start?.response) return;
    if (options.ignore && start.server !== undefined && start.server === options.ignore()) return;
    trackRequest(start, metrics, options.route);
  };
  subscribe(REQUEST_START_CHANNEL, listener);
  return () => {
    unsubscribe(REQUEST_START_CHANNEL, listener);
  };
}

/**
 * Record how late the event loop is, every {@link LOOP_DELAY_INTERVAL_MS}: a repeating timer, and how much
 * later than asked each run came. Whatever else waits for the loop waits as long. The timer never keeps
 * the process alive.
 *
 * @param metrics - Where to record; the process's {@link httpMetrics} by default.
 * @param intervalMs - Milliseconds between two readings.
 * @returns A function that stops watching (tests).
 */
export function watchEventLoop(
  metrics: HttpMetrics = httpMetrics(),
  intervalMs: number = LOOP_DELAY_INTERVAL_MS
): () => void {
  let last = performance.now();
  const timer = setInterval(() => {
    const now = performance.now();
    metrics.observeLoopDelay((now - last - intervalMs) / 1000);
    last = now;
  }, intervalMs);
  timer.unref();
  return () => clearInterval(timer);
}

/**
 * The port `APIOME_METRICS_PORT` names.
 *
 * @param raw - The variable's value.
 * @returns The port, or null when it is unset, blank or not a port (1 to 65535).
 */
export function metricsPort(raw: string | undefined = process.env.APIOME_METRICS_PORT): number | null {
  const text = raw?.trim() ?? '';
  if (!/^\d+$/.test(text)) return null;
  const port = Number(text);
  return port >= 1 && port <= 65535 ? port : null;
}

/**
 * Serve the metrics in the Prometheus text format on a port of their own. Any path answers.
 *
 * @param port - The port; null serves nothing.
 * @param metrics - What to serve; the process's {@link httpMetrics} by default.
 * @param host - The address to listen on: every interface, so the metrics database reaches it over the
 *   Compose network. Publish the port nowhere.
 * @returns The server, or null when no port was given. A port that cannot be opened is logged, and the
 *   app runs on without metrics.
 */
export function startMetricsServer(
  port: number | null,
  metrics: HttpMetrics = httpMetrics(),
  host = '0.0.0.0'
): Server | null {
  if (port === null) return null;
  const server = createServer((request, response) => {
    if (request.method !== 'GET' && request.method !== 'HEAD') {
      response.writeHead(405, { Allow: 'GET, HEAD' }).end();
      return;
    }
    const body = metrics.render();
    response.writeHead(200, { 'Content-Type': CONTENT_TYPE, 'Content-Length': Buffer.byteLength(body) });
    response.end(request.method === 'HEAD' ? undefined : body);
  });
  server.on('error', (error: NodeJS.ErrnoException) => {
    console.warn(`[metrics] not serving metrics on port ${port}: ${error.code ?? error.name}`);
  });
  server.listen(port, host);
  server.unref();
  return server;
}

/**
 * Publish this process's metrics: count its requests and, when `APIOME_METRICS_PORT` is set, watch the event
 * loop and serve them.
 *
 * @param route - The server's route labeller.
 * @param port - The metrics port; `APIOME_METRICS_PORT` by default.
 * @param version - The server's release, from its own `package.json`; without one it publishes none.
 * @returns The metrics server, or null without a port.
 */
export function publishMetrics(
  route: (url: string | undefined) => string,
  port: number | null = metricsPort(),
  version?: string
): Server | null {
  const store = globalThis as typeof globalThis & { [PUBLISHED_KEY]?: { server: Server | null } };
  if (store[PUBLISHED_KEY]) return store[PUBLISHED_KEY].server; // once per process, however often called
  const published: { server: Server | null } = { server: null };
  store[PUBLISHED_KEY] = published;
  httpMetrics().version = version;
  watchRequests({ route, ignore: () => published.server });
  if (port !== null) watchEventLoop();
  published.server = startMetricsServer(port);
  return published.server;
}
