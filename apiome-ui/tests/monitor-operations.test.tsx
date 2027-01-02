/**
 * The Operations page, rendered (OPS-1.8, #8179): `src/app/monitor/operations`.
 *
 * `tests/monitor-operations-model.test.ts` pins the arithmetic. This suite pins what the page does,
 * through the DOM and a stand-in for `GET /api/monitor/batch`:
 *
 *   - the seven key figures, the health strip with its events and the Traffic panels, in the
 *     design's order;
 *   - Jobs and Database (OPS-1.9, #8180): their panels in the design's order, limit lines at the value
 *     the answer carries, one cursor across every section, a stopped worker, no failure to count;
 *   - Machines and storage, and Safety net (OPS-1.10, #8181): their panels in the design's order, the disk
 *     forecast with its range and the 30 days it is asked for in every view, a missed night, the last
 *     practised restore, and a certificate under 30 days marked with an icon and words;
 *   - the added panels (OPS-1.20, #8193): requests by client, webhook deliveries, leases that ran out, the
 *     alert rules with a quiet row for one that never fired, and the buttons that jump to a section;
 *   - the added panels of Database and Machines (OPS-1.21, #8194): the statements without a parameter value, and
 *     the containers with each restart and out-of-memory kill marked by an icon and a number;
 *   - Seen from outside, and Track record (OPS-1.18, #8191): the addresses in words, the six figures, how many
 *     days they cover, a bar a day, the deploys that needed a fix, and the incidents' lines, which nothing changes;
 *   - Product use (OPS-1.19, #8192): five figures and how old the count is, its panels in the design's order, the
 *     sign-up steps with the biggest loss named, free workspaces by projects used only where the plan has a limit,
 *     a number too small to show in words, never a zero for want of a count, and no name anywhere;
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
import { ADOPTION } from '../src/app/monitor/adoption/adoptionModel';
import { OPERATIONS, SOURCES, sourceOf, type PanelAnswer } from '../src/app/monitor/operations/operationsModel';
import {
  ANSWERS_END,
  ANSWER_TIMES,
  COUNTED_PANELS,
  MISSED_NIGHT,
  askedPanels,
  databaseRow,
  jsonAnswer,
  monitorAnswers,
  stopPostgres,
} from './helpers/monitor-answers';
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
  it('shows seven key figures, each with its change against the period before', async () => {
    await open();
    await settle();
    const tiles = within(screen.getByTestId('monitor-key-figures'));
    expect(tiles.getAllByRole('term').map((term) => term.textContent)).toEqual([
      'Availability',
      'Requests per second',
      'Worst p99',
      'Longest wait in the queue',
      'Peak connections',
      'Alerts firing',
      'Last backup',
    ]);
    expect(tiles.getByText('99.912%')).toBeInTheDocument();
    expect(tiles.getByText('▲ 6 times the previous')).toBeInTheDocument();
    expect(tiles.getByText('37 of 40')).toBeInTheDocument();
    expect(tiles.getByText('7.2 h ago')).toBeInTheDocument();
    expect(tiles.getByText('Certificate under 30 days')).toBeInTheDocument();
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
      'Requests per second by client',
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

  it('draws both sections in the design’s order, among all the page has', async () => {
    await open();
    await settle();
    expect(screen.getAllByRole('heading', { level: 2 }).map((heading) => heading.textContent)).toEqual([
      'Traffic what users feel',
      'Seen from outside a probe on another machine, and the browser itself',
      'Track record the last 90 days',
      'Product use what people do with Apiome',
      'Jobs worker, scheduler and queue',
      'Database PostgreSQL',
      'Machines and storage each container against its limit',
      'Safety net alerts, backups, certificates and the public edge',
      'Cost of watching budgets for the metrics database, and this page timing itself',
    ]);
    expect(headings('monitor-jobs')).toEqual([
      'Waiting jobs by type',
      'Oldest waiting job by type',
      'Worker slots in use',
      'Run time by type, p95',
      'Finished per minute by outcome',
      'Scheduler lag',
      'Failures by format and stage',
      'Webhook deliveries per minute by outcome',
      'Jobs whose lease ran out, per hour',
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
      'Transactions per second',
      'Checkpoints per hour',
      'Temporary files written',
      'Rows read per second, by how',
      'Statements that take the most database time',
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
    // Every chart; the matrix and the statements are tables of the whole range and have no time.
    expect(marked('monitor-jobs')).toEqual(Array(8).fill(mark));
    expect(marked('monitor-database')).toEqual(Array(12).fill(mark));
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

describe('Machines and storage, and Safety net', () => {
  const panel = (name: string) => screen.getByTestId(`monitor-panel-${name}`);
  const headings = (section: string) =>
    within(screen.getByTestId(section)).getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent);

  it('draws both sections last, in the design’s order', async () => {
    await open();
    await settle();
    expect(headings('monitor-machines')).toEqual([
      'Processor by container, % of its limit',
      'Memory by container, % of its limit',
      'Disk used, with 30-day forecast',
      'Network at the proxy',
      'Held back at its processor limit',
      'Time work stood waiting, whole machine',
      'Disk response time',
      'Event loop delay, p99',
      'REST worker threads busy',
      'Containers',
    ]);
    expect(headings('monitor-safety')).toEqual([
      'Alerts firing',
      'Backups, last 30 nights',
      'Certificate days left',
      'Refused at the proxy, per minute',
      'Sign-ins per minute',
    ]);
  });

  it('draws each container against its limit, and flags one that came close to it', async () => {
    await open('?range=1h');
    await settle();
    const cells = [...panel('container_cpu').querySelectorAll('.ops-multiples__cell')].map((cell) => cell.textContent);
    expect(cells).toHaveLength(10);
    expect(cells).toContain('apiome-workernow 42%, peak ▲ 97%');
    expect(cells).toContain('apiome-schedulernow 3%, peak 4%');
    // A container without a limit is measured against the machine, and says so.
    expect(cells).toContain('caddy (of the machine)now 1%, peak 2%');
    expect(within(panel('container_memory')).getByText('now 58%, peak ▲ 88%')).toBeInTheDocument();
  });

  it('forecasts the disk from 30 days in every view, and says how sure it is', async () => {
    await open('?range=1h');
    await settle();
    const disk = panel('disk_used');
    const sentence = '71% now, 90% in about 46 days, between 31 and 79';
    expect(disk).toHaveTextContent(sentence);
    expect(disk.querySelector('svg')).toHaveAttribute('aria-label', `Disk used, with 30-day forecast: ${sentence}`);
    expect(disk).toHaveTextContent('Act by 90%');
    // Two disks are read: the panel says which one it draws, and why.
    expect(disk).toHaveTextContent('/, the first to fill of 2 disks');
    const thirtyDays = requests.map((url) => new URL(url, 'http://localhost').searchParams).filter((query) => query.get('range') === '30d');
    expect(thirtyDays.map((query) => query.getAll('panel'))).toEqual([
      [
        'track_record',
        'days_on_target',
        'deploys_per_week',
        'incidents',
        'product_figures',
        'sign_up_steps',
        'free_plan_use',
        'disk_used',
        'backups',
        'watching_cost',
        'number_sources',
      ],
    ]);

    // Another range asks the view's panels again, and leaves the 30 days as they are.
    const before = requests.length;
    fireEvent.click(screen.getByRole('button', { name: '24h' }));
    await settle();
    const after = requests.slice(before).flatMap(askedPanels);
    expect(after).toContain('proxy_network');
    expect(after).not.toContain('disk_used');
    expect(after).not.toContain('backups');
    expect(panel('disk_used').closest('[data-panel]')).not.toHaveAttribute('data-busy');
    expect(disk).toHaveTextContent(sentence);
  });

  it('forecasts nothing from under a week of readings', async () => {
    const times = world.disk_used.times!;
    const since = times[times.length - 1] - 3 * 86_400_000;
    world.disk_used.series!.forEach((each) => (each.values = each.values.map((value, i) => (times[i] < since ? null : value))));
    await open();
    await settle();
    expect(panel('disk_used')).toHaveTextContent('71% now. No forecast yet: 3 days of readings, and it takes 7');
    expect(panel('disk_used').querySelector('.ops-forecast__band')).toHaveAttribute('d', '');
    expect(panel('disk_used')).not.toHaveTextContent('in about');
  });

  it('says so when no disk was read', async () => {
    world.disk_used = { ...world.disk_used, status: 'no_data', series: [] };
    await open();
    await settle();
    expect(panel('disk_used')).toHaveAttribute('data-state', 'no-data');
    expect(panel('disk_used')).toHaveTextContent('No disk has been read in the last 30 days.');
    // The same when the answer holds series and none of them has a reading.
    world.disk_used = { ...world.disk_used, status: 'ok', series: [{ id: '/', name: '/', values: world.disk_used.times!.map(() => null) }] };
    await act(async () => {
      jest.advanceTimersByTime(30_000);
    });
    await settle();
    expect(panel('disk_used')).toHaveTextContent('No disk has been read in the last 30 days.');
  });

  it('marks a night without a backup, and says the last practised restore', async () => {
    await open();
    await settle();
    const backups = panel('backups');
    expect(backups.querySelectorAll('.ops-backups__bar')).toHaveLength(29);
    const missed = backups.querySelectorAll('.ops-backups__missed');
    expect(missed).toHaveLength(1);
    expect(missed[0]).toHaveTextContent('✕12 Dec: no backup');
    expect(backups).toHaveTextContent('One night missed. Last restore practised 19 days ago.');
    // The axis is in whole gigabytes once a backup is that large.
    expect([...backups.querySelectorAll('.ops-axis__label')].map((label) => label.textContent)).toEqual(['0 GB', '10 GB', '20 GB', '30 GB']);
    expect(backups.querySelector('svg')).toHaveAttribute(
      'aria-label',
      'Backups, last 30 nights: One night missed. Last restore practised 19 days ago.',
    );
    // The same as a table, for a reader who cannot point at a bar.
    fireEvent.click(screen.getByRole('button', { name: 'Data for Backups, last 30 nights' }));
    const rows = within(screen.getByRole('table')).getAllByRole('row');
    expect(rows).toHaveLength(31);
    expect(rows[18]).toHaveTextContent('12 DecMissed');
    expect(rows[30]).toHaveTextContent('24 DecTaken26.4 GB13 min');
  });

  it('shows a backup skipped last night as missed today', async () => {
    const last = world.backups.rows!.length - 1;
    Object.assign(world.backups.rows![last - 1].cells, { state: 'missed', size_bytes: null, duration_seconds: null });
    Object.assign(world.backups.rows![last].cells, { state: 'none', size_bytes: null, duration_seconds: null });
    await open();
    await settle();
    const crosses = [...panel('backups').querySelectorAll('.ops-backups__missed')].map((cross) => cross.textContent);
    expect(crosses).toEqual(['✕12 Dec: no backup', '✕23 Dec: no backup']);
    // Today is not judged before it is over: no bar, and no cross.
    expect(panel('backups').querySelectorAll('.ops-backups__bar')).toHaveLength(27);
    expect(panel('backups')).toHaveTextContent('2 nights missed.');
    expect(MISSED_NIGHT).toBe('2026-12-12');
  });

  it('says why there are no backups to show', async () => {
    world.backups = { panel: 'backups', kind: 'table', status: 'unavailable', detail: 'No backup directory is set for this installation.' };
    await open();
    await settle();
    expect(panel('backups')).toHaveTextContent('Unavailable. No backup directory is set for this installation.');
    // It is not the metrics database's: the page does not say that is down.
    expect(screen.queryByTestId('monitor-database-down')).not.toBeInTheDocument();
    expect(panel('certificates')).not.toHaveAttribute('data-state');

    world.backups = { panel: 'backups', kind: 'table', status: 'no_data', rows: [] };
    await act(async () => {
      jest.advanceTimersByTime(30_000);
    });
    await settle();
    expect(panel('backups')).toHaveTextContent('No backup yet. The nights appear here once the first backup is taken.');
  });

  it('marks a certificate with under 30 days left with an icon and words', async () => {
    await open();
    await settle();
    const rows = within(panel('certificates')).getAllByRole('listitem');
    expect(rows.map((row) => row.textContent)).toEqual([
      'mock.example.com⚠ 22 days, under 30 days left',
      'docs.acme.example41 days',
      'studio.example.com58 days',
      'api.example.com64 days',
      'mcp.example.com64 days',
      'app.example.com71 days',
      'browse.example.com71 days',
    ]);
    expect(rows[0]).toHaveClass('ops-certs__row--soon');
    expect(rows[1]).not.toHaveClass('ops-certs__row--soon');
    expect(within(panel('certificates')).getByRole('status')).toHaveTextContent(
      '⚠ Under 30 days left: mock.example.com. The proxy should have renewed it by now.',
    );
  });

  it('says every certificate is fine when none ends soon, and that none is read when there is none', async () => {
    world.certificates.rows = world.certificates.rows!.filter((row) => row.id !== 'mock.example.com');
    await open();
    await settle();
    expect(within(panel('certificates')).getByRole('status')).toHaveTextContent('Every certificate has 30 days or more.');
    expect(panel('certificates')).not.toHaveTextContent('⚠');

    world.certificates = { ...world.certificates, status: 'no_data', rows: [] };
    await act(async () => {
      jest.advanceTimersByTime(30_000);
    });
    await settle();
    expect(panel('certificates')).toHaveTextContent('No certificate is being read.');
  });

  it('stacks what the proxy refused and the sign-ins, and draws the network as lines', async () => {
    await open();
    await settle();
    const legend = (name: string) =>
      within(within(panel(name)).getByRole('group', { name: /^Series in/ }))
        .getAllByRole('button')
        .map((button) => button.textContent);
    expect(legend('proxy_refusals')).toEqual(['404 internal path', '413 body too large', '429 rate limited']);
    expect(legend('sign_ins')).toEqual(['Succeeded', 'Failed']);
    expect(legend('proxy_network')).toEqual(['Out', 'In']);
    expect(panel('proxy_refusals').querySelectorAll('.ops-legend__swatch--box')).toHaveLength(3);
    expect(panel('proxy_network').querySelectorAll('.ops-legend__swatch--box')).toHaveLength(0);
  });
});

describe('the added panels of Traffic, Jobs and Safety net (#8193)', () => {
  const panel = (name: string) => screen.getByTestId(`monitor-panel-${name}`);
  const legend = (name: string) =>
    within(within(panel(name)).getByRole('group', { name: /^Series in/ }))
      .getAllByRole('button')
      .map((button) => button.textContent);

  it('stacks requests by client and webhook deliveries by outcome, and draws the lease alert', async () => {
    await open();
    await settle();
    expect(legend('requests_by_client')).toEqual(['Web app', 'MCP agents', 'API keys', 'CI actions', 'Command line']);
    expect(panel('requests_by_client').querySelectorAll('.ops-legend__swatch--box')).toHaveLength(5);
    expect(legend('webhook_deliveries')).toEqual(['Delivered', 'Retried', 'Gave up']);
    expect(panel('webhook_deliveries').querySelectorAll('.ops-legend__swatch--box')).toHaveLength(3);
    expect(within(panel('job_lease_expiries')).getByText('Alert 5')).toBeInTheDocument();
    expect(legend('error_budget_burn')).toEqual(['Over the last hour', 'Over the last 6 hours']);
  });

  /** The state of each block in each rule's row, by the rule's name. */
  const ruleRows = () =>
    Object.fromEntries(
      [...panel('alerts_firing').querySelectorAll('.ops-strip__name')].map((name) => [
        name.textContent,
        [...name.parentElement!.querySelectorAll('.ops-strip__block')].map((block) => block.getAttribute('class')!.split('--')[1]),
      ]),
    );

  it('draws one row a rule, and a rule that never fired as a quiet row', async () => {
    await open('?range=1h');
    await settle();
    const rows = ruleRows();
    expect(Object.keys(rows)).toEqual([
      'Database unreachable',
      'Job waiting over 7 min',
      'Job leases expiring',
      'Scheduler lag over 4 min',
      'No worker answering',
      'p99 over 1 s',
      '5xx over 1%',
      'Disk over 90%',
      'Certificate under 30 days',
      'Backup missed',
    ]);
    // Quiet all along. Only the last minute, which is not worked out yet, is an outline.
    expect(rows['Disk over 90%']).toEqual([...Array(59).fill('quiet'), 'gap']);
    expect(rows['p99 over 1 s']).toContain('fail');
    expect(rows['Certificate under 30 days']).toContain('warn');
    expect(panel('alerts_firing')).toHaveTextContent('Flat line: quietThin block: warningTall block: firing');
    // The events are listed once, under the health strip.
    expect(within(panel('alerts_firing')).queryAllByRole('definition')).toHaveLength(0);
  });

  it('keeps every rule’s row when none ever fired, and counts none', async () => {
    world.alerts_firing.series!.forEach((rule) => (rule.values = rule.values.map(() => 0)));
    await open('?range=1h');
    await settle();
    const rows = Object.values(ruleRows());
    expect(rows).toHaveLength(10);
    rows.forEach((states) => expect(new Set(states)).toEqual(new Set(['quiet'])));
    const tile = document.querySelector('[data-figure="alerts_firing"]');
    expect(tile).toHaveTextContent('Alerts firing0none');
  });

  it('still says the metrics database is down when the alert rules are read from PostgreSQL', async () => {
    for (const name of Object.keys(world)) {
      if (name === 'timeline' || name === 'alerts_firing') continue;
      world[name] = { panel: name, kind: world[name].kind, status: 'unavailable', detail: 'The metrics database did not answer.' };
    }
    await open();
    await settle();
    expect(screen.getByTestId('monitor-database-down')).toBeInTheDocument();
    expect(panel('alerts_firing')).not.toHaveAttribute('data-state');
  });

  it('jumps to each section, under the bar, and takes the focus along', async () => {
    const jumped: Element[] = [];
    const scroll = Object.getOwnPropertyDescriptor(Element.prototype, 'scrollIntoView');
    Element.prototype.scrollIntoView = function (this: Element) {
      jumped.push(this);
    };
    const tall = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetHeight')!;
    Object.defineProperty(HTMLElement.prototype, 'offsetHeight', {
      configurable: true,
      get(this: HTMLElement) {
        return this.tagName === 'NAV' ? 150 : 0;
      },
    });
    try {
      await open('?range=24h');
      await settle();
      const buttons = within(screen.getByRole('group', { name: 'Go to section' })).getAllByRole('button');
      expect(buttons.map((button) => button.textContent)).toEqual([
        'Traffic',
        'Seen from outside',
        'Track record',
        'Product use',
        'Jobs',
        'Database',
        'Machines and storage',
        'Safety net',
        'Cost of watching',
      ]);
      for (const button of buttons) {
        fireEvent.click(button);
        const heading = screen.getByRole('heading', { level: 2, name: new RegExp(`^${button.textContent} `) });
        expect(jumped[jumped.length - 1]).toBe(heading);
        expect(heading).toHaveFocus();
        expect(heading.style.scrollMarginTop).toBe('158px');
      }
      expect(jumped).toHaveLength(9);
      // The view, and the address that holds it, stay as they are.
      expect(window.location.search).toBe('?range=24h');
    } finally {
      Object.defineProperty(HTMLElement.prototype, 'offsetHeight', tall);
      if (scroll) Object.defineProperty(Element.prototype, 'scrollIntoView', scroll);
      else delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    }
  });
});

