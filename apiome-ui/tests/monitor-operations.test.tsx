/**
 * The Operations page, rendered (OPS-1.8, #8179): `src/app/monitor/operations`.
 *
 * `tests/monitor-operations-model.test.ts` pins the arithmetic. This suite pins what the page does,
 * through the DOM and a stand-in for `GET /api/monitor/batch`:
 *
 *   - the six key figures, the health strip with its events and the Traffic panels, in the
 *     design's order;
 *   - Jobs and Database (OPS-1.9, #8180): their panels in the design's order, limit lines at the value
 *     the answer carries, one cursor across every section, a stopped worker, no failure to count;
 *   - **a copied address opens the same range and zoom**, and the address follows the view;
 *   - **panels out of view are not asked for**;
 *   - **live refresh keeps the previous drawing** until the new one is ready, and **stops while
 *     the tab is hidden**;
 *   - the states: loading, no data yet, a service that is not collected, a metrics database that
 *     is down, a monitor API that does not answer, a session that ended;
 *   - **PostgreSQL unreachable** (OPS-1.23, #8196): the bar, the last hour first, the panels it
 *     feeds stopped at its last reading, and all of it gone when it answers.
 *
 * The page is captured for the docs (`apiome-docs/screens.json`, the `monitor-operations` screens) from the markup the last test here writes. jsdom has no layout, so
 * that test gives each plot the width its slot has in a 1440 px window.
 */
import React from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { jest } from '@jest/globals';

const mockRefresh = jest.fn();
jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: jest.fn(), refresh: mockRefresh, replace: jest.fn(), back: jest.fn(), prefetch: jest.fn() }),
  usePathname: () => '/monitor',
  useSearchParams: () => new URLSearchParams(),
}));

import OperationsDashboard from '../src/app/monitor/operations/OperationsDashboard';
import { RETRY_AFTER_MS } from '../src/app/monitor/operations/useMonitorPanels';
import type { PanelAnswer } from '../src/app/monitor/operations/operationsModel';
import { ANSWERS_END, ANSWER_TIMES, askedPanels, databaseRow, jsonAnswer, monitorAnswers, stopPostgres } from './helpers/monitor-answers';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const HOUR = 3_600_000;
const originalFetch = global.fetch;
let mockFetch: jest.Mock<typeof fetch>;
/** What the stand-in answers each panel with; a test changes it to change the world. */
let world: Record<string, PanelAnswer>;
/** Every request made, as its address. */
let requests: string[];

/** Answer a batch request from `world`. */
function batch(url: string): Response {
  const panels = askedPanels(url).map(
    (name) => world[name] ?? { panel: name, kind: 'unknown', status: 'unavailable', detail: 'There is no panel of this name.' },
  );
  // A copy, as a real answer is: changing `world` later must not change what is on screen.
  return jsonAnswer(200, JSON.parse(JSON.stringify({ panels })));
}

/** Every panel name asked for so far, in order, with repeats. */
const asked = () => requests.flatMap(askedPanels);

/** Render the page at an address and let its first answers arrive. */
async function open(search = ''): Promise<void> {
  window.history.replaceState(null, '', `/monitor${search}`);
  render(<OperationsDashboard />);
  await act(async () => {
    await Promise.resolve();
  });
}

/** Let pending answers arrive. */
const settle = () =>
  act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });

/** Make the tab hidden or visible, and say so. */
function setTab(state: 'hidden' | 'visible'): void {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state });
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
}

beforeAll(() => {
  if (!('PointerEvent' in window)) {
    class PointerEventPolyfill extends MouseEvent {
      pointerType: string;
      pointerId: number;
      constructor(type: string, init: PointerEventInit = {}) {
        super(type, init);
        this.pointerType = init.pointerType ?? 'mouse';
        this.pointerId = init.pointerId ?? 1;
      }
    }
    (window as unknown as { PointerEvent: unknown }).PointerEvent = PointerEventPolyfill;
  }
  Element.prototype.setPointerCapture ??= () => undefined;
  Element.prototype.releasePointerCapture ??= () => undefined;
  Element.prototype.hasPointerCapture ??= () => false;
});

beforeEach(() => {
  jest.useFakeTimers({ now: ANSWERS_END });
  mockRefresh.mockClear();
  world = monitorAnswers();
  requests = [];
  mockFetch = jest.fn<typeof fetch>(async (input) => {
    requests.push(String(input));
    return batch(String(input));
  });
  global.fetch = mockFetch as unknown as typeof fetch;
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' });
});

afterEach(() => {
  jest.useRealTimers();
  global.fetch = originalFetch;
  delete (window as unknown as { IntersectionObserver?: unknown }).IntersectionObserver;
  window.history.replaceState(null, '', '/');
});

