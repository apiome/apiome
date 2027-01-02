'use client';

/**
 * What the Operations page holds of the monitor API, and when it asks again (OPS-1.8, #8179).
 *
 * Two hooks:
 *
 * - {@link useInView}: which panel slots are on screen, or within 300 px of it. **A panel out of
 *   view is not asked for**: opening the page costs the panels on the first screen, not all of
 *   them.
 * - {@link useMonitorPanels}: the answers. It asks `GET /api/monitor/batch` for the panels in view
 *   that it has no answer for at this view and this beat, in one request (one more when some panels
 *   always carry the period before, and one more for those with a range of their own: the disk
 *   forecast, the backups and the track record are the same in every view). More panels than the monitor API answers
 *   at once go in several. An answer is **kept until the next one arrives**: a refresh
 *   never blanks a chart, and neither does a change of range. An answer that arrives for a view
 *   the reader has already left is dropped. Whether PostgreSQL answers (`database`) is asked at a
 *   beat of its own, for it is the same question in every view.
 */

import * as React from 'react';
import {
  DATABASE_PANEL,
  OPERATIONS,
  inRequests,
  isPanelAnswer,
  panelQuery,
  type Dashboard,
  type OperationsView,
  type PanelAnswer,
} from './operationsModel';

/** How far outside the screen a slot already counts as in view, as in the design. */
const VIEW_MARGIN = '300px 0px';

/** How long after a request failed the page asks again. */
export const RETRY_AFTER_MS = 10_000;

/** Starts watching a slot; returns the function that stops. */
export type WatchSlot = (id: string, node: Element) => () => void;

/**
 * Which slots are in view.
 *
 * Without `IntersectionObserver` (an old browser, a test) every slot counts as in view: the page
 * then asks for everything rather than for nothing.
 *
 * @returns The ids in view, and the function a slot calls to be watched.
 */
export function useInView(): [ReadonlySet<string>, WatchSlot] {
  const [inView, setInView] = React.useState<ReadonlySet<string>>(() => new Set());
  const observer = React.useRef<IntersectionObserver | null>(null);
  const ids = React.useRef(new WeakMap<Element, string>());

  const mark = React.useCallback((changes: readonly (readonly [string, boolean])[]) => {
    setInView((current) => {
      const next = new Set(current);
      let changed = false;
      for (const [id, seen] of changes) {
        if (seen === next.has(id)) continue;
        changed = true;
        if (seen) next.add(id);
        else next.delete(id);
      }
      return changed ? next : current;
    });
  }, []);

  const watch = React.useCallback<WatchSlot>(
    (id, node) => {
      if (typeof IntersectionObserver === 'undefined') {
        mark([[id, true]]);
        return () => mark([[id, false]]);
      }
      observer.current ??= new IntersectionObserver(
        (entries) => {
          const changes: [string, boolean][] = [];
          for (const entry of entries) {
            const slot = ids.current.get(entry.target);
            if (slot) changes.push([slot, entry.isIntersecting]);
          }
          mark(changes);
        },
        { rootMargin: VIEW_MARGIN },
      );
      ids.current.set(node, id);
      observer.current.observe(node);
      return () => {
        observer.current?.unobserve(node);
        mark([[id, false]]);
      };
    },
    [mark],
  );

  React.useEffect(
    () => () => {
      observer.current?.disconnect();
      observer.current = null;
    },
    [],
  );
  return [inView, watch];
}

/** Why the page could not ask: the session ended, or the monitor API did not answer. */
export type MonitorProblem = 'signed_out' | 'unreachable' | null;

/** What {@link useMonitorPanels} returns. */
export interface MonitorPanels {
  /** The last answer of each panel, by name. Kept until the next one arrives. */
  answers: Readonly<Record<string, PanelAnswer>>;
  /** Panels whose answer on screen is not for this view yet (or that have none). */
  stale: ReadonlySet<string>;
  /** Why the last request failed, or `null`. */
  problem: MonitorProblem;
  /** When the last answer that is drawn arrived, in epoch milliseconds. */
  answeredAt: number | null;
}

/** The request a panel goes in: one for each time range and comparison. */
function requestKey(view: OperationsView, name: string, of: Dashboard): string {
  const { time, compare } = panelQuery(view, name, of);
  return `${JSON.stringify(time)}|${compare ? 1 : 0}`;
}

/** What identifies the view a panel was asked for: its time range, and whether it compares. */
function viewKey(view: OperationsView, name: string, of: Dashboard): string {
  // Whether PostgreSQL answers is about now: no view changes it.
  return name === DATABASE_PANEL ? 'now' : requestKey(view, name, of);
}

/**
 * The answers of the panels in view, asked for again at every beat.
 *
 * @param view The range, zoom and comparison on screen.
 * @param names The panels to hold: those in view and what they draw from.
 * @param beat A number that changes when the view is to be asked for again.
 * @param databaseBeat A number that changes when `database` is to be asked for again.
 * @param of The dashboard on screen: it says which panels have a range of their own.
 * @returns The answers, which of them are behind the view, and what went wrong.
 */