describe('the added panels of Database and Machines (#8194)', () => {
  const panel = (name: string) => screen.getByTestId(`monitor-panel-${name}`);
  const legend = (name: string) =>
    within(within(panel(name)).getByRole('group', { name: /^Series in/ }))
      .getAllByRole('button')
      .map((button) => button.textContent);
  const cells = (row: HTMLElement) => within(row).getAllByRole('cell').map((cell) => cell.textContent);

  it('stacks transactions, checkpoints and rows read, and draws the others as lines with their limits', async () => {
    await open();
    await settle();
    expect(legend('transactions')).toEqual(['Committed', 'Rolled back']);
    expect(legend('checkpoints')).toEqual(['On schedule', 'Forced by load']);
    expect(legend('rows_read')).toEqual(['Through an index', 'By scanning the table']);
    for (const name of ['transactions', 'checkpoints', 'rows_read']) {
      expect(panel(name).querySelectorAll('.ops-legend__swatch--box')).toHaveLength(2);
    }
    expect(within(panel('temporary_files')).getByRole('img')).toBeInTheDocument();
    expect(legend('held_back')).toEqual(['apiome-worker', 'postgres', 'rest', 'studio']);
    expect(legend('time_waiting')).toEqual(['For a processor', 'For memory', 'For the disk']);
    expect(legend('disk_response_time')).toEqual(['Read', 'Write']);
    expect(legend('event_loop_delay')).toEqual(['UI', 'Browse', 'MCP', 'Mock']);
    expect(panel('held_back').querySelectorAll('.ops-legend__swatch--box')).toHaveLength(0);
    expect(within(panel('event_loop_delay')).getByText('Warn 100 ms')).toBeInTheDocument();
    expect(within(panel('rest_threads_busy')).getByText('Warn 90%')).toBeInTheDocument();
  });

  it('prints the statements that take the most database time, the costliest first', async () => {
    await open();
    await settle();
    const table = within(panel('top_statements'));
    expect(table.getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
      'Statement',
      'Calls per second',
      'Mean time',
      'Share of database time',
      'Against previous',
      'Trend',
    ]);
    const rows = table.getAllByRole('row').slice(1);
    // Two statements share a name; both are there.
    expect(rows.map((row) => within(row).getByRole('rowheader').textContent)).toEqual([
      'SELECT versions',
      'UPDATE job',
      'SELECT classes',
      'INSERT agent_invocations',
      'SELECT versions',
      'WITH job',
    ]);
    expect(cells(rows[0]).slice(0, 4)).toEqual(['41', '2.9 ms', '38%', '▲ 28%']);
    expect(rows[0].querySelector('.ops-share i')).toHaveStyle({ width: '38.4%' });
    expect(rows[0].querySelector('.ops-spark path')!.getAttribute('d')).toMatch(/^M1\.0 /);
  });

  it('never shows a parameter value, even when an answer carries the text of a statement', async () => {
    const text = "SELECT * FROM users WHERE email = 'ada@example.com'";
    world.top_statements.columns = [{ id: 'query', name: 'Query', unit: 'text' }];
    world.top_statements.rows!.forEach((row) => (row.cells.query = text));
    await open();
    await settle();
    expect(panel('top_statements')).toHaveTextContent('SELECT versions');
    expect(screen.getByTestId('monitor-site').outerHTML).not.toContain('ada@example.com');
  });

  it('marks a restart and an out-of-memory kill with an icon and a number', async () => {
    await open();
    await settle();
    const table = within(panel('containers'));
    expect(table.getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
      'Container',
      'Version',
      'Up for',
      'Restarts, 7 days',
      'Out-of-memory kills, 7 days',
      'Processor',
      'Memory',
      'Held back',
    ]);
    const row = (name: string) => table.getByRole('rowheader', { name }).closest('tr')!;
    expect(cells(row('apiome-worker'))).toEqual(['1.984.1', '1.9 h', '⚠ 2', '⚠ 1', '42%', '58%', '3.4%']);
    expect(cells(row('mcp')).slice(2, 4)).toEqual(['⚠ 1', '0']);
    expect(cells(row('caddy'))).toEqual(['2.8-alpine', '41 d', '0', '0', '1.2%', '0.4%', 'No limit']);
    expect(panel('containers')).toHaveTextContent('read at the end of the range shown');
  });
});