describe('the page', () => {
  it('shows six key figures, each with its change against the period before', async () => {
    await open();
    await settle();
    const tiles = within(screen.getByTestId('monitor-key-figures'));
    expect(tiles.getAllByRole('term').map((term) => term.textContent)).toEqual([
      'Availability',
      'Requests per second',
      'Worst p99',
      'Longest wait in the queue',
      'Peak connections',
      'Last backup',
    ]);
    expect(tiles.getByText('99.912%')).toBeInTheDocument();
    expect(tiles.getByText('▲ 6 times the previous')).toBeInTheDocument();
    expect(tiles.getByText('37 of 40')).toBeInTheDocument();
    expect(tiles.getByText('7.2 h ago')).toBeInTheDocument();
    expect(tiles.getByText('1 night missed in 30')).toBeInTheDocument();
  });

  it('draws Traffic in the design’s order: the health strip, the heatmap, then the charts and the routes', async () => {
    await open();
    await settle();
    const traffic = within(screen.getByTestId('monitor-traffic'));
    expect(traffic.getByRole('heading', { level: 2 })).toHaveTextContent('Traffic what users feel');
    expect(traffic.getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent)).toEqual([
      'Service health',
      'Response time distribution, REST',
      'Latency percentiles',
      'Requests per second by result',
      'Error rate (5xx)',
      'Error budget left, 30 days at 99.9%',
      'How fast the budget is burning',
      'Requests in flight by service',
      'SQL statements per request, p95',
      'Open streams',
      'Slowest routes in this range',
    ]);
    // Seven services, and the events of the range listed under the strip.
    const strip = within(screen.getByTestId('monitor-panel-service_health'));
    for (const name of ['UI', 'Browse', 'REST', 'MCP', 'Mock', 'Worker', 'Scheduler']) {
      expect(strip.getByText(name)).toBeInTheDocument();
    }
    expect(strip.getAllByRole('definition').map((item) => item.textContent)).toEqual([
      'Deploy: REST 1.984.1',
      'Alert: p99 over 1 s',
      'Change: Export pool raised from 2 to 4 (by Ada)',
    ]);
    // The heatmap carries the p99 of the percentiles panel.
    expect(within(screen.getByTestId('monitor-panel-response_time_heatmap')).getByText('p99 410 ms')).toBeInTheDocument();
    // A limit line, with its value in words.
    expect(within(screen.getByTestId('monitor-panel-error_budget_burn')).getByText('Page someone at 14.4×')).toBeInTheDocument();
  });

  it('prints the slowest routes as a table, slowest first', async () => {
    await open();
    await settle();
    const table = within(screen.getByTestId('monitor-panel-slowest_routes'));
    expect(table.getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
      'Route',
      'Per second',
      'p50',
      'p99',
      'p99 trend',
      'Against previous',
      '5xx',
      'Statements',
    ]);
    const rows = table.getAllByRole('row').slice(1);
    expect(within(rows[0]).getByRole('rowheader')).toHaveTextContent('/v1/export/{tenant_slug}/{project_slug}/{version}');
    expect(within(rows[0]).getAllByRole('cell').map((cell) => cell.textContent)).toEqual([
      '2.6',
      '410 ms',
      '4.2 s',
      'p99 from 1.6 s to 1.8 s, highest 4.2 s',
      '▲ 156%',
      '1.2%',
      '23.4',
    ]);
    expect(within(rows[1]).getByText('New in this range')).toBeInTheDocument();
  });

  it('changes nothing but the address and the session: its only form control is none', async () => {
    await open();
    await settle();
    const page = screen.getByTestId('monitor-site');
    expect(page.querySelectorAll('form, input, textarea, select')).toHaveLength(0);
    expect(screen.getByRole('button', { name: 'Sign out' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'How to read this page' })).toHaveAttribute(
      'href',
      'https://docs.apiome.dev/admin/operations-dashboard',
    );
    // Every request is a read of the batch route.
    expect(mockFetch.mock.calls.every(([url, init]) => String(url).startsWith('/api/monitor/batch?') && !init?.method)).toBe(true);
  });
});

