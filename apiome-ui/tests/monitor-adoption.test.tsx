/**
 * The Adoption dashboard, rendered (OPS-1.25, #8200): `src/app/monitor/adoption`, and the switch
 * both dashboards carry.
 *
 * `tests/monitor-adoption-model.test.ts` pins the arithmetic. This suite pins what the page does,
 * through the DOM and a stand-in for `GET /api/monitor/batch`:
 *
 *   - the switch: Operations and Adoption, the open one marked, **each with its own range**;
 *   - **a copied address opens the same dashboard and range**; Adoption opens on 30 days;
 *   - seven key figures, and the four sections with their panels in the design’s order;
 *   - the page states what active means and how many workspaces are left out;
 *   - **every percentage shows its count**, and a group that is too small says "Too few to say";
 *   - **with under four weeks of counts the 4-week figure says so and shows no number**;
 *   - the cost to run is on the page only where a hosting bill is set;
 *   - **no workspace, project or person is named**, whatever else an answer holds;
 *   - while PostgreSQL does not answer the counts wait, and the range stays.
 *
 * The page is captured for the docs (`apiome-docs/screens.json`, the `monitor-adoption` screens)
 * from the markup the last test here writes. jsdom has no layout, so that test gives each plot the
 * width its slot has in a 1440 px window.
 */
import React from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { jest } from '@jest/globals';

const mockRefresh = jest.fn();
jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: jest.fn(), refresh: mockRefresh, replace: jest.fn(), back: jest.fn(), prefetch: jest.fn() }),
  usePathname: () => '/monitor/adoption',
  useSearchParams: () => new URLSearchParams(),
}));

import AdoptionDashboard from '../src/app/monitor/adoption/AdoptionDashboard';
import MonitorAdoptionPage from '../src/app/monitor/adoption/page';
import OperationsDashboard from '../src/app/monitor/operations/OperationsDashboard';
import type { PanelAnswer } from '../src/app/monitor/operations/operationsModel';
import { ANSWERS_END, askedPanels, jsonAnswer, stopPostgres } from './helpers/monitor-answers';
import { ADOPTION_COUNTED_PANELS, adoptionAnswers, withoutHostingBill } from './helpers/adoption-answers';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const originalFetch = global.fetch;
/** What the stand-in answers each panel with; a test changes it to change the world. */
let world: Record<string, PanelAnswer>;
/** Every request made, as its address. */
let requests: string[];

/** Answer a batch request from `world`. */
function batch(url: string): Response {
  const panels = askedPanels(url).map(
    (name) => world[name] ?? { panel: name, kind: 'unknown', status: 'unavailable', detail: 'There is no panel of this name.' },
  );
  return jsonAnswer(200, JSON.parse(JSON.stringify({ panels })));
}

/** The time range a panel was last asked for with. */
function askedWith(panel: string): string | null {
  const request = [...requests].reverse().find((url) => askedPanels(url).includes(panel));
  return request ? new URL(request, 'http://localhost').searchParams.get('range') : null;
}

/** Let pending answers arrive. */
const settle = () =>
  act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });

/** Render a dashboard at an address and let its answers arrive. */
async function open(page: React.ReactElement, address: string): Promise<void> {
  window.history.replaceState(null, '', address);
  render(page);
  await settle();
  await settle();
}

const openAdoption = (search = '') => open(<AdoptionDashboard timeZone="UTC" />, `/monitor/adoption${search}`);

/** The switch's link to a dashboard. */
const switchTo = (name: string) => within(screen.getByTestId('monitor-dashboards')).getByRole('link', { name });

beforeEach(() => {
  jest.useFakeTimers({ now: ANSWERS_END });
  mockRefresh.mockClear();
  window.sessionStorage.clear();
  world = adoptionAnswers();
  requests = [];
  global.fetch = jest.fn<typeof fetch>(async (input) => {
    requests.push(String(input));
    return batch(String(input));
  }) as unknown as typeof fetch;
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' });
});

afterEach(() => {
  jest.useRealTimers();
  global.fetch = originalFetch;
  window.history.replaceState(null, '', '/');
});