describe('Seen from outside, and Track record (#8191)', () => {
  const panel = (name: string) => screen.getByTestId(`monitor-panel-${name}`);
  const legend = (name: string) =>
    within(within(panel(name)).getByRole('group', { name: /^Series in/ }))
      .getAllByRole('button')
      .map((button) => button.textContent);
  const headings = (section: string) =>
    within(screen.getByTestId(section)).getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent);
  const bars = (kind: string) => panel('days_on_target').querySelectorAll(`.ops-strip__block--${kind}`);

  it('draws both sections’ panels in the design’s order', async () => {
    await open();
    await settle();
    expect(headings('monitor-outside')).toEqual([
      'Reachable from outside, by address',
      'Time to first byte from outside, by step',
      'Page load in the browser, p75',
      'Delay after a click in the browser, p75',
    ]);
    expect(headings('monitor-record')).toEqual(['On target, day by day', 'Deploys per week', 'Incidents']);
  });

  it('shows each address as blocks with words for their shapes, and the steps stacked', async () => {
    await open('?range=1h');
    await settle();
    const strip = panel('outside_reachable');
    expect([...strip.querySelectorAll('.ops-strip__name')].map((name) => name.textContent)).toEqual([
      'app',
      'browse',
      'api',
      'mcp',
      'mock',
      'docs',
    ]);
    expect(strip).toHaveTextContent('Full block: answered in timeThin block: answered slowlyTall block: failed');
    expect(strip.querySelectorAll('.ops-strip__block--fail').length).toBeGreaterThan(0);
    // The events are listed once, under the health strip.
    expect(within(strip).queryAllByRole('definition')).toHaveLength(0);
    expect(legend('outside_first_byte_steps')).toEqual(['Name lookup', 'Connect', 'Secure handshake', 'Waiting for Apiome']);
    expect(panel('outside_first_byte_steps').querySelectorAll('.ops-legend__swatch--box')).toHaveLength(4);
    expect(within(panel('browser_page_load')).getByText('Good under 2.5 s')).toBeInTheDocument();
    expect(within(panel('browser_click_delay')).getByText('Good under 200 ms')).toBeInTheDocument();
    expect(legend('browser_page_load')).toEqual(['Web app', 'Browse']);
  });

  it('says where the readings come from when there are none', async () => {
    for (const name of ['outside_reachable', 'browser_page_load']) {
      world[name] = { panel: name, kind: 'series', status: 'no_data', times: ANSWER_TIMES, series: [] };
    }
    await open();
    await settle();
    expect(panel('outside_reachable')).toHaveTextContent('No reading of the outside probe in this range.');
    expect(panel('browser_page_load')).toHaveTextContent('No page view was timed in this range.');
  });

  it('shows six figures of the 90 days, and says nothing of days when it covers them all', async () => {
    await open();
    await settle();
    const tiles = [...screen.getByTestId('monitor-record-figures').children].map((tile) =>
      [...tile.children].map((part) => part.textContent),
    );
    expect(tiles).toEqual([
      ['Time on target', '99.89%', '133 minutes off'],
      ['Incidents', '3'],
      ['Noticed after', '8 min', 'median'],
      ['Back to normal after', '44 min', 'median'],
      ['Deploys', '45', '3.5 a week'],
      ['Deploys that needed a fix', '2', '4% of them'],
    ]);
    expect(screen.queryByTestId('monitor-record-coverage')).not.toBeInTheDocument();
  });

  it('says how many days it covers with under 90 days of history, and outlines the others', async () => {
    world.days_on_target.rows!.slice(0, 54).forEach((row) => Object.assign(row.cells, { state: 'none', minutes_off: null, longest: 0 }));
    await open();
    await settle();
    expect(screen.getByTestId('monitor-record-coverage')).toHaveTextContent(
      'Covers 36 of the 90 days, from 19 Nov: nothing was read on the others.',
    );
    expect(bars('gap')).toHaveLength(54);
    expect(panel('days_on_target')).toHaveTextContent('An outline is a day nothing was read.');
  });

  it('says so when nothing is recorded yet', async () => {
    world.days_on_target.rows!.forEach((row) => Object.assign(row.cells, { state: 'none', minutes_off: null, longest: 0 }));
    world.days_on_target.status = 'no_data';
    world.incidents = { panel: 'incidents', kind: 'table', status: 'no_data', rows: [] };
    world.deploys_per_week = { panel: 'deploys_per_week', kind: 'table', status: 'no_data', rows: [] };
    world.track_record = { panel: 'track_record', kind: 'table', status: 'no_data', rows: [] };
    await open();
    await settle();
    expect(screen.getByTestId('monitor-record-coverage')).toHaveTextContent('Covers no day yet.');
    expect(panel('days_on_target')).toHaveTextContent('Nothing is recorded yet.');
    expect(panel('incidents')).toHaveTextContent('Nothing is recorded yet.');
    expect(panel('deploys_per_week')).toHaveTextContent('No deploy in the last 13 weeks.');
    expect(within(screen.getByTestId('monitor-record-figures')).getAllByText('No reading')).toHaveLength(6);
  });

  it('draws one bar a day, a tall one for a day with an incident', async () => {
    await open();
    await settle();
    const height = (kind: string) => [...bars(kind)].map((bar) => Number(bar.getAttribute('height')));
    expect(height('ok')).toEqual(Array(87).fill(44));
    expect(height('fail')).toEqual([68, 68]);
    expect(height('warn')).toEqual([68]);
    expect([...bars('fail')].map((bar) => bar.textContent)).toEqual([
      '24 Oct: 71 minutes off target',
      '24 Dec: 44 minutes off target',
    ]);
    expect(panel('days_on_target')).toHaveTextContent('90 days agoToday');
    expect(panel('days_on_target').querySelector('svg')).toHaveAttribute(
      'aria-label',
      'On target, day by day: 3 of 90 days with an incident',
    );
    // The colour's meaning in words, for each day.
    fireEvent.click(screen.getByRole('button', { name: 'Data for On target, day by day' }));
    const rows = within(screen.getByRole('table')).getAllByRole('row');
    expect(rows).toHaveLength(91);
    expect(rows[90]).toHaveTextContent('24 DecIncident, over 30 minutes44');
    expect(rows[67]).toHaveTextContent('1 DecIncident, 30 minutes or less18');
  });

  it('marks the weeks with a deploy that needed a fix with an icon as well as a colour', async () => {
    await open();
    await settle();
    const deploys = panel('deploys_per_week');
    expect(deploys.querySelectorAll('[data-week]')).toHaveLength(13);
    const marked = [...deploys.querySelectorAll('.ops-deploys__mark')].map((mark) => mark.closest('g')!.querySelector('title')!.textContent);
    expect(marked).toEqual(['Week of 26 Oct: 3 deploys, 1 needed a fix', 'Week of 30 Nov: 4 deploys, 1 needed a fix']);
    expect([...deploys.querySelectorAll('.ops-axis .ops-axis__label')].map((label) => label.textContent)).toEqual(['0', '2', '4', '6']);
    expect(deploys).toHaveTextContent('Went out cleanNeeded a fix');
  });

  it('shows the lines written in the admin console, and has no control that changes them', async () => {
    Object.assign(world.incidents.rows![1].cells, { cause: null, changed: '  ' });
    await open();
    await settle();
    const table = within(panel('incidents'));
    expect(table.getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
      'Day',
      'What people saw',
      'Noticed after',
      'Back to normal after',
      'Cause',
      'What changed',
    ]);
    const rows = () => table.getAllByRole('row').slice(1).map((row) => [...row.children].map((cell) => cell.textContent));
    expect(rows()[0]).toEqual([
      'Today',
      'Exports queued and REST slow',
      '8 min',
      '44 min',
      'Export pool too small for one bulk export',
      'Pool raised from 2 to 4',
    ]);
    expect(rows()[1]).toEqual(['1 Dec', 'Sign-in failed for some people', '3 min', '18 min', 'Not written yet', 'Not written yet']);

    // Written in the admin console meanwhile: the next reading shows it.
    world.incidents.rows![1].cells.cause = 'A deploy carried a wrong setting';
    await act(async () => {
      jest.advanceTimersByTime(30_000);
    });
    await settle();
    expect(rows()[1][4]).toBe('A deploy carried a wrong setting');
    expect(panel('incidents').querySelectorAll('button, a, input, textarea, select, [contenteditable]')).toHaveLength(0);
  });

  it('says so when there was no incident', async () => {
    world.incidents.rows = [];
    await open();
    await settle();
    expect(panel('incidents')).toHaveAttribute('data-state', 'nothing');
    expect(panel('incidents')).toHaveTextContent('No incident in the last 90 days.');
  });

  it('stays as it is when the range changes', async () => {
    await open();
    await settle();
    const before = requests.length;
    fireEvent.click(screen.getByRole('button', { name: '7d' }));
    await settle();
    const after = requests.slice(before).flatMap(askedPanels);
    expect(after).toContain('outside_reachable');
    for (const name of ['track_record', 'days_on_target', 'deploys_per_week', 'incidents']) expect(after).not.toContain(name);
  });
});

