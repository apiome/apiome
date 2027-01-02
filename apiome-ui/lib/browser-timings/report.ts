/**
 * What a browser reports about one page view, and how many page views report (OPS-1.15, #8188).
 *
 * For 1 page view in 10, a page of the web app or of Browse reports two timings to its own server: how long
 * its largest part took to show, and how long it took to react to a click or a key. Browse re-exports this
 * folder, so both apps send the same report.
 *
 * - **The setting.** `APIOME_BROWSER_TIMINGS_SAMPLE_RATE` is read by the server for every page it sends
 *   ({@link sampleRate}) and travels in a `Server-Timing` response header ({@link serverTimingHeader}), which
 *   the browser shows to the page ({@link sampleRateOf}). So it also holds for a page that was rendered
 *   when the app was built, and asks for no request. At 0 there is no header, and the browser sends nothing.
 * - **The report.** A page template and the two timings ({@link BrowserTimings}). {@link readReport} refuses
 *   anything else.
 * - **The template, never the path.** {@link routeTemplate} looks the path up in the app's list of pages:
 *   `/tenant/acme-corp` is `/tenant/[tenantSlug]`. A path that is on no list is not reported.
 *
 * Pure: no React, no Node, no request. Runs in the browser, on the server and in the edge runtime.
 */

/** Where a page sends its report, under the app's base path. */
export const BROWSER_TIMINGS_PATH = '/api/browser-timings';

/** The share of page views that report when the setting is unset: 1 in 10. */
export const DEFAULT_SAMPLE_RATE = 0.1;

/** The name of the sampling rate in the `Server-Timing` header. */
export const SERVER_TIMING_NAME = 'apiome-browser-timings';

/** The longest timing reported, in milliseconds; a longer one is sent as this. REST accepts no more. */
export const MAX_TIMING_MS = 60_000;

/** One page view's report. At least one of the timings is there. */
export interface BrowserTimings {
  /** The page's template, such as `/tenant/[tenantSlug]`. */
  route: string;
  /** Largest contentful paint, in milliseconds. */
  page_load_ms?: number;
  /** Interaction to next paint, in milliseconds. */
  click_delay_ms?: number;
}

/**
 * The share of page views that report.
 *
 * @param env - The environment; `APIOME_BROWSER_TIMINGS_SAMPLE_RATE` is a number from 0 (off) to 1 (all).
 * @returns The share. {@link DEFAULT_SAMPLE_RATE} when it is unset or blank; 0 for anything that is not such
 *   a number, so a mistake (`10`, `off`) measures nobody.
 */
export function sampleRate(env: Record<string, string | undefined>): number {
  const raw = env.APIOME_BROWSER_TIMINGS_SAMPLE_RATE?.trim();
  if (!raw) return DEFAULT_SAMPLE_RATE;
  const rate = Number(raw);
  return rate >= 0 && rate <= 1 ? rate : 0;
}

/**
 * The header that tells a page the sampling rate.
 *
 * @param rate - The share of page views that report.
 * @returns The `Server-Timing` value, or null at 0: the page is then told nothing and sends nothing.
 */
export function serverTimingHeader(rate: number): string | null {
  return rate > 0 ? `${SERVER_TIMING_NAME};dur=${rate}` : null;
}

/**
 * The sampling rate a page was sent with.
 *
 * @param timing - The browser's `performance`.
 * @returns The rate, or 0 when the page came without one, or the browser does not show it (over plain HTTP it
 *   shows it for `localhost` only).
 */
export function sampleRateOf(timing: Pick<Performance, 'getEntriesByType'>): number {
  const [navigation] = timing.getEntriesByType('navigation') as PerformanceNavigationTiming[];
  return navigation?.serverTiming?.find((entry) => entry.name === SERVER_TIMING_NAME)?.duration ?? 0;
}

/** How closely a template's segment names a path's: a word, one parameter, or the rest of the path. */
type Closeness = 0 | 1 | 2;

/**
 * Match a path's segments with a template's.
 *
 * @param path - The path's segments.
 * @param template - The template's segments.
 * @returns How close each segment of the template is, or null when the path is not one of its pages.
 */
function match(path: readonly string[], template: readonly string[]): Closeness[] | null {
  const closeness: Closeness[] = [];
  for (const [index, segment] of template.entries()) {
    if (segment.startsWith('[[...')) return [...closeness, 2];
    if (path[index] === undefined) return null;
    if (segment.startsWith('[...')) return [...closeness, 2];
    if (segment.startsWith('[')) closeness.push(1);
    else if (segment === path[index]) closeness.push(0);
    else return null;
  }
  return path.length === template.length ? closeness : null;
}

/** The segments of a path or a template. */
function segmentsOf(path: string): string[] {
  return path.split('/').filter(Boolean);
}

/**
 * The template of the page at a path, as Next.js picks it: a word before a parameter, and a parameter before
 * the rest of the path.
 *
 * @param pathname - The path, without the app's base path.
 * @param templates - The app's page templates.
 * @returns The template, or null when no page is there.
 */
export function routeTemplate(pathname: string, templates: readonly string[]): string | null {
  const path = segmentsOf(pathname);
  let best: { template: string; rank: string } | null = null;
  for (const template of templates) {
    const closeness = match(path, segmentsOf(template));
    if (!closeness) continue;
    const rank = closeness.join('');
    if (!best || rank < best.rank) best = { template, rank };
  }
  return best?.template ?? null;
}

/** Whether a value is a timing REST accepts. */
function isTiming(value: unknown): value is number {
  return typeof value === 'number' && value >= 0 && value <= MAX_TIMING_MS;
}

/**
 * Read a report a browser sent.
 *
 * @param body - The parsed JSON body.
 * @param templates - The app's page templates.
 * @returns The report, or null when it is anything but one of the templates and one or both timings. A field
 *   of any other name refuses it, so nothing that names a person or a workspace can travel along.
 */
export function readReport(body: unknown, templates: readonly string[]): BrowserTimings | null {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return null;
  const { route, page_load_ms, click_delay_ms, ...rest } = body as Record<string, unknown>;
  if (Object.keys(rest).length > 0 || typeof route !== 'string' || !templates.includes(route)) return null;
  const timings = { page_load_ms, click_delay_ms };
  const given = Object.entries(timings).filter(([, value]) => value !== undefined);
  if (given.length === 0 || !given.every(([, value]) => isTiming(value))) return null;
  return { route, ...(Object.fromEntries(given) as Omit<BrowserTimings, 'route'>) };
}