describe('the switch', () => {
  it('is on both dashboards, with the open one marked', async () => {
    await openAdoption();
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Apiome adoption');
    expect(screen.getByTestId('monitor-site')).toHaveAttribute('data-dashboard', 'adoption');
    expect(switchTo('Adoption')).toHaveAttribute('aria-current', 'page');
    expect(switchTo('Operations')).not.toHaveAttribute('aria-current');
    expect(switchTo('Operations')).toHaveAttribute('href', '/monitor');
  });

  it('goes from Operations to Adoption at its own address', async () => {
    await open(<OperationsDashboard timeZone="UTC" />, '/monitor');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Apiome operations');
    expect(switchTo('Operations')).toHaveAttribute('aria-current', 'page');
    expect(switchTo('Adoption')).toHaveAttribute('href', '/monitor/adoption');
    // It is the first thing in the bar, before the ranges.
    const bar = screen.getByRole('navigation', { name: 'Dashboard controls' });
    expect(bar.firstElementChild).toBe(screen.getByTestId('monitor-dashboards'));
  });

  it('keeps each dashboard’s own range: the link back opens the view it was left with', async () => {
    await openAdoption();
    fireEvent.click(screen.getByRole('button', { name: '7d' }));
    await settle();
    expect(window.location.search).toBe('?range=7d');
    // Operations, opened in the same tab, is on its own range and links back to Adoption's.
    document.body.innerHTML = '';
    await open(<OperationsDashboard timeZone="UTC" />, '/monitor');
    expect(screen.getByRole('button', { name: '6h' })).toHaveAttribute('aria-pressed', 'true');
    expect(switchTo('Adoption')).toHaveAttribute('href', '/monitor/adoption?range=7d');
    expect(switchTo('Operations')).toHaveAttribute('href', '/monitor');
  });
});