describe('Product use (#8192)', () => {
  const section = () => screen.getByTestId('monitor-product');
  const panel = (name: string) => screen.getByTestId(`monitor-panel-${name}`);
  const figures = () => within(screen.getByTestId('monitor-product-figures'));
  const bars = (name: string) =>
    [...panel(name).querySelectorAll('li')].map((row) => [...row.children].map((part) => part.textContent));

  it('shows five figures, and under them how old the count is and how many workspaces it leaves out', async () => {
    await open();
    await settle();
    expect(within(section()).getByRole('heading', { level: 2 })).toHaveTextContent('Product use what people do with Apiome');
    expect(figures().getAllByRole('term').map((term) => term.textContent)).toEqual([
      'Workspaces',
      'Projects in the library',
      'Versions on record',
      'Median quality score',
      'Agents connected now',
    ]);
    expect(figures().getAllByRole('definition').map((item) => item.textContent)).toEqual([
      '258',
      '35 on a paid plan',
      '1,387',
      'one spec is one project',
      '9,412',
      '6.8 a project',
      '81',
      'of 100',
      '64',
      'over MCP',
    ]);
    expect(screen.getByTestId('monitor-product-counted')).toHaveTextContent(
      /^Counted 23 min ago, at \d\d:\d\d\. 2 workspaces are left out of every count\.$/,
    );
  });

  it('draws its panels in the design’s order, each count with its age beside the title', async () => {
    await open();
    await settle();
    expect(within(section()).getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent)).toEqual([
      'Projects in the library, by format',
      'Workspaces that did something',
      'Quality score across all projects',
      'Imports per hour by outcome',
      'Questions answered over MCP, per minute',
      'From sign-up to first value, last 30 days',
      'Free workspaces, by projects used of 5',
    ]);
    for (const name of ['projects_by_format', 'active_workspaces', 'quality_scores', 'sign_up_steps', 'free_plan_use']) {
      expect(panel(name).querySelector('.ops-panel__source:not(.ops-panel__source--named)')).toHaveTextContent(/^Counted 23 min ago$/);
    }
    // What the services count as it happens has no count to be old.
    expect(panel('imports_by_outcome').querySelector('.ops-panel__source:not(.ops-panel__source--named)')).toBeNull();
    expect(panel('mcp_questions').querySelector('.ops-panel__source:not(.ops-panel__source--named)')).toBeNull();
    // Eight formats as a stack, with the smallest together as Other.
    const legend = within(panel('projects_by_format')).getByRole('group', { name: 'Series in Projects in the library, by format' });
    expect(within(legend).getAllByRole('button').map((button) => button.textContent)).toEqual([
      'OpenAPI',
      'JSON Schema',
      'AsyncAPI',
      'Protobuf',
      'GraphQL',
      'Arazzo',
      'Avro',
      'Other',
    ]);
  });

  it('names the step most people stop at, and gives a step too few took in words and without a bar', async () => {
    await open();
    await settle();
    expect(bars('sign_up_steps')).toEqual([
      ['Signed up', '', '312 · 100%'],
      ['Imported a first spec', '', '221 · 71%'],
      ['Saw its quality score', '', '199 · 64%'],
      ['Imported a second version', '', '118 · 38%'],
      ['Connected an agent over MCP', '', 'Too few to say'],
    ]);
    const drawn = [...panel('sign_up_steps').querySelectorAll('.ops-certs__bar')].map((bar) => bar.querySelector('i')?.style.width ?? null);
    expect(drawn.slice(0, 2)).toEqual(['100%', `${(221 / 312) * 100}%`]);
    expect(drawn[4]).toBeNull();
    expect(within(panel('sign_up_steps')).getByRole('status')).toHaveTextContent(
      'Most are lost between “Saw its quality score” and “Imported a second version”: 41% stop there. A step too few people took is not compared.',
    );
  });

  it('draws free workspaces by projects used, the limit’s row named, with how many have used them all', async () => {
    await open();
    await settle();
    expect(bars('free_plan_use')).toEqual([
      ['0 of 5', '', '44'],
      ['1 of 5', '', '61'],
      ['2 of 5', '', '38'],
      ['3 of 5', '', '27'],
      ['4 of 5', '', '19'],
      ['5 of 5, the limit', '', '34'],
    ]);
    expect(panel('free_plan_use').querySelectorAll('.ops-certs__row--limit')).toHaveLength(1);
    expect(within(panel('free_plan_use')).getByRole('status')).toHaveTextContent(
      '34 free workspaces have used all 5 projects. A paid plan is for them.',
    );
  });

  it('has no free-plan panel where no project limit is set, before and after its answer', async () => {
    delete world.free_plan_use.limit;
    world.free_plan_use.rows = [];
    await open();
    expect(document.querySelector('[data-panel="free_plan_use"]')).toBeNull();
    await settle();
    // It is asked for with its neighbour: that is how the page learns that there is nothing to draw.
    expect(asked()).toContain('free_plan_use');
    expect(document.querySelector('[data-panel="free_plan_use"]')).toBeNull();
    expect(within(section()).queryByText(/Free workspaces/)).not.toBeInTheDocument();
    expect(within(section()).getAllByRole('heading', { level: 3 })).toHaveLength(6);
  });

  it('says of a count too small to show that it is, in the figures and in a chart’s legend', async () => {
    world.product_figures.rows![0] = { id: 'workspaces', cells: { figure: 'Workspaces', value: null, note: null }, too_few: true };
    const hour = world.active_workspaces.series![0];
    Object.assign(hour, { too_few: true, latest: undefined, values: hour.values.map(() => null) });
    await open();
    await settle();
    expect(figures().getAllByRole('definition')[0]).toHaveTextContent('Too few to say');
    const legend = within(panel('active_workspaces')).getByRole('group', { name: /^Series in/ });
    expect(within(legend).getAllByRole('button').map((button) => button.textContent)).toEqual([
      'In the last hour (too few to say)',
      'In the last day',
      'In the last 7 days',
    ]);
  });

  it('keeps the last good count when a run failed, and says that it waits for a new one', async () => {
    for (const name of COUNTED_PANELS) Object.assign(world[name], { counted_at: ANSWERS_END - 3.2 * HOUR, old: true });
    await open();
    await settle();
    expect(screen.getByTestId('monitor-product-counted')).toHaveTextContent(
      /^Counted 3\.2 h ago, at \d\d:\d\d\. Waiting for a new count: a run failed since, or the next one is late\. The numbers are still that count’s\. 2 workspaces/,
    );
    expect(figures().getByText('1,387')).toBeInTheDocument();
    expect(panel('sign_up_steps').querySelector('.ops-panel__source:not(.ops-panel__source--named)')).toHaveTextContent(
      'Counted 3.2 h ago, waiting for a new count',
    );
    expect(bars('sign_up_steps')[0]).toEqual(['Signed up', '', '312 · 100%']);
  });

  it('shows no zero while nothing has been counted: it says so', async () => {
    const never = (panel: string, kind: string): PanelAnswer => ({ panel, kind, status: 'no_data', rows: [], series: [], times: [] });
    for (const name of COUNTED_PANELS) world[name] = never(name, world[name].kind);
    // The sessions open now are read, not counted: they are there all the same.
    world.product_figures = { ...world.product_figures, status: 'ok', rows: [{ id: 'agents', cells: { value: 3, note: 'over MCP' } }] };
    await open();
    await settle();
    expect(figures().getAllByRole('definition').map((item) => item.textContent)).toEqual([
      'No count',
      'No count',
      'No count',
      'No count',
      '3',
      'over MCP',
    ]);
    expect(screen.getByTestId('monitor-product-counted')).toHaveTextContent(
      'Nothing has been counted yet. The worker counts once an hour.',
    );
    for (const name of ['projects_by_format', 'active_workspaces', 'quality_scores', 'sign_up_steps']) {
      expect(panel(name)).toHaveAttribute('data-state', 'no-data');
      expect(panel(name)).toHaveTextContent('Nothing has been counted yet. The worker counts once an hour.');
    }
    expect(document.querySelector('[data-panel="free_plan_use"]')).toBeNull();
    // The two live charts have a zero on their axis; no figure and no count is one.
    expect([...section().querySelectorAll('dd, b')].map((each) => each.textContent)).not.toContain('0');
  });

  it('waits while PostgreSQL does not answer, with no figure at all, and carries on when it does', async () => {
    await open('?range=1h');
    await settle();
    stopPostgres(world, ANSWERS_END - 2 * 60_000);
    await act(async () => {
      jest.advanceTimersByTime(15_000);
    });
    await settle();
    expect(screen.queryByTestId('monitor-product-figures')).not.toBeInTheDocument();
    expect(screen.getByTestId('monitor-product-waiting')).toHaveTextContent(
      /^Waiting for the database\. These numbers are counted from Apiome’s own tables, which can’t be read right now\. The last count was made at \d\d:\d\d\.$/,
    );
    const waiting = [...section().querySelectorAll('[data-state="waiting"]')];
    expect(waiting.map((each) => each.getAttribute('data-testid'))).toEqual([
      'monitor-panel-projects_by_format',
      'monitor-panel-active_workspaces',
      'monitor-panel-quality_scores',
      'monitor-panel-sign_up_steps',
      'monitor-panel-free_plan_use',
    ]);
    for (const each of waiting) {
      expect(each).toHaveTextContent(
        'Waiting for the database. This is counted from Apiome’s own tables, which can’t be read right now.',
      );
    }
    // What the services count themselves carries on.
    expect(panel('imports_by_outcome').querySelector('svg')).not.toBeNull();
    expect(panel('mcp_questions').querySelector('svg')).not.toBeNull();

    world = monitorAnswers();
    await act(async () => {
      jest.advanceTimersByTime(15_000);
    });
    await settle();
    expect(screen.queryByTestId('monitor-product-waiting')).not.toBeInTheDocument();
    expect(figures().getByText('9,412')).toBeInTheDocument();
    expect(section().querySelectorAll('[data-state="waiting"]')).toHaveLength(0);
  });

  it('names no workspace, project or person, whatever else an answer holds', async () => {
    const names = { workspace: 'acme-corp', project: 'orders-api', person: 'ada@example.com', tenant_slug: 'globex' };
    for (const name of ['product_figures', 'sign_up_steps', 'free_plan_use']) {
      world[name].rows!.forEach((row) => Object.assign(row.cells, names));
    }
    for (const name of ['projects_by_format', 'active_workspaces', 'quality_scores']) {
      world[name].series!.forEach((each) => Object.assign(each, names));
    }
    await open();
    await settle();
    for (const name of Object.values(names)) expect(section()).not.toHaveTextContent(name);
    expect(section().querySelectorAll('a, button:not(.ops-legend__item):not(.ops-panel__data)')).toHaveLength(0);
  });
});