describe('Jobs and Database', () => {
  const headings = (section: string) =>
    within(screen.getByTestId(section)).getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent);

  it('draws both sections after Traffic, in the design’s order', async () => {
    await open();
    await settle();
    expect(screen.getAllByRole('heading', { level: 2 }).map((heading) => heading.textContent)).toEqual([
      'Traffic what users feel',
      'Jobs worker, scheduler and queue',
      'Database PostgreSQL',
    ]);
    expect(headings('monitor-jobs')).toEqual([
      'Waiting jobs by type',
      'Oldest waiting job by type',
      'Worker slots in use',
      'Run time by type, p95',
      'Finished per minute by outcome',
      'Scheduler lag',
      'Failures by format and stage',
    ]);
    expect(headings('monitor-database')).toEqual([
      'Connections by service',
      'Time spent by statement',
      'Sessions waiting on a lock',
      'Cache hit ratio',
      'Longest open transaction',
      'Write-ahead log',
      'Dead rows by table',
      'Size by table',
    ]);
  });

  it('draws each limit line at the value the answer carries, and none without one', async () => {
    world.jobs_oldest_waiting.limit = { value: 90, label: 'Alert' };
    world.connections_by_service.limit = { value: 110, label: 'max_connections' };
    delete world.scheduler_lag.limit;
    await open();
    await settle();
    const panel = (name: string) => within(screen.getByTestId(`monitor-panel-${name}`));
    expect(panel('jobs_oldest_waiting').getByText('Alert 1.5 min')).toBeInTheDocument();
    expect(panel('connections_by_service').getByText('max_connections 110')).toBeInTheDocument();
    expect(panel('longest_transaction').getByText('Warn 2.5 min')).toBeInTheDocument();
    expect(panel('dead_rows').getByText('Vacuum 25%')).toBeInTheDocument();
    expect(panel('scheduler_lag').queryByText(/^Alert \d/)).not.toBeInTheDocument();
  });

  it('marks the moment pointed at in Traffic on every chart of both sections', async () => {
    await open();
    await settle();
    expect(screen.queryAllByTestId('ops-cursor')).toHaveLength(0);
    const svg = within(screen.getByTestId('monitor-panel-error_rate')).getByRole('img').closest('.ops-plot')!.querySelector('svg')!;
    svg.getBoundingClientRect = () => ({ left: 0, top: 0, right: 640, bottom: 150, width: 640, height: 150, x: 0, y: 0, toJSON: () => ({}) });
    fireEvent.pointerMove(svg, { clientX: 400, clientY: 50, pointerType: 'mouse' });
    const mark = (within(screen.getByTestId('monitor-panel-error_rate')).getByTestId('ops-cursor').getAttribute('d') ?? '').split(' ')[0];
    expect(mark).toMatch(/^M\d/);
    // jsdom gives every plot one width, so the same moment is the same place.
    const marked = (section: string) =>
      within(screen.getByTestId(section))
        .getAllByTestId('ops-cursor')
        .map((line) => (line.getAttribute('d') ?? '').split(' ')[0]);
    // Every chart; the matrix is a table of the whole range and has no time.
    expect(marked('monitor-jobs')).toEqual(Array(6).fill(mark));
    expect(marked('monitor-database')).toEqual(Array(8).fill(mark));
  });

  it('shows a worker that stopped in Waiting, Oldest waiting and Worker slots', async () => {
    await open();
    await settle();
    expect(screen.queryByText(/No worker since/)).not.toBeInTheDocument();
    const drawing = (name: string) => screen.getByTestId(`monitor-panel-${name}`).querySelector('.ops-series')!.innerHTML;
    const before = ['jobs_waiting', 'jobs_oldest_waiting', 'worker_slots_in_use'].map(drawing);

    // The worker stops two minutes before the end: no reading of its slots, and the queue grows.
    const last = ANSWER_TIMES.length - 1;
    world.worker_slots_in_use.series!.forEach((pool) => pool.values.fill(null, last - 1));
    world.jobs_waiting.series![0].values.splice(last - 1, 2, 40, 80);
    world.jobs_oldest_waiting.series![0].values.splice(last - 1, 2, 60, 120);
    await act(async () => {
      jest.advanceTimersByTime(30_000);
    });
    await settle();
    expect(within(screen.getByTestId('monitor-panel-worker_slots_in_use')).getByText(/^No worker since \d/)).toBeInTheDocument();
    ['jobs_waiting', 'jobs_oldest_waiting', 'worker_slots_in_use'].forEach((name, i) => {
      expect(drawing(name)).not.toBe(before[i]);
    });
  });

  it('prints failures by format and stage as a table of counts', async () => {
    await open();
    await settle();
    const table = within(screen.getByTestId('monitor-panel-failures_by_stage'));
    expect(table.getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
      'Format',
      'Fetch',
      'Parse',
      'Convert',
      'Validate',
      'Write',
      'Deliver',
    ]);
    const first = within(table.getAllByRole('row')[1]);
    expect(first.getByRole('rowheader')).toHaveTextContent('OpenAPI / Swagger');
    expect(first.getAllByRole('cell').map((cell) => cell.textContent)).toEqual(['23', '41', '2', '9', '5', '17']);
  });

  it('says so when no import or export failed', async () => {
    world.failures_by_stage.rows = [];
    await open();
    await settle();
    const panel = screen.getByTestId('monitor-panel-failures_by_stage');
    expect(panel).toHaveAttribute('data-state', 'nothing');
    expect(within(panel).getByRole('status')).toHaveTextContent('No import or export failed in this range.');
  });

  it('links no job type: the Jobs pages are not there yet', async () => {
    await open();
    await settle();
    expect(within(screen.getByTestId('monitor-jobs')).queryAllByRole('link')).toHaveLength(0);
  });
});