describe('the address', () => {
  it('opens on 30 days, and asks for the charts over them', async () => {
    await openAdoption();
    expect(screen.getByRole('button', { name: '30d' })).toHaveAttribute('aria-pressed', 'true');
    expect(window.location.search).toBe('');
    expect(askedWith('workspaces_by_last_active')).toBe('30d');
  });

  it('opens the range a copied address holds, and follows the range chosen', async () => {
    await openAdoption('?range=7d&compare=1');
    expect(screen.getByRole('button', { name: '7d' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByRole('button', { name: 'Compare with previous period' })).toHaveAttribute('aria-pressed', 'true');
    expect(askedWith('workspaces_by_last_active')).toBe('7d');
    // The last count is the same in every view.
    expect(askedWith('adoption_figures')).toBe('30d');
    fireEvent.click(screen.getByRole('button', { name: '24h' }));
    await settle();
    expect(window.location.pathname + window.location.search).toBe('/monitor/adoption?range=24h&compare=1');
  });

  it('is the page at /monitor/adoption', async () => {
    await open(<MonitorAdoptionPage />, '/monitor/adoption');
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Apiome adoption');
  });
});

describe('the page', () => {
  it('shows seven key figures, each with what it is of', async () => {
    await openAdoption();
    const tiles = within(screen.getByTestId('monitor-key-figures'));
    expect(tiles.getAllByRole('term').map((term) => term.textContent)).toEqual([
      'Workspaces',
      'Active this week',
      'Still active after 4 weeks',
      'Versions per project',
      'Questions over MCP',
      'On a paid plan',
      'Time on target, 90 days',
    ]);
    expect(tiles.getByText('258')).toBeInTheDocument();
    expect(tiles.getByText('59% of all workspaces')).toBeInTheDocument();
    // The percentage, and the two counts behind it.
    expect(tiles.getByText('41%')).toBeInTheDocument();
    expect(tiles.getByText('16 of the 39 workspaces that first imported 4 weeks ago')).toBeInTheDocument();
    expect(tiles.getByText('23 a week')).toBeInTheDocument();
    expect(tiles.getByText('99.89%')).toBeInTheDocument();
    expect(tiles.getByText('3 incidents')).toBeInTheDocument();
  });

  it('states what active means, and how many workspaces are left out', async () => {
    await openAdoption();
    expect(within(screen.getByTestId('monitor-retention')).getByRole('heading', { level: 2 })).toHaveTextContent(
      'Active means: did something on at least two different days that week, in the app, over MCP or with an API key',
    );
    expect(screen.getByTestId('monitor-adoption-counted')).toHaveTextContent(
      'Counted 23 min ago, at 11:37. 2 workspaces are left out of every count.',
    );
  });

  it('draws the four sections and their panels in the design’s order', async () => {
    await openAdoption();
    const headings = (section: string) =>
      within(screen.getByTestId(`monitor-${section}`))
        .getAllByRole('heading', { level: 3 })
        .map((heading) => heading.textContent);
    expect(headings('retention')).toEqual([
      'Still active, by weeks since a first import',
      'Still active after a first import',
      'Workspaces, by when they were last active',
      'Workspaces gained and gone quiet, per week',
    ]);
    expect(headings('depth')).toEqual([
      'Versions imported per week',
      'Versions per project',
      'What active workspaces did in a week',
      'Questions over MCP in a week, per workspace that asks',
    ]);
    expect(headings('growth')).toEqual([
      'Projects in the library, by format',
      'Sign-ups per week',
      'Quality score across all projects',
      'From sign-up to first value, median',
      'From sign-up to first value, last 30 days',
      'Free workspaces, by projects used of 5',
    ]);
    expect(headings('system')).toEqual([
      'On target, day by day',
      'Deploys per week',
      'Response time people feel',
      'Cost to run, per active workspace a month',
    ]);
    // The track record's figures stand over the system behind it.
    expect(within(screen.getByTestId('monitor-system')).getByTestId('monitor-record-figures')).toBeInTheDocument();
    // A button jumps to each section.
    const jump = within(screen.getByRole('group', { name: 'Go to section' }));
    expect(jump.getAllByRole('button').map((button) => button.textContent)).toEqual([
      'Retention',
      'Depth of use',
      'Growth',
      'The system behind it',
    ]);
  });

  it('shows every share of the retention table with the number of workspaces it is', async () => {
    await openAdoption();
    const table = within(screen.getByTestId('monitor-panel-retention_by_first_import'));
    expect(table.getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
      'First import in the week of',
      'Workspaces',
      ...Array.from({ length: 8 }, (_, week) => `Week ${week}`),
    ]);
    const row = table.getByRole('row', { name: /^19 Nov/ });
    const cells = within(row).getAllByRole('cell');
    expect(cells[0]).toHaveTextContent('39');
    expect(cells[5]).toHaveTextContent('41%, 16 of 39 workspaces');
    // Nothing after the weeks that have come.
    expect(cells.slice(6).map((cell) => cell.textContent)).toEqual(['', '', '']);
    for (const cell of table.getAllByRole('cell')) {
      if (cell.textContent?.includes('%')) expect(cell.textContent).toMatch(/%, \d+ of \d+ workspaces$/);
    }
    expect(table.getByText(/Counted 23 min ago/)).toBeInTheDocument();
  });

  it('says too few to say for a week whose workspaces are too few, without a number', async () => {
    const week = world.retention_by_first_import.rows![2];
    world.retention_by_first_import.rows![2] = { id: week.id, too_few: true, cells: { week_of: week.cells.week_of, workspaces: null } };
    await openAdoption();
    const row = within(screen.getByTestId('monitor-panel-retention_by_first_import')).getByRole('row', { name: /^12 Nov/ });
    expect(row).toHaveAttribute('data-held', 'true');
    expect(within(row).getAllByRole('cell').map((cell) => cell.textContent)).toEqual(['Too few to say']);
  });

  it('names the counts behind the retention lines, and a line that is too few', async () => {
    await openAdoption();
    const retention = within(screen.getByTestId('monitor-panel-retention_after_first_import'));
    expect(retention.getByText('4 weeks later: 16 of 39')).toBeInTheDocument();
    const gained = within(screen.getByTestId('monitor-panel-workspaces_gained_and_quiet'));
    expect(gained.getByText('Came back (too few to say)')).toBeInTheDocument();
  });

  it('shows what active workspaces did, each share with its count', async () => {
    await openAdoption();
    const did = within(screen.getByTestId('monitor-panel-active_workspaces_did'));
    expect(did.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'Imported a version84% · 127',
      'Looked at a quality score71% · 107',
      'Browsed the library63% · 95',
      'Asked a question over MCP38% · 57',
      'Exported29% · 44',
      'Ran a mock17% · 26',
      'Ran a contract test9% · 14',
    ]);
    expect(did.getByRole('status')).toHaveTextContent('Share of the 151 workspaces active this week, and how many that is.');
  });

  it('with under four weeks of counts the 4-week figure says so and shows no number', async () => {
    const row = world.adoption_figures.rows!.find((each) => each.id === 'retained_4_weeks')!;
    row.cells = { figure: row.cells.figure, value: null, note: 'under four weeks of counts so far', without: 'history' };
    await openAdoption();
    const tile = screen.getByTestId('monitor-key-figures').querySelector('[data-figure="retained_4_weeks"]')!;
    expect(tile).toHaveTextContent('Still active after 4 weeksNot yetunder four weeks of counts so far');
    expect(tile.textContent).not.toMatch(/\d\s*%/);
  });

  it('shows the cost to run only where a hosting bill is set', async () => {
    await openAdoption();
    const cost = within(screen.getByTestId('monitor-panel-cost_per_active_workspace'));
    expect(cost.getByRole('heading', { level: 3 })).toHaveTextContent('Cost to run, per active workspace a month');
    expect(cost.getByText(/Counted 23 min ago/)).toBeInTheDocument();
    document.body.innerHTML = '';
    withoutHostingBill(world);
    await openAdoption();
    expect(screen.queryByTestId('monitor-panel-cost_per_active_workspace')).not.toBeInTheDocument();
    expect(document.querySelector('[data-panel="cost_per_active_workspace"]')).toBeNull();
    // Its neighbour is there, and asked for it.
    expect(screen.getByTestId('monitor-panel-latency_percentiles')).toBeInTheDocument();
    expect(requests.flatMap(askedPanels)).toContain('cost_per_active_workspace');
  });

  it('shows no zero while nothing has been counted: it says so', async () => {
    for (const name of ADOPTION_COUNTED_PANELS) {
      world[name] = { panel: name, kind: world[name].kind, status: 'no_data', series: world[name].series?.map((each) => ({ ...each, values: [] })), rows: [] };
    }
    await openAdoption();
    const tiles = within(screen.getByTestId('monitor-key-figures'));
    expect(tiles.getAllByText('No count')).toHaveLength(6);
    expect(screen.getByTestId('monitor-adoption-counted')).toHaveTextContent('Nothing has been counted yet.');
    expect(screen.getByTestId('monitor-panel-retention_by_first_import')).toHaveAttribute('data-state', 'no-data');
    expect(screen.getByTestId('monitor-panel-active_workspaces_did')).toHaveTextContent('Nothing has been counted yet.');
  });

  it('names no workspace, project or person, whatever else an answer holds', async () => {
    // Fields the page has no use for: it must not print them.
    const secret = 'Acme Corp';
    for (const name of ['retention_by_first_import', 'active_workspaces_did', 'adoption_figures']) {
      world[name].rows!.forEach((row) => Object.assign(row.cells, { workspace: secret, project: 'orders-api', person: 'ada@example.com' }));
    }
    await openAdoption();
    const text = document.body.textContent ?? '';
    expect(text).not.toContain(secret);
    expect(text).not.toContain('orders-api');
    expect(text).not.toContain('ada@example.com');
    expect(document.body.innerHTML).not.toContain(secret);
  });

  it('changes nothing but the address and the session: it has no form control', async () => {
    await openAdoption();
    expect(document.querySelectorAll('form, input, textarea, select')).toHaveLength(0);
    expect((global.fetch as jest.Mock).mock.calls.every(([, init]) => !(init as RequestInit | undefined)?.method)).toBe(true);
  });
});