describe('what is asked for', () => {
  it('asks for the panels in view in one request, and for those that always compare in another', async () => {
    await open();
    await settle();
    // The page-wide three go first, before anything is known to be in view.
    expect(requests).toHaveLength(5);
    expect(askedPanels(requests[0])).toEqual(['timeline', 'collectors', 'database']);
    const [always, charts, more, thirtyDays] = requests.slice(1).map((url) => new URL(url, 'http://localhost').searchParams);
    // The track record, the last count of product use, the disk forecast and the backups are the same
    // whatever the page shows.
    expect(thirtyDays.getAll('panel')).toEqual([
      'track_record',
      'days_on_target',
      'deploys_per_week',
      'incidents',
      'product_figures',
      'sign_up_steps',
      'free_plan_use',
      'disk_used',
      'backups',
      'watching_cost',
      'number_sources',
    ]);
    expect(thirtyDays.get('range')).toBe('30d');
    expect(thirtyDays.get('compare')).toBeNull();
    expect(always.getAll('panel')).toEqual(['key_figures', 'slowest_routes', 'top_statements']);
    expect(always.get('compare')).toBe('true');
    expect(always.get('range')).toBe('6h');
    expect(charts.get('compare')).toBeNull();
    // The monitor API answers 40 panels at once: the rest go in a second request, for the same time.
    expect(charts.getAll('panel')).toHaveLength(40);
    expect(more.get('range')).toBe('6h');
    expect(more.get('compare')).toBeNull();
    expect([...charts.getAll('panel'), ...more.getAll('panel')]).toEqual([
      'alerts_firing',
      'service_health',
      'error_rate',
      'latency_percentiles',
      'response_time_heatmap',
      'requests_by_result',
      'requests_by_client',
      'error_budget',
      'error_budget_burn',
      'requests_in_flight',
      'sql_statements_per_request',
      'open_streams',
      'outside_reachable',
      'outside_first_byte_steps',
      'browser_page_load',
      'browser_click_delay',
      'projects_by_format',
      'active_workspaces',
      'quality_scores',
      'imports_by_outcome',
      'mcp_questions',
      'jobs_waiting',
      'jobs_oldest_waiting',
      'worker_slots_in_use',
      'job_run_time',
      'jobs_finished',
      'scheduler_lag',
      'failures_by_stage',
      'webhook_deliveries',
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
      'container_cpu',
      'container_memory',
      'proxy_network',
      'held_back',
      'time_waiting',
      'disk_response_time',
      'event_loop_delay',
      'rest_threads_busy',
      'containers',
      'certificates',
      'proxy_refusals',
      'sign_ins',
      'metrics_database_processor',
      'metrics_database_memory',
      'history_on_disk',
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
    expect(asked().slice(3)).toEqual(['key_figures', 'alerts_firing', 'error_rate']);
    expect(screen.getByTestId('monitor-panel-open_streams')).toHaveAttribute('data-state', 'loading');
    expect(asked()).not.toContain('slowest_routes');

    // Scrolled down: the routes come into view, and what left it is not asked for again.
    act(() => report([{ target: slot('error_rate'), isIntersecting: false }, { target: slot('slowest_routes'), isIntersecting: true }]));
    await settle();
    expect(asked().slice(6)).toEqual(['slowest_routes']);
    // Whether PostgreSQL answers is asked every 15 seconds; the rest of a six-hour view every 30.
    await act(async () => {
      jest.advanceTimersByTime(15_000);
    });
    await settle();
    expect(asked().slice(7)).toEqual(['database']);
    await act(async () => {
      jest.advanceTimersByTime(15_000);
    });
    await settle();
    expect(asked().slice(8).sort()).toEqual(['alerts_firing', 'collectors', 'database', 'key_figures', 'slowest_routes', 'timeline']);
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
    // With the comparison on, every panel of the view goes in one request.
    const query = new URL(requests[1], 'http://localhost').searchParams;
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
    expect(requests.length).toBe(before + 4);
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
    expect(requests.length).toBe(before + 4);
    await act(async () => {
      jest.advanceTimersByTime(30_000);
    });
    expect(requests.length).toBe(before + 8);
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
    expect(within(screen.getByTestId('monitor-key-figures')).getAllByText('Loading…')).toHaveLength(7);
    expect(panel.closest('[data-panel]')).toHaveAttribute('aria-busy', 'true');
    expect(screen.getByTestId('monitor-live')).toHaveTextContent('Live');
  });

  it('says a panel has no readings yet, and leaves the others drawn', async () => {
    world.open_streams = { panel: 'open_streams', kind: 'series', status: 'no_data', times: ANSWER_TIMES, series: [] };
    world.key_figures = { panel: 'key_figures', kind: 'table', status: 'no_data', rows: [] };
    world.alerts_firing = { panel: 'alerts_firing', kind: 'series', status: 'no_data', times: ANSWER_TIMES, series: [] };
    await open();
    await settle();
    const panel = screen.getByTestId('monitor-panel-open_streams');
    expect(panel).toHaveAttribute('data-state', 'no-data');
    expect(within(panel).getByRole('status')).toHaveTextContent('No readings in this range yet.');
    expect(within(screen.getByTestId('monitor-key-figures')).getAllByText('No reading')).toHaveLength(7);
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
    expect(within(screen.getByTestId('monitor-key-figures')).getAllByText('Unavailable')).toHaveLength(7);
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
    expect(screen.getAllByText('No readings')).toHaveLength(17);
    // The track record is read from PostgreSQL: it waits, and says so.
    const waiting = [...document.querySelectorAll('[data-state="unavailable"], [data-state="no-data"]')];
    expect(waiting.map((panel) => panel.getAttribute('data-testid'))).toEqual([
      'monitor-panel-days_on_target',
      'monitor-panel-deploys_per_week',
      'monitor-panel-incidents',
    ]);
    expect(waiting[0]).toHaveTextContent('Unavailable. PostgreSQL did not answer.');
    expect(within(screen.getByTestId('monitor-record-figures')).getAllByText('Unavailable')).toHaveLength(6);
    expect(screen.queryByTestId('monitor-record-coverage')).not.toBeInTheDocument();
    expect(banner()).toHaveTextContent('the track record and the product-use counts wait for it');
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
  const PLOT_WIDTHS: Record<string, number> = {
    'ops-slot--w12': 1374,
    'ops-slot--w8': 906,
    'ops-slot--w6': 673,
    'ops-slot--w3': 322,
  };
  /** In a slot of four columns, which has no class of its own. */
  const USUAL = 439;
  const measured = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientWidth');

  beforeEach(() => {
    Object.defineProperty(HTMLElement.prototype, 'clientWidth', {
      configurable: true,
      get(this: HTMLElement) {
        const slot = this.closest('[data-panel]');
        if (!slot) return 0;
        const wide = Object.keys(PLOT_WIDTHS).find((name) => slot.classList.contains(name));
        return wide ? PLOT_WIDTHS[wide] : USUAL;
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
    expect(screen.getByTestId('monitor-product-counted')).toHaveTextContent('Counted 23 min ago, at 11:37.');
    writeA11yFixture('monitor-operations', liveMarkup(document.body.firstElementChild as Element));
  });

  it('fixture: the same hour with PostgreSQL stopped twelve minutes ago', async () => {
    world = monitorAnswers('smooth');
    stopPostgres(world, ANSWERS_END - 12 * 60_000);
    window.history.replaceState(null, '', '/monitor?range=1h');
    render(<OperationsDashboard timeZone="UTC" />);
    await settle();
    expect(screen.getByTestId('monitor-postgres-down')).toHaveTextContent('Database unreachable since 11:48.');
    expect(screen.getByTestId('monitor-product-waiting')).toHaveTextContent('The last count was made at 11:37.');
    writeA11yFixture('monitor-operations-database-unreachable', liveMarkup(document.body.firstElementChild as Element));
  });
});

describe('every panel names its source, and Cost of watching (#8195)', () => {
  const panelsOnPage = () => Array.from(document.querySelectorAll<HTMLElement>('[data-testid^="monitor-panel-"]'));
  const named = (panel: Element) => panel.querySelector('.ops-panel__source--named');

  it('names the source in the header of every panel, drawn or not', async () => {
    await open();
    await settle();
    const panels = panelsOnPage();
    expect(panels).toHaveLength(OPERATIONS.panels.length);
    for (const panel of panels) {
      const spec = OPERATIONS.panels.find((each) => `monitor-panel-${each.id}` === panel.dataset.testid)!;
      const source = sourceOf(spec.source);
      expect([spec.id, named(panel)?.textContent]).toEqual([spec.id, source.name]);
      expect(named(panel)).toHaveAttribute('title', source.what);
      expect(named(panel)).toHaveAttribute('data-source', spec.source);
      // In the header, beside the title.
      expect(named(panel)?.parentElement).toBe(panel.querySelector('.ops-panel__header'));
    }
    expect(named(screen.getByTestId('monitor-panel-cache_hit_ratio'))).toHaveTextContent('PostgreSQL views');
    expect(named(screen.getByTestId('monitor-panel-top_statements'))).toHaveTextContent('pg_stat_statements');
    expect(named(screen.getByTestId('monitor-panel-backups'))).toHaveTextContent('Stored history');
    // A count's age stands after the name, not instead of it.
    const counted = screen.getByTestId('monitor-panel-projects_by_format');
    expect(Array.from(counted.querySelectorAll('.ops-panel__source')).map((each) => each.textContent)).toEqual([
      'Hourly count',
      'Counted 23 min ago',
    ]);
  });

  it('names the source of a panel that has only words', async () => {
    world.error_rate = { panel: 'error_rate', kind: 'series', status: 'unavailable', detail: 'The metrics database did not answer.' };
    world.browser_page_load = { ...world.browser_page_load, status: 'no_data', times: [], series: [] };
    await open();
    await settle();
    expect(screen.getByTestId('monitor-panel-error_rate')).toHaveAttribute('data-state', 'unavailable');
    expect(named(screen.getByTestId('monitor-panel-error_rate'))).toHaveTextContent('App counters');
    expect(named(screen.getByTestId('monitor-panel-browser_page_load'))).toHaveTextContent('Browser beacon');
  });

  it('draws the last section as in the design: seven figures, the table of sources, three charts', async () => {
    await open();
    await settle();
    const section = within(screen.getByTestId('monitor-cost'));
    expect(section.getByRole('heading', { level: 2 })).toHaveTextContent(
      'Cost of watching budgets for the metrics database, and this page timing itself',
    );
    expect(section.getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent)).toEqual([
      'Where every number comes from',
      'Metrics database processor, % of one core',
      'Metrics database memory',
      'History on disk',
    ]);
    const tiles = within(screen.getByTestId('monitor-cost-figures'));
    expect(tiles.getAllByRole('term').map((term) => term.textContent)).toEqual([
      'Numbers kept over time',
      'Readings a minute',
      'History kept for',
      'History on disk',
      'Metrics database processor',
      'Metrics database memory',
      'This page',
    ]);
    const all = OPERATIONS.panels.length + ADOPTION.panels.length;
    expect(tiles.getByText('1,840')).toBeInTheDocument();
    expect(tiles.getByText(`for ${all} panels on both dashboards`)).toBeInTheDocument();
    expect(tiles.getByText('60 days')).toBeInTheDocument();
    expect(tiles.getByText('410 MB')).toBeInTheDocument();
    expect(tiles.getByText('budget 2.0 GB')).toBeInTheDocument();
    expect(tiles.getByText('of one core; budget 2%')).toBeInTheDocument();
    expect(tiles.getByText('budget 256 MB')).toBeInTheDocument();
    // The budget is the line of each chart, as the monitor API answered it. As on every chart, a line
    // the readings are far under is left out, so that they can still be read: the figure has it.
    expect(within(screen.getByTestId('monitor-panel-metrics_database_memory')).getByText('Budget 256 MB')).toBeInTheDocument();
    expect(within(screen.getByTestId('monitor-panel-history_on_disk')).queryByText('Budget 2.0 GB')).toBeNull();
    world.history_on_disk = {
      ...world.history_on_disk,
      series: [{ id: 'history', name: 'History', values: world.history_on_disk.times!.map(() => 1900) }],
    };
    fireEvent.click(screen.getByRole('button', { name: '24h' }));
    await settle();
    expect(within(screen.getByTestId('monitor-panel-history_on_disk')).getByText('Budget 2.0 GB')).toBeInTheDocument();
    expect(named(screen.getByTestId('monitor-panel-history_on_disk'))).toHaveTextContent('Metrics database');
  });

  it('counts the panels of each source from the page’s own panels, beside what the monitor API counted', async () => {
    await open();
    await settle();
    const table = within(screen.getByTestId('monitor-panel-number_sources'));
    expect(table.getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
      'Source',
      'What it is',
      'Panels',
      'Numbers kept',
      'Read every',
      'What it adds to the machine',
    ]);
    const rows = table.getAllByRole('row').slice(1);
    expect(rows.map((row) => within(row).getByRole('rowheader').textContent)).toEqual(SOURCES.map((source) => source.name));
    const both = [...OPERATIONS.panels, ...ADOPTION.panels];
    for (const row of rows) {
      const source = SOURCES.find((each) => each.id === row.getAttribute('data-source'))!;
      const cells = within(row).getAllByRole('cell').map((cell) => cell.textContent);
      expect([source.id, cells[1]]).toEqual([source.id, String(both.filter((panel) => panel.source === source.id).length)]);
      expect(cells[0]).toBe(source.what);
      expect(cells[4]).toBe(source.adds);
    }
    const cells = (id: string) =>
      within(rows.find((row) => row.getAttribute('data-source') === id)!)
        .getAllByRole('cell')
        .map((cell) => cell.textContent);
    expect(cells('self').slice(2, 4)).toEqual(['952', '15 s']);
    expect(cells('counts').slice(2, 4)).toEqual(['58', '60 min']);
    expect(cells('browser').slice(2, 4)).toEqual(['5', 'each page view']);
    expect(cells('history').slice(2, 4)).toEqual(['none', 'never']);
  });

  it('still says what each source is when nothing could be counted', async () => {
    world.number_sources = { panel: 'number_sources', kind: 'table', status: 'unavailable', detail: 'The metrics database did not answer.' };
    world.watching_cost = { panel: 'watching_cost', kind: 'table', status: 'unavailable', detail: 'The metrics database did not answer.' };
    await open();
    await settle();
    const table = within(screen.getByTestId('monitor-panel-number_sources'));
    expect(table.getAllByRole('row')).toHaveLength(SOURCES.length + 1);
    const containers = within(table.getByRole('rowheader', { name: 'cgroup files' }).closest('tr')!).getAllByRole('cell');
    expect(containers[2]).toHaveTextContent('No reading');
    const tiles = within(screen.getByTestId('monitor-cost-figures'));
    expect(tiles.getAllByText('Unavailable')).toHaveLength(6);
    // The page still times itself.
    expect(tiles.getByText(/ of \d+ panels$/)).toBeInTheDocument();
  });

  it('says how many panels it drew once all of them were in view', async () => {
    await open();
    await settle();
    const tiles = within(screen.getByTestId('monitor-cost-figures'));
    const onPage = OPERATIONS.panels.length;
    expect(tiles.getByText(`${onPage} of ${onPage} panels`)).toBeInTheDocument();
    expect(tiles.getByText(/^drawn in (under )?[\d,.]+ ms, as each came into view$/)).toBeInTheDocument();
  });

  it('draws only the panels in view, and says how many', async () => {
    let report: (entries: { target: Element; isIntersecting: boolean }[]) => void = () => undefined;
    const watched: Element[] = [];
    (window as unknown as { IntersectionObserver: unknown }).IntersectionObserver = class {
      constructor(callback: typeof report) {
        report = callback;
      }
      observe(node: Element) {
        watched.push(node);
      }
      unobserve() {}
      disconnect() {}
    };
    await open();
    await settle();
    // Free workspaces by projects used has no place before its answer says that there is a limit.
    const onPage = OPERATIONS.panels.length - 1;
    const tiles = within(screen.getByTestId('monitor-cost-figures'));
    expect(tiles.getByText(`0 of ${onPage} panels`)).toBeInTheDocument();
    expect(tiles.getByText('none drawn yet')).toBeInTheDocument();
    expect(onPage).toBeGreaterThan(60);

    // The health strip comes into view. It draws from two other panels, which are asked for with it
    // and are not drawn: they are still out of view.
    const slot = (name: string) => watched.find((node) => node.getAttribute('data-panel') === name)!;
    act(() => report([{ target: slot('service_health'), isIntersecting: true }]));
    await settle();
    expect(asked().slice(3)).toEqual(['service_health', 'error_rate', 'latency_percentiles']);
    expect(screen.getByTestId('monitor-panel-service_health')).not.toHaveAttribute('data-state');
    expect(screen.getByTestId('monitor-panel-error_rate')).toHaveAttribute('data-state', 'loading');
    expect(screen.getByTestId('monitor-panel-latency_percentiles')).toHaveAttribute('data-state', 'loading');
    expect(tiles.getByText(`1 of ${onPage} panels`)).toBeInTheDocument();
    expect(tiles.getByText(/^drawn in (under )?[\d,.]+ ms; the rest wait off screen$/)).toBeInTheDocument();

    // Scrolled on: the next panel is drawn from the answer the page already holds, and the one that
    // left the screen stays drawn.
    act(() => report([{ target: slot('service_health'), isIntersecting: false }, { target: slot('error_rate'), isIntersecting: true }]));
    await settle();
    expect(screen.getByTestId('monitor-panel-error_rate')).not.toHaveAttribute('data-state');
    expect(screen.getByTestId('monitor-panel-service_health')).not.toHaveAttribute('data-state');
    expect(tiles.getByText(`2 of ${onPage} panels`)).toBeInTheDocument();
  });
});