describe('what is asked for', () => {
  it('asks for the panels in view in one request, and for those that always compare in another', async () => {
    await open();
    await settle();
    // The page-wide three go first, before anything is known to be in view.
    expect(requests).toHaveLength(3);
    expect(askedPanels(requests[0])).toEqual(['timeline', 'collectors', 'database']);
    const [always, charts] = requests.slice(1).map((url) => new URL(url, 'http://localhost').searchParams);
    expect(always.getAll('panel')).toEqual(['key_figures', 'slowest_routes']);
    expect(always.get('compare')).toBe('true');
    expect(always.get('range')).toBe('6h');
    expect(charts.get('compare')).toBeNull();
    expect(charts.getAll('panel')).toEqual([
      'service_health',
      'error_rate',
      'latency_percentiles',
      'response_time_heatmap',
      'requests_by_result',
      'error_budget',
      'error_budget_burn',
      'requests_in_flight',
      'sql_statements_per_request',
      'open_streams',
      'jobs_waiting',
      'jobs_oldest_waiting',
      'worker_slots_in_use',
      'job_run_time',
      'jobs_finished',
      'scheduler_lag',
      'failures_by_stage',
      'connections_by_service',
      'statement_time',
      'lock_waits',
      'cache_hit_ratio',
      'longest_transaction',
      'write_ahead_log',
      'dead_rows',
      'table_sizes',
    ]);
  });

  it('does not ask for a panel that is out of view, and asks once it scrolls in', async () => {
    let report: (entries: { target: Element; isIntersecting: boolean }[]) => void = () => undefined;
    const watched: Element[] = [];
    let margin = '';
    (window as unknown as { IntersectionObserver: unknown }).IntersectionObserver = class {
      constructor(callback: typeof report, options: { rootMargin: string }) {
        report = callback;
        margin = options.rootMargin;
      }
      observe(node: Element) {
        watched.push(node);
      }
      unobserve() {}
      disconnect() {}
    };
    await open();
    await settle();
    // Nothing is in view yet: only the page-wide three are asked for.
    expect(asked()).toEqual(['timeline', 'collectors', 'database']);
    expect(watched.map((node) => node.getAttribute('data-panel'))).toContain('slowest_routes');
    expect(margin).toBe('300px 0px');
    expect(screen.getByTestId('monitor-panel-error_rate')).toHaveAttribute('data-state', 'loading');

    const slot = (name: string) => watched.find((node) => node.getAttribute('data-panel') === name)!;
    act(() => report([{ target: slot('key_figures'), isIntersecting: true }, { target: slot('error_rate'), isIntersecting: true }]));
    await settle();
    expect(asked().slice(3)).toEqual(['key_figures', 'error_rate']);
    expect(screen.getByTestId('monitor-panel-open_streams')).toHaveAttribute('data-state', 'loading');
    expect(asked()).not.toContain('slowest_routes');

    // Scrolled down: the routes come into view, and what left it is not asked for again.
    act(() => report([{ target: slot('error_rate'), isIntersecting: false }, { target: slot('slowest_routes'), isIntersecting: true }]));
    await settle();
    expect(asked().slice(5)).toEqual(['slowest_routes']);
    // Whether PostgreSQL answers is asked every 15 seconds; the rest of a six-hour view every 30.
    await act(async () => {
      jest.advanceTimersByTime(15_000);
    });
    await settle();
    expect(asked().slice(6)).toEqual(['database']);
    await act(async () => {
      jest.advanceTimersByTime(15_000);
    });
    await settle();
    expect(asked().slice(7).sort()).toEqual(['collectors', 'database', 'key_figures', 'slowest_routes', 'timeline']);
  });
});