describe('PostgreSQL unreachable', () => {
  it('says so, lets the counts wait, and keeps the range', async () => {
    stopPostgres(world, ANSWERS_END - 12 * 60_000);
    await openAdoption();
    expect(screen.getByTestId('monitor-postgres-down')).toHaveTextContent('Database unreachable since 11:48.');
    expect(screen.getByTestId('monitor-postgres-down')).toHaveTextContent('the counts and the track record wait for it');
    // Adoption's numbers move by the week: the 30 days stay.
    expect(screen.getByRole('button', { name: '30d' })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('monitor-adoption-waiting')).toHaveTextContent('The last count was made at 11:37.');
    expect(screen.queryByTestId('monitor-key-figures')).not.toBeInTheDocument();
    expect(screen.getByTestId('monitor-panel-retention_by_first_import')).toHaveAttribute('data-state', 'waiting');
    // What the metrics database answers is still drawn.
    expect(screen.getByTestId('monitor-panel-latency_percentiles').querySelector('svg')).not.toBeNull();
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

  it('fixture: the dashboard over 30 days', async () => {
    world = adoptionAnswers('smooth');
    await openAdoption();
    expect(screen.getByTestId('monitor-panel-workspaces_by_last_active').querySelector('svg')).toHaveAttribute('width', '673');
    expect(screen.getByTestId('monitor-adoption-counted')).toHaveTextContent('Counted 23 min ago, at 11:37.');
    writeA11yFixture('monitor-adoption', liveMarkup(document.body.firstElementChild as Element));
  });
});