export function useMonitorPanels(
  view: OperationsView,
  names: readonly string[],
  beat: number,
  databaseBeat: number,
  of: Dashboard = OPERATIONS,
): MonitorPanels {
  const [answers, setAnswers] = React.useState<Readonly<Record<string, PanelAnswer>>>({});
  const [answeredFor, setAnsweredFor] = React.useState<Readonly<Record<string, string>>>({});
  const [problem, setProblem] = React.useState<MonitorProblem>(null);
  const [answeredAt, setAnsweredAt] = React.useState<number | null>(null);
  const [retry, setRetry] = React.useState(0);
  /** The view and beat each panel was last asked for with. */
  const asked = React.useRef(new Map<string, string>());
  const alive = React.useRef(true);
  const requests = React.useRef(new Set<AbortController>());
  const timers = React.useRef(new Set<ReturnType<typeof setTimeout>>());

  React.useEffect(() => {
    alive.current = true;
    const open = requests.current;
    const waiting = timers.current;
    const sent = asked.current;
    return () => {
      alive.current = false;
      // What was asked is dropped with its requests: mounted again (as React does in
      // development), the page asks again rather than wait for answers that were cancelled.
      sent.clear();
      open.forEach((request) => request.abort());
      waiting.forEach((timer) => clearTimeout(timer));
      open.clear();
      waiting.clear();
    };
  }, []);

  const namesKey = names.join(',');
  React.useEffect(() => {
    const stampOf = (name: string) => `${viewKey(view, name, of)}|${name === DATABASE_PANEL ? databaseBeat : beat}`;
    const need = namesKey.split(',').filter((name) => name && asked.current.get(name) !== stampOf(name));
    if (need.length === 0) return;
    need.forEach((name) => asked.current.set(name, stampOf(name)));

    const ask = async (group: string[]) => {
      const { time, compare } = panelQuery(view, group[0], of);
      const query = new URLSearchParams(time);
      group.forEach((name) => query.append('panel', name));
      if (compare) query.set('compare', 'true');
      const stamps = new Map(group.map((name) => [name, stampOf(name)]));
      const request = new AbortController();
      requests.current.add(request);
      try {
        const response = await fetch(`/api/monitor/batch?${query.toString()}`, {
          cache: 'no-store',
          signal: request.signal,
        });
        if (!alive.current) return;
        if (response.status === 401 || response.status === 403 || response.status === 404) {
          setProblem('signed_out');
          return;
        }
        if (!response.ok) throw new Error(`monitor batch answered ${response.status}`);
        const body = (await response.json()) as { panels?: unknown[] };
        if (!alive.current) return;
        const fresh: Record<string, PanelAnswer> = {};
        const freshFor: Record<string, string> = {};
        for (const answer of body.panels ?? []) {
          // An answer for a view the reader has left since is dropped: the newer request has it.
          if (!isPanelAnswer(answer) || asked.current.get(answer.panel) !== stamps.get(answer.panel)) continue;
          fresh[answer.panel] = answer;
          freshFor[answer.panel] = viewKey(view, answer.panel, of);
        }
        setAnswers((current) => ({ ...current, ...fresh }));
        setAnsweredFor((current) => ({ ...current, ...freshFor }));
        if (group.some((name) => name !== DATABASE_PANEL)) setAnsweredAt(Date.now());
        setProblem(null);
      } catch {
        if (!alive.current || request.signal.aborted) return;
        // Ask again: at the next beat, or in a moment for a view that has no beat (a zoom).
        group.forEach((name) => {
          if (asked.current.get(name) === stamps.get(name)) asked.current.delete(name);
        });
        setProblem('unreachable');
        // One retry at a time: it asks again for everything that failed.
        if (timers.current.size === 0) {
          const timer = setTimeout(() => {
            timers.current.delete(timer);
            setRetry((count) => count + 1);
          }, RETRY_AFTER_MS);
          timers.current.add(timer);
        }
      } finally {
        requests.current.delete(request);
      }
    };

    // One request for each time range and comparison: the view's, the view's with the period
    // before (for the panels that always carry it), and a range of a panel's own.
    const groups = new Map<string, string[]>();
    for (const name of need) {
      const key = requestKey(view, name, of);
      groups.set(key, [...(groups.get(key) ?? []), name]);
    }
    groups.forEach((group) => inRequests(group).forEach((part) => void ask(part)));
    // `view` is covered by the stamps: the effect runs again whenever one of them changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [namesKey, beat, databaseBeat, retry, view.range, view.zoom?.[0], view.zoom?.[1], view.compare, of]);

  const stale = React.useMemo(() => {
    const behind = new Set<string>();
    for (const name of namesKey.split(',')) {
      if (name && answeredFor[name] !== viewKey(view, name, of)) behind.add(name);
    }
    return behind;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [namesKey, answeredFor, view.range, view.zoom?.[0], view.zoom?.[1], view.compare, of]);

  return { answers, stale, problem, answeredAt };
}