describe('the address', () => {
  it('opens the range, zoom and comparison a copied address holds', async () => {
    const from = ANSWERS_END - 40 * 60_000;
    const to = ANSWERS_END - 10 * 60_000;
    await open(`?range=24h&from=${from}&to=${to}&compare=1`);
    await settle();
    expect(screen.getByRole('button', { name: 'Reset zoom' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Compare with previous period' })).toHaveAttribute('aria-pressed', 'true');
    const query = new URL(requests[2], 'http://localhost').searchParams;
    expect(query.get('start')).toBe(new Date(from).toISOString());
    expect(query.get('end')).toBe(new Date(to).toISOString());
    expect(query.get('range')).toBeNull();
    expect(query.get('compare')).toBe('true');
    expect(screen.getByTestId('monitor-live')).toHaveTextContent('Zoomed: not refreshing');
    expect(window.location.search).toBe(`?range=24h&from=${from}&to=${to}&compare=1`);

    // Reset: the 24 hours it was zoomed inside.
    fireEvent.click(screen.getByRole('button', { name: 'Reset zoom' }));
    await settle();
    expect(window.location.search).toBe('?range=24h&compare=1');
    expect(screen.getByRole('button', { name: '24h' })).toHaveAttribute('aria-pressed', 'true');
    expect(new URL(requests[requests.length - 1], 'http://localhost').searchParams.get('range')).toBe('24h');
  });

  it('follows the range, the comparison and a drag across a chart', async () => {
    await open();
    await settle();
    expect(window.location.search).toBe('');
    fireEvent.click(screen.getByRole('button', { name: '1h' }));
    await settle();
    expect(window.location.search).toBe('?range=1h');
    fireEvent.click(screen.getByRole('button', { name: 'Compare with previous period' }));
    await settle();
    expect(window.location.search).toBe('?range=1h&compare=1');
    // Comparing asks again for the charts, not for the panels that always compare.
    expect(askedPanels(requests[requests.length - 1])).not.toContain('key_figures');

    // Drag across the error rate from a quarter to three quarters of the hour.
    const plot = within(screen.getByTestId('monitor-panel-error_rate')).getByRole('img').closest('.ops-plot') as HTMLElement;
    const svg = plot.querySelector('svg') as SVGSVGElement;
    svg.getBoundingClientRect = () => ({ left: 0, top: 0, right: 640, bottom: 150, width: 640, height: 150, x: 0, y: 0, toJSON: () => ({}) });
    const x = (f: number) => 62 + 570 * f;
    fireEvent.pointerDown(svg, { clientX: x(0.25), clientY: 50, pointerType: 'mouse', button: 0 });
    fireEvent.pointerMove(svg, { clientX: x(0.75), clientY: 50, pointerType: 'mouse' });
    fireEvent.pointerUp(svg, { clientX: x(0.75), clientY: 50, pointerType: 'mouse' });
    await settle();
    const zoomed = new URLSearchParams(window.location.search);
    expect(Number(zoomed.get('from'))).toBeCloseTo(ANSWERS_END - 0.75 * HOUR, -4);
    expect(Number(zoomed.get('to'))).toBeCloseTo(ANSWERS_END - 0.25 * HOUR, -4);
    expect(zoomed.get('range')).toBe('1h');
    expect(new URL(requests[requests.length - 1], 'http://localhost').searchParams.get('start')).toBe(
      new Date(Number(zoomed.get('from'))).toISOString(),
    );
  });

  it('opens the view of the address the reader went back to', async () => {
    await open('?range=7d');
    await settle();
    expect(screen.getByRole('button', { name: '7d' })).toHaveAttribute('aria-pressed', 'true');
    window.history.replaceState(null, '', '/monitor?range=30d');
    act(() => {
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    await settle();
    expect(screen.getByRole('button', { name: '30d' })).toHaveAttribute('aria-pressed', 'true');
    expect(new URL(requests[requests.length - 1], 'http://localhost').searchParams.get('range')).toBe('30d');
  });
});

describe('live refresh', () => {
  it('asks again twice a minute and keeps the previous drawing until the new one is ready', async () => {
    await open();
    await settle();
    const before = requests.length;
    expect(screen.getByTestId('monitor-live')).toHaveTextContent('Live, updated');

    // The next answer is held back: the drawing on screen stays, and its slot says it is busy.
    const held: (() => void)[] = [];
    mockFetch.mockImplementation(async (input) => {
      requests.push(String(input));
      await new Promise<void>((resolve) => held.push(resolve));
      return batch(String(input));
    });
    world.key_figures.rows![0].cells.value = 97.5;
    await act(async () => {
      jest.advanceTimersByTime(30_000);
    });
    expect(requests.length).toBe(before + 2);
    expect(screen.getByText('99.912%')).toBeInTheDocument();
    expect(within(screen.getByTestId('monitor-panel-error_rate')).getByRole('img')).toBeInTheDocument();
    expect(screen.getByTestId('monitor-panel-error_rate')).not.toHaveAttribute('data-state');

    await act(async () => {
      held.forEach((release) => release());
      await Promise.resolve();
    });
    await settle();
    expect(screen.getByText('97.500%')).toBeInTheDocument();
    expect(screen.queryByText('99.912%')).not.toBeInTheDocument();
  });

  it('stops while the tab is hidden, and asks at once when it is shown again', async () => {
    await open();
    await settle();
    const before = requests.length;
    setTab('hidden');
    await act(async () => {
      jest.advanceTimersByTime(10 * 60_000);
    });
    expect(requests.length).toBe(before);
    setTab('visible');
    await settle();
    expect(requests.length).toBe(before + 2);
    await act(async () => {
      jest.advanceTimersByTime(30_000);
    });
    expect(requests.length).toBe(before + 4);
  });

  it('does not refresh a zoom: it is a fixed span', async () => {
    await open(`?from=${ANSWERS_END - 2 * HOUR}&to=${ANSWERS_END - HOUR}`);
    await settle();
    const before = requests.length;
    await act(async () => {
      jest.advanceTimersByTime(10 * 60_000);
    });
    // Only whether PostgreSQL answers is still asked.
    expect(new Set(requests.slice(before).flatMap(askedPanels))).toEqual(new Set(['database']));
    expect(screen.getByTestId('monitor-live')).toHaveTextContent('Zoomed: not refreshing');
  });

  it('drops an answer for a view the reader has already left', async () => {
    const held: (() => void)[] = [];
    mockFetch.mockImplementation(async (input) => {
      const url = String(input);
      requests.push(url);
      if (new URL(url, 'http://localhost').searchParams.get('range') === '6h') {
        await new Promise<void>((resolve) => held.push(resolve));
        // The six-hour answer says 11%: it must never be shown under the one-hour button.
        const late = monitorAnswers();
        late.key_figures.rows![0].cells.value = 11;
        return jsonAnswer(200, { panels: askedPanels(url).map((name) => late[name]) });
      }
      return batch(url);
    });
    await open();
    fireEvent.click(screen.getByRole('button', { name: '1h' }));
    await settle();
    expect(screen.getByText('99.912%')).toBeInTheDocument();
    await act(async () => {
      held.forEach((resolve) => resolve());
      await Promise.resolve();
    });
    await settle();
    expect(screen.queryByText('11.000%')).not.toBeInTheDocument();
    expect(screen.getByText('99.912%')).toBeInTheDocument();
  });
});

describe('states', () => {
  it('says each panel is loading before its answer arrives, at the height its chart will have', async () => {
    mockFetch.mockImplementation(async (input) => {
      requests.push(String(input));
      return new Promise<Response>(() => undefined);
    });
    await open();
    const panel = screen.getByTestId('monitor-panel-latency_percentiles');
    expect(panel).toHaveAttribute('data-state', 'loading');
    expect(within(panel).getByText('Loading…')).toHaveStyle({ minHeight: '270px' });
    expect(within(screen.getByTestId('monitor-key-figures')).getAllByText('Loading…')).toHaveLength(6);
    expect(panel.closest('[data-panel]')).toHaveAttribute('aria-busy', 'true');
    expect(screen.getByTestId('monitor-live')).toHaveTextContent('Live');
  });

  it('says a panel has no readings yet, and leaves the others drawn', async () => {
    world.open_streams = { panel: 'open_streams', kind: 'series', status: 'no_data', times: ANSWER_TIMES, series: [] };
    world.key_figures = { panel: 'key_figures', kind: 'table', status: 'no_data', rows: [] };
    await open();
    await settle();
    const panel = screen.getByTestId('monitor-panel-open_streams');
    expect(panel).toHaveAttribute('data-state', 'no-data');
    expect(within(panel).getByRole('status')).toHaveTextContent('No readings in this range yet.');
    expect(within(screen.getByTestId('monitor-key-figures')).getAllByText('No reading')).toHaveLength(6);
    expect(within(screen.getByTestId('monitor-panel-error_rate')).getByRole('img')).toBeInTheDocument();
    expect(screen.queryByTestId('monitor-database-down')).not.toBeInTheDocument();
  });

  it('names the services that are not being collected', async () => {
    const last = ANSWER_TIMES.length - 1;
    world.collectors.series![4].values.fill(0, last - 5);
    world.collectors.series![5].values.fill(null);
    await open();
    await settle();
    expect(screen.getByTestId('monitor-not-collected')).toHaveTextContent(
      'Mock and Worker are not being collected: the metrics database gets no answer from them.',
    );
    world.collectors.series![5].values.fill(100);
    await act(async () => {
      jest.advanceTimersByTime(30_000);
    });
    await settle();
    expect(screen.getByTestId('monitor-not-collected')).toHaveTextContent('Mock is not being collected');
  });

  it('says the metrics database is down, in every panel and once for the page', async () => {
    for (const name of Object.keys(world)) {
      if (name === 'timeline') continue;
      world[name] = { panel: name, kind: world[name].kind, status: 'unavailable', detail: 'The metrics database did not answer.' };
    }
    await open();
    await settle();
    expect(screen.getByTestId('monitor-database-down')).toHaveTextContent(
      'The metrics database did not answer. Nothing can be drawn until it does. The page keeps trying.',
    );
    const panel = screen.getByTestId('monitor-panel-latency_percentiles');
    expect(panel).toHaveAttribute('data-state', 'unavailable');
    expect(within(panel).getByRole('status')).toHaveTextContent('Unavailable. The metrics database did not answer.');
    expect(within(screen.getByTestId('monitor-key-figures')).getAllByText('Unavailable')).toHaveLength(6);
    // The services are not blamed for what the database cannot say.
    expect(screen.queryByTestId('monitor-not-collected')).not.toBeInTheDocument();

    // It answers again: the page draws at the next beat, without a reload.
    world = monitorAnswers();
    await act(async () => {
      jest.advanceTimersByTime(30_000);
    });
    await settle();
    expect(screen.queryByTestId('monitor-database-down')).not.toBeInTheDocument();
    expect(within(screen.getByTestId('monitor-panel-latency_percentiles')).getByRole('img')).toBeInTheDocument();
  });

  it('says when PostgreSQL cannot give the deploys and changes, and still draws the charts', async () => {
    world.timeline = { panel: 'timeline', kind: 'events', status: 'unavailable', detail: 'PostgreSQL did not answer.' };
    await open();
    await settle();
    expect(screen.getByTestId('monitor-timeline-unavailable')).toHaveTextContent(
      'Deploys and changes are not marked on the charts. PostgreSQL did not answer.',
    );
    expect(within(screen.getByTestId('monitor-panel-error_rate')).getByRole('img')).toBeInTheDocument();
  });

  it('keeps what is drawn when the monitor API does not answer, and tries again', async () => {
    await open();
    await settle();
    mockFetch.mockImplementation(async (input) => {
      requests.push(String(input));
      return jsonAnswer(502, { error: 'rest_unreachable' });
    });
    await act(async () => {
      jest.advanceTimersByTime(30_000);
    });
    await settle();
    expect(screen.getByTestId('monitor-unreachable')).toHaveTextContent(
      'The monitor API did not answer. What is drawn was read at',
    );
    expect(screen.getByText('99.912%')).toBeInTheDocument();
    expect(within(screen.getByTestId('monitor-panel-error_rate')).getByRole('img')).toBeInTheDocument();

    mockFetch.mockImplementation(async (input) => {
      requests.push(String(input));
      return batch(String(input));
    });
    const before = requests.length;
    await act(async () => {
      jest.advanceTimersByTime(RETRY_AFTER_MS);
    });
    await settle();
    expect(requests.length).toBeGreaterThan(before);
    expect(screen.queryByTestId('monitor-unreachable')).not.toBeInTheDocument();
  });

  it('tries again for a zoom too, which has no beat of its own', async () => {
    mockFetch.mockImplementation(async (input) => {
      requests.push(String(input));
      throw new TypeError('Failed to fetch');
    });
    await open(`?from=${ANSWERS_END - 2 * HOUR}&to=${ANSWERS_END - HOUR}`);
    await settle();
    expect(screen.getByTestId('monitor-unreachable')).toHaveTextContent('The monitor API did not answer. The page keeps trying.');
    const before = requests.length;
    await act(async () => {
      jest.advanceTimersByTime(RETRY_AFTER_MS);
    });
    await settle();
    expect(requests.length).toBeGreaterThan(before);
  });

  it('keeps one retry waiting, however many requests fail', async () => {
    const start = Date.now();
    const askedAt = new Set<number>();
    mockFetch.mockImplementation(async () => {
      askedAt.add((Date.now() - start) / 1000);
      throw new TypeError('Failed to fetch');
    });
    await open(`?from=${ANSWERS_END - 2 * HOUR}&to=${ANSWERS_END - HOUR}`);
    await settle();
    for (let second = 0; second < 60; second += 1) {
      await act(async () => {
        jest.advanceTimersByTime(1_000);
      });
      await settle();
    }
    // Every 10 seconds, and when `database` is due at 15 and 45: that failure starts no loop of its own.
    expect([...askedAt]).toEqual([0, 10, 15, 20, 30, 40, 45, 50, 60]);
  });

  it('goes back to the password when the session has ended', async () => {
    mockFetch.mockImplementation(async (input) => {
      requests.push(String(input));
      return jsonAnswer(401, { error: 'Monitor site sign-in required.' });
    });
    await open();
    await settle();
    expect(mockRefresh).toHaveBeenCalled();
    expect(screen.queryByTestId('monitor-unreachable')).not.toBeInTheDocument();
  });

  it('ignores an answer that is not one', async () => {
    mockFetch.mockImplementation(async (input) => {
      requests.push(String(input));
      return jsonAnswer(200, { panels: [null, { panel: 'error_rate', status: 'fine' }, 'x'] });
    });
    await open();
    await settle();
    expect(screen.getByTestId('monitor-panel-error_rate')).toHaveAttribute('data-state', 'loading');
  });
});

describe('PostgreSQL unreachable', () => {
  /** PostgreSQL's last reading: 11:48, twelve minutes before the page's clock. */
  const LAST = ANSWERS_END - 12 * 60_000;

  /** Stop PostgreSQL, which the timeline is read from too. */
  function stop(): void {
    stopPostgres(world, LAST);
    world.timeline = { panel: 'timeline', kind: 'events', status: 'unavailable', detail: 'PostgreSQL is unreachable.' };
  }
  const pass = async (ms: number) => {
    await act(async () => {
      jest.advanceTimersByTime(ms);
    });
    await settle();
  };
  const banner = () => screen.queryByTestId('monitor-postgres-down');
  const pressed = (name: string) => screen.getByRole('button', { name }).getAttribute('aria-pressed') === 'true';

  it.each([
    ['30 days', '?range=30d'],
    ['a zoom', `?from=${ANSWERS_END - 2 * HOUR}&to=${ANSWERS_END - HOUR}`],
  ])('says so within 15 seconds on %s, and moves to the last hour', async (_, search) => {
    await open(search);
    await settle();
    expect(banner()).not.toBeInTheDocument();
    stop();
    await pass(15_000);
    expect(banner()).toHaveTextContent(
      /^Database unreachable since \d\d:\d\d\. These graphs come from the separate metrics database, so they keep working/,
    );
    expect(pressed('1h')).toBe(true);
    expect(window.location.search).toBe('?range=1h');
  });

  it('leaves the longer ranges open: a range chosen during the outage stays', async () => {
    await open();
    await settle();
    stop();
    await pass(15_000);
    fireEvent.click(screen.getByRole('button', { name: '7d' }));
    await pass(60_000);
    expect(banner()).toBeInTheDocument();
    expect(pressed('7d')).toBe(true);
  });

  it('opens on the last hour, unless the address names a time', async () => {
    stop();
    await open();
    await settle();
    expect(banner()).toBeInTheDocument();
    expect(pressed('1h')).toBe(true);
  });

  it('keeps the time a copied address names', async () => {
    stop();
    await open('?range=24h');
    await settle();
    expect(banner()).toBeInTheDocument();
    expect(pressed('24h')).toBe(true);
  });

  it('stops the panels PostgreSQL feeds at its last reading, and carries on with the others', async () => {
    await open('?range=1h');
    await settle();
    stop();
    await pass(15_000);
    const fed = within(screen.getByTestId('monitor-panel-connections_by_service'));
    expect(fed.getByText('No readings')).toBeInTheDocument();
    expect(fed.getByRole('img').getAttribute('aria-label')).toMatch(/no readings since \d\d:\d\d: PostgreSQL did not answer/);
    expect(within(screen.getByTestId('monitor-panel-error_rate')).queryByText('No readings')).not.toBeInTheDocument();
    expect(screen.getAllByText('No readings')).toHaveLength(12);
    expect(document.querySelectorAll('[data-state="unavailable"], [data-state="no-data"]')).toHaveLength(0);
  });

  it('keeps the deploys and changes known before, and says they are missing when none are', async () => {
    await open('?range=1h');
    await settle();
    stop();
    await pass(15_000);
    expect(within(screen.getByTestId('monitor-panel-service_health')).getAllByRole('definition')).toHaveLength(3);
    expect(screen.queryByTestId('monitor-timeline-unavailable')).not.toBeInTheDocument();
  });

  it('says the deploys and changes are missing when the page opened during the outage', async () => {
    stop();
    await open();
    await settle();
    expect(screen.getByTestId('monitor-timeline-unavailable')).toHaveTextContent('PostgreSQL is unreachable.');
  });

  it('shades a chart with nothing read in the range, and says since when in a panel that is not a chart', async () => {
    stop();
    world.lock_waits = { panel: 'lock_waits', kind: 'series', status: 'no_data', times: ANSWER_TIMES, series: [], stopped_at: LAST - HOUR * 3 };
    world.slowest_routes = { panel: 'slowest_routes', kind: 'table', status: 'no_data', rows: [], stopped_at: LAST };
    await open();
    await settle();
    const chart = within(screen.getByTestId('monitor-panel-lock_waits'));
    expect(chart.getByRole('img')).toBeInTheDocument();
    expect(chart.getByText('No readings')).toBeInTheDocument();
    expect(screen.getByTestId('monitor-panel-slowest_routes')).toHaveTextContent(
      /No readings: PostgreSQL has not answered since \d\d:\d\d\./,
    );
  });

  it('clears without a reload when PostgreSQL answers again, and asks for everything anew', async () => {
    stop();
    await open('?range=30d');
    await settle();
    expect(banner()).toBeInTheDocument();
    world = monitorAnswers();
    const before = requests.length;
    await pass(15_000);
    expect(banner()).not.toBeInTheDocument();
    expect(requests.slice(before).flatMap(askedPanels)).toContain('connections_by_service');
    expect(screen.queryByText('No readings')).not.toBeInTheDocument();
    expect(pressed('30d')).toBe(true);
  });

  it('keeps saying so while nobody can tell, and gives no time when none is known', async () => {
    stop();
    Object.assign(world.database, databaseRow('unreachable', null));
    await open();
    await settle();
    expect(banner()).toHaveTextContent(/^Database unreachable\. These graphs/);
    world.database = { panel: 'database', kind: 'table', status: 'no_data', rows: [] };
    await pass(15_000);
    expect(banner()).toBeInTheDocument();
  });
});

describe('mounted twice, as React does in development', () => {
  it('asks again for what its first, cancelled mount asked for', async () => {
    // A request that was cancelled fails, as a real one does.
    mockFetch.mockImplementation(async (input, init) => {
      requests.push(String(input));
      await Promise.resolve();
      if (init?.signal?.aborted) throw new DOMException('The operation was aborted.', 'AbortError');
      return batch(String(input));
    });
    window.history.replaceState(null, '', '/monitor');
    render(
      <React.StrictMode>
        <OperationsDashboard />
      </React.StrictMode>,
    );
    await settle();
    await settle();
    expect(screen.getByText('99.912%')).toBeInTheDocument();
    expect(within(screen.getByTestId('monitor-panel-service_health')).getAllByRole('definition')).toHaveLength(3);
  });
});

describe('for the docs', () => {
  /** A plot's width in each slot of the grid, measured in a 1440 px window. */
  const PLOT_WIDTHS: Record<string, number> = { 'ops-slot--w12': 1374, 'ops-slot--w8': 906, 'ops-slot--w6': 673 };
  const NARROWEST = 439;
  const measured = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientWidth');

  beforeEach(() => {
    Object.defineProperty(HTMLElement.prototype, 'clientWidth', {
      configurable: true,
      get(this: HTMLElement) {
        const slot = this.closest('[data-panel]');
        if (!slot) return 0;
        const wide = Object.keys(PLOT_WIDTHS).find((name) => slot.classList.contains(name));
        return wide ? PLOT_WIDTHS[wide] : NARROWEST;
      },
    });
  });

  afterEach(() => {
    if (measured) Object.defineProperty(HTMLElement.prototype, 'clientWidth', measured);
    else delete (HTMLElement.prototype as { clientWidth?: number }).clientWidth;
  });

  it('fixture: the page over one hour with a slow stretch', async () => {
    world = monitorAnswers('smooth');
    window.history.replaceState(null, '', '/monitor?range=1h');
    render(<OperationsDashboard timeZone="UTC" />);
    await settle();
    expect(screen.getByTestId('monitor-panel-slowest_routes').querySelectorAll('tbody tr')).toHaveLength(6);
    expect(screen.getByTestId('monitor-panel-service_health').querySelector('svg')).toHaveAttribute('width', '1374');
    writeA11yFixture('monitor-operations', liveMarkup(document.body.firstElementChild as Element));
  });

  it('fixture: the same hour with PostgreSQL stopped twelve minutes ago', async () => {
    world = monitorAnswers('smooth');
    stopPostgres(world, ANSWERS_END - 12 * 60_000);
    window.history.replaceState(null, '', '/monitor?range=1h');
    render(<OperationsDashboard timeZone="UTC" />);
    await settle();
    expect(screen.getByTestId('monitor-postgres-down')).toHaveTextContent('Database unreachable since 11:48.');
    writeA11yFixture('monitor-operations-database-unreachable', liveMarkup(document.body.firstElementChild as Element));
  });
});
