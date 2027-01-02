/**
 * Measure one page view in the browser, and report it when the visitor leaves (OPS-1.15, #8188).
 *
 * - **Page load** is the largest contentful paint: when the largest image or text of the page was shown. A page
 *   that was hidden before that, such as one opened in a background tab, has none.
 * - **The delay after a click** is the interaction to next paint: of all clicks, taps and keys, the slowest
 *   (of more than 50, the slowest 1 in 50 are left out), from the press to the next picture on the screen.
 *
 * Both are the browser's own (`PerformanceObserver`); one it does not offer is left out. They are the numbers of
 * the document: a page view begins when it is loaded and ends when it is first hidden, and the moves between
 * screens that load no document are part of it.
 *
 * Browser-only. Loaded only for a page view that reports.
 */

import { MAX_TIMING_MS, routeTemplate, type BrowserTimings } from './report';

/** The shortest event the browser is asked for, in milliseconds (the least it allows). */
const SHORTEST_EVENT_MS = 16;

/** How many interactions one of the slowest is left out for. */
const INTERACTIONS_PER_OUTLIER = 50;

/** How many of the slowest interactions are kept: enough for 500. */
const SLOWEST_KEPT = 10;

/** An event's timing, with what the DOM types do not have yet. */
type EventTiming = PerformanceEntry & { interactionId?: number };

/** The slowest interactions of a page view. */
export class Interactions {
  private readonly slowest = new Map<number, number>();
  private readonly seen = new Set<number>();

  /**
   * Add one event. A click is several (pressed, released, clicked) with one interaction id, and lasts as
   * long as its slowest. An event without an id (a move, a scroll) is no interaction.
   *
   * @param event - The browser's entry.
   */
  add(event: EventTiming): void {
    // Browsers that give no ids still time the first click.
    const id = event.interactionId ?? (event.entryType === 'first-input' ? -1 : 0);
    if (!id) return;
    this.seen.add(id);
    this.slowest.set(id, Math.max(event.duration, this.slowest.get(id) ?? 0));
    if (this.slowest.size > SLOWEST_KEPT) {
      const [fastest] = [...this.slowest].sort(([, a], [, b]) => a - b)[0];
      this.slowest.delete(fastest);
    }
  }

  /** The interaction to next paint in milliseconds, or undefined when there was no interaction. */
  delay(): number | undefined {
    const durations = [...this.slowest.values()].sort((a, b) => b - a);
    const leftOut = Math.floor(this.seen.size / INTERACTIONS_PER_OUTLIER);
    return durations[Math.min(leftOut, durations.length - 1)];
  }
}

/** Whether the page has been hidden since it began to load. */
function wasHidden(): boolean {
  return (
    document.visibilityState === 'hidden' ||
    performance.getEntriesByType('visibility-state').some((entry) => entry.name === 'hidden')
  );
}

/** When the visitor saw the page begin: later than 0 for one the browser prepared ahead. */
function shownAt(): number {
  const [navigation] = performance.getEntriesByType('navigation') as Array<
    PerformanceNavigationTiming & { activationStart?: number }
  >;
  return navigation?.activationStart ?? 0;
}

/**
 * Watch one type of entry, the ones already recorded included.
 *
 * @param type - The entry type.
 * @param each - Called with each entry.
 * @returns A function that reads what is left and stops, or null when the browser has no such entries.
 */
function watch(type: string, each: (entry: PerformanceEntry) => void): (() => void) | null {
  if (!PerformanceObserver.supportedEntryTypes?.includes(type)) return null;
  const observer = new PerformanceObserver((list) => list.getEntries().forEach(each));
  const options = type === 'event' ? { durationThreshold: SHORTEST_EVENT_MS } : {};
  observer.observe({ type, buffered: true, ...options } as PerformanceObserverInit);
  return () => {
    observer.takeRecords().forEach(each);
    observer.disconnect();
  };
}

/** A timing as it is reported: whole milliseconds, {@link MAX_TIMING_MS} at most. */
function reported(ms: number | undefined): number | undefined {
  return ms === undefined ? undefined : Math.min(MAX_TIMING_MS, Math.max(0, Math.round(ms)));
}

/** What {@link reportPageView} needs to know. */
export interface PageView {
  /** The path the page was loaded at, without the app's base path. */
  pathname: string;
  /** The app's page templates. */
  routes: readonly string[];
  /** Where to send the report: a path of the app itself. */
  url: string;
}

/**
 * Measure this page view, and send one report when the page is first hidden or left. Nothing is sent when the
 * path is none of the app's pages, or nothing was measured.
 *
 * The request carries no cookie, and names the app as its referrer but not the page: the report is all it says.
 *
 * @param view - The page, the app's pages and where to send.
 */
export function reportPageView({ pathname, routes, url }: PageView): void {
  const route = routeTemplate(pathname, routes);
  if (!route || typeof PerformanceObserver === 'undefined') return;

  let largestPaint: number | undefined;
  const interactions = new Interactions();
  const stops = [
    wasHidden() ? null : watch('largest-contentful-paint', (entry) => (largestPaint = entry.startTime)),
    watch('first-input', (entry) => interactions.add(entry)),
    watch('event', (entry) => interactions.add(entry)),
  ];

  const leave = () => {
    if (document.visibilityState !== 'hidden') return;
    document.removeEventListener('visibilitychange', leave);
    for (const stop of stops) stop?.();
    const report: BrowserTimings = {
      route,
      page_load_ms: reported(largestPaint === undefined ? undefined : largestPaint - shownAt()),
      click_delay_ms: reported(interactions.delay()),
    };
    if (report.page_load_ms === undefined && report.click_delay_ms === undefined) return;
    fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(report),
      credentials: 'omit',
      referrerPolicy: 'strict-origin',
      keepalive: true, // The page is going away; the request must not.
    }).catch(() => {}); // A timing that is lost is lost.
  };
  document.addEventListener('visibilitychange', leave);
}
