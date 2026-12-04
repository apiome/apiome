/**
 * The agreements dashboard — CAG-1.6 (#6980):
 * * the summary bar: active, expiring this month, violations — dashes when the counts fail;
 * * the three views as tabs with their counts; opening one reads that view from the BFF;
 * * the table: title (opening Terms), parties, the status badge by health, start and end dates
 *   with a countdown, the compliance score and the row's action;
 * * each view's empty state, a failed read with **Try again**, the 200-row note; axe.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `agreements-dashboard`,
 * `agreements-dashboard-expiring` and `agreements-dashboard-violations`.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import 'jest-axe/extend-expect';

jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: jest.fn(), push: jest.fn() }),
  usePathname: () => '/ade/dashboard/agreements',
}));
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...props }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

import { AgreementsDashboard } from '../src/app/components/ade/agreements';
import type { DashboardSummary } from '../lib/agreement-dashboard';
import type { Agreement, AgreementStatus, AgreementTerm } from '../lib/agreements';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };

const clause = (type: AgreementTerm['type'], metric: string, target: number): AgreementTerm => ({
  type,
  metric,
  target,
  window: 'monthly',
  breach_consequence: { type: 'notification' },
});
const TERMS = [
  clause('uptime', 'uptime_percent', 99.95),
  clause('latency', 'p95', 200),
  clause('error_rate', 'error_percent', 0.1),
  clause('rate_limit', 'requests_per_minute', 1000),
];

let serial = 0;
/** An agreement between a provider and a consumer. */
function agreement(
  title: string,
  consumer: string,
  status: AgreementStatus,
  extra: Partial<Agreement> = {},
): Agreement {
  serial += 1;
  return {
    id: `00000000-0000-4000-8000-${String(serial).padStart(12, '0')}`,
    title,
    status,
    parties: [
      { name: 'Acme', role: 'provider' },
      { name: consumer, role: 'consumer' },
    ],
    terms: TERMS,
    effective_start: '2026-01-01',
    effective_end: '2027-12-31',
    version: 3,
    open_breaches: 0,
    compliance_score: null,
    health: null,
    ...extra,
  };
}

const ORDERS = agreement('Orders API SLA', 'Globex', 'active', {
  compliance_score: 100,
  health: 'compliant',
});
const PAYMENTS = agreement('Payments API SLA', 'Initech', 'active', {
  effective_end: '2026-12-16',
  compliance_score: 100,
  health: 'warning',
});
const SEARCH = agreement('Search API SLA', 'Umbrella', 'violated', {
  effective_end: '2027-02-15',
  open_breaches: 2,
  compliance_score: 50,
  health: 'violated',
});
const BILLING = agreement('Billing API SLA', 'Hooli', 'active', {
  effective_end: '2026-12-31',
  open_breaches: 1,
  compliance_score: 75,
  health: 'violated',
});
const INVENTORY = agreement('Inventory API SLA', 'Stark', 'in_review', {
  effective_start: '2027-01-01',
});
const SHIPPING = agreement('Shipping API SLA', 'Wayne', 'draft', {
  effective_start: null,
  effective_end: null,
});
const LEGACY = agreement('Legacy Reports SLA', 'Wonka', 'expired', {
  effective_start: '2025-01-01',
  effective_end: '2026-11-30',
});

const ROWS: Record<string, Agreement[]> = {
  all: [ORDERS, PAYMENTS, SEARCH, BILLING, INVENTORY, SHIPPING, LEGACY],
  expiring: [PAYMENTS, SEARCH, BILLING],
  violations: [SEARCH, BILLING],
};
const SUMMARY: DashboardSummary = {
  total: 7,
  active: 3,
  expiring_this_month: 2,
  expiring_soon: 3,
  violations: 2,
  as_of: '2026-12-04',
};

type Answer = { status: number; body: unknown };
let urls: string[];
let list: (view: string) => Answer;
let summary: () => Answer;

beforeEach(() => {
  urls = [];
  list = (view) => ({
    status: 200,
    body: { success: true, items: ROWS[view], next_cursor: null },
  });
  summary = () => ({ status: 200, body: { success: true, ...SUMMARY } });
  global.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    urls.push(url);
    const answer = url.startsWith('/api/agreements/dashboard')
      ? summary()
      : list(new URL(url, 'http://app').searchParams.get('view') ?? 'all');
    return {
      ok: answer.status < 400,
      status: answer.status,
      json: async () => answer.body,
    } as Response;
  }) as unknown as typeof fetch;
});

/** Open a view by its tab (Radix selects on mouse down) and wait for its table. */
async function openView(id: 'all' | 'expiring' | 'violations') {
  const tab = screen.getByTestId(`agr-view-${id}`);
  fireEvent.mouseDown(tab, { button: 0, ctrlKey: false });
  await waitFor(() => expect(screen.getByTestId('agr-list')).toHaveAttribute('data-view', id));
  return screen.getByTestId('agr-list');
}

/** The cells of an agreement's row, by column. */
function cells(row: Agreement) {
  const [title, parties, status, start, end, score, action] = within(
    screen.getByTestId(`agr-row-${row.id}`),
  ).getAllByRole('cell');
  return { title, parties, status, start, end, score, action };
}

describe('the summary bar', () => {
  it('shows active, expiring this month and violations', async () => {
    render(<AgreementsDashboard />);
    await screen.findByTestId('agr-list');
    const bar = screen.getByRole('group', { name: 'Agreement summary' });
    await waitFor(() => expect(within(bar).getByTestId('agr-stat-active')).toHaveTextContent('3'));
    expect(screen.getByTestId('agr-stat-active')).toHaveTextContent('Active');
    expect(screen.getByTestId('agr-stat-expiring')).toHaveTextContent('Expiring this month2');
    expect(screen.getByTestId('agr-stat-violations')).toHaveTextContent('Violations2');
  });

  it('shows dashes and no tab counts when the counts cannot be read; the list still works', async () => {
    summary = () => ({
      status: 503,
      body: { success: false, error: 'Agreements are unavailable.' },
    });
    render(<AgreementsDashboard />);
    expect(await screen.findByTestId('agr-list')).toBeInTheDocument();
    expect(screen.getByTestId('agr-stat-active')).toHaveTextContent('Active—');
    expect(screen.getByTestId('agr-view-all')).toHaveTextContent(/^All agreements$/);
    // Without the day the counts were taken on, no countdown is guessed.
    expect(cells(PAYMENTS).end).toHaveTextContent(/^Dec 16, 2026$/);
  });
});

describe('the views', () => {
  it('are three tabs with their counts, All agreements first', async () => {
    render(<AgreementsDashboard />);
    await screen.findByTestId('agr-list');
    const tabs = within(screen.getByRole('tablist', { name: 'Agreement views' })).getAllByRole(
      'tab',
    );
    await waitFor(() => expect(tabs[0]).toHaveTextContent('All agreements7'));
    expect(tabs.map((tab) => tab.textContent)).toEqual([
      'All agreements7',
      'Expiring soon3',
      'Violations2',
    ]);
    expect(tabs[0]).toHaveAttribute('aria-selected', 'true');
    expect(urls).toEqual(
      expect.arrayContaining(['/api/agreements/dashboard', '/api/agreements?limit=200']),
    );
    expect(urls).toHaveLength(2);
  });

  it('reads a view when its tab is opened', async () => {
    render(<AgreementsDashboard />);
    await screen.findByTestId('agr-list');

    const expiring = await openView('expiring');
    expect(urls).toContain('/api/agreements?limit=200&view=expiring');
    expect(within(expiring).getAllByRole('row')).toHaveLength(4);
    expect(expiring).toHaveAccessibleName('Agreements ending within 90 days');
    expect(screen.queryByTestId(`agr-row-${ORDERS.id}`)).not.toBeInTheDocument();

    const violations = await openView('violations');
    expect(urls).toContain('/api/agreements?limit=200&view=violations');
    expect(within(violations).getAllByRole('row')).toHaveLength(3);
    expect(violations).toHaveAccessibleName('Agreements with an open breach');

    // Going back reads the view again, so its rows are current.
    await openView('all');
    expect(urls.filter((url) => url === '/api/agreements?limit=200')).toHaveLength(2);
  });

  it('says so when a view is empty, and offers templates only for an empty workspace', async () => {
    list = () => ({ status: 200, body: { success: true, items: [], next_cursor: null } });
    render(<AgreementsDashboard />);
    const empty = await screen.findByTestId('agr-list-empty');
    expect(empty).toHaveTextContent('No agreements yet');
    expect(empty).toHaveTextContent('Start one from a template, or create one with the REST API.');
    expect(within(empty).getByRole('link', { name: /Browse templates/ })).toHaveAttribute(
      'href',
      '/ade/dashboard/agreements/templates',
    );

    fireEvent.mouseDown(screen.getByTestId('agr-view-expiring'), { button: 0 });
    await waitFor(() =>
      expect(screen.getByTestId('agr-list-empty')).toHaveTextContent('Nothing is expiring soon'),
    );
    expect(screen.queryByRole('link', { name: /Browse templates/ })).not.toBeInTheDocument();

    fireEvent.mouseDown(screen.getByTestId('agr-view-violations'), { button: 0 });
    await waitFor(() =>
      expect(screen.getByTestId('agr-list-empty')).toHaveTextContent('No violations'),
    );
  });

  it('shows a failed read with Try again', async () => {
    list = () => ({ status: 503, body: { success: false, error: 'Agreements are unavailable.' } });
    render(<AgreementsDashboard />);
    expect(await screen.findByText('Agreements are unavailable.')).toBeInTheDocument();
    list = (view) => ({
      status: 200,
      body: { success: true, items: ROWS[view], next_cursor: null },
    });
    fireEvent.click(screen.getByRole('button', { name: /Try again/ }));
    expect(await screen.findByTestId('agr-list')).toBeInTheDocument();
    expect(urls.filter((url) => url === '/api/agreements/dashboard')).toHaveLength(2);
  });

  it('says when a view holds more than it shows', async () => {
    list = (view) => ({
      status: 200,
      body: { success: true, items: ROWS[view], next_cursor: 'abc' },
    });
    render(<AgreementsDashboard />);
    expect(await screen.findByTestId('agr-list-more')).toHaveTextContent(
      'Showing the newest 200 agreements of this view.',
    );
  });
});

describe('the table', () => {
  it('has a column for the title, parties, status, dates, compliance and actions', async () => {
    render(<AgreementsDashboard />);
    const table = await screen.findByTestId('agr-list');
    expect(table).toHaveAccessibleName('Agreements in this workspace');
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((th) => th.textContent),
    ).toEqual(['Agreement', 'Parties', 'Status', 'Start', 'End', 'Compliance', 'Actions']);
    expect(within(table).getAllByRole('row')).toHaveLength(8);
  });

  it('draws the status badge by health: green, yellow, red, gray', async () => {
    render(<AgreementsDashboard />);
    await screen.findByTestId('agr-list');
    const badge = (row: Agreement) => cells(row).status.querySelector('[data-status]');
    expect(badge(ORDERS)).toHaveTextContent('Active');
    expect(badge(ORDERS)).toHaveAttribute('data-status', 'active');
    expect(badge(PAYMENTS)).toHaveTextContent('Expiring soon');
    expect(badge(PAYMENTS)).toHaveAttribute('data-status', 'needs_attention');
    expect(badge(SEARCH)).toHaveTextContent('Violated');
    expect(badge(SEARCH)).toHaveAttribute('data-status', 'failed');
    // A breach the engine has not acted on yet already reads as a violation.
    expect(badge(BILLING)).toHaveTextContent('Violated');
    expect(badge(INVENTORY)).toHaveTextContent('In review');
    expect(badge(SHIPPING)).toHaveAttribute('data-status', 'draft');
    expect(badge(LEGACY)).toHaveTextContent('Expired');
    expect(badge(LEGACY)).toHaveAttribute('data-status', 'paused');

    expect(cells(SEARCH).status).toHaveTextContent('2 open breaches');
    expect(cells(BILLING).status).toHaveTextContent('1 open breach');
    expect(cells(ORDERS).status).not.toHaveTextContent('breach');
  });

  it('shows the parties and dates, with a countdown for an end that is near', async () => {
    render(<AgreementsDashboard />);
    await screen.findByTestId('agr-list');
    await waitFor(() => expect(cells(PAYMENTS).end).toHaveTextContent('In 12 days'));
    expect(cells(ORDERS).parties).toHaveTextContent('Acme ↔ Globex');
    expect(cells(ORDERS).start).toHaveTextContent('Jan 1, 2026');
    expect(cells(ORDERS).end).toHaveTextContent(/^Dec 31, 2027$/);
    expect(cells(PAYMENTS).end).toHaveTextContent('Dec 16, 2026In 12 days');
    expect(cells(BILLING).end).toHaveTextContent('Dec 31, 2026In 27 days');
    expect(cells(SHIPPING).start).toHaveTextContent('—');
    expect(cells(SHIPPING).end).toHaveTextContent(/^—$/);
    // An agreement that is no longer in effect has no countdown.
    expect(cells(LEGACY).end).toHaveTextContent(/^Nov 30, 2026$/);
  });

  it('meters the compliance score and says why there is none', async () => {
    render(<AgreementsDashboard />);
    await screen.findByTestId('agr-list');
    const meter = (row: Agreement) => within(cells(row).score).getByRole('meter');
    expect(meter(ORDERS)).toHaveAccessibleName('Compliance of Orders API SLA');
    expect(meter(ORDERS)).toHaveAttribute('aria-valuenow', '100');
    expect(meter(ORDERS)).toHaveAttribute('aria-valuetext', '100%: no open breach in 4 clauses');
    expect(cells(ORDERS).score).toHaveTextContent('100%');
    expect(meter(SEARCH)).toHaveAttribute(
      'aria-valuetext',
      '50%: 2 of 4 clauses have an open breach',
    );
    expect(meter(BILLING)).toHaveAttribute('aria-valuenow', '75');
    expect(within(cells(SHIPPING).score).queryByRole('meter')).not.toBeInTheDocument();
    expect(cells(SHIPPING).score).toHaveTextContent('Scored once the agreement is in effect');
  });

  it('links each row to its detail: the title to Terms, the action by status', async () => {
    render(<AgreementsDashboard />);
    await screen.findByTestId('agr-list');
    const base = '/ade/dashboard/agreements';
    expect(
      within(cells(ORDERS).title).getByRole('link', { name: 'Orders API SLA' }),
    ).toHaveAttribute('href', `${base}/${ORDERS.id}/terms`);
    expect(screen.getByRole('link', { name: 'View: Orders API SLA' })).toHaveAttribute(
      'href',
      `${base}/${ORDERS.id}/preview`,
    );
    expect(screen.getByRole('link', { name: 'Negotiate: Inventory API SLA' })).toHaveAttribute(
      'href',
      `${base}/${INVENTORY.id}/negotiate`,
    );
    expect(screen.getByRole('link', { name: 'Edit terms: Shipping API SLA' })).toHaveAttribute(
      'href',
      `${base}/${SHIPPING.id}/terms`,
    );
    expect(screen.getByTestId('agr-open-templates')).toHaveAttribute('href', `${base}/templates`);
  });
});

describe('accessibility and the docs fixtures', () => {
  it.each([
    ['all', 'agreements-dashboard'],
    ['expiring', 'agreements-dashboard-expiring'],
    ['violations', 'agreements-dashboard-violations'],
  ] as const)('the %s view has no axe violations', async (view, fixture) => {
    const { container } = render(<AgreementsDashboard />);
    await screen.findByTestId('agr-list');
    await waitFor(() => expect(screen.getByTestId('agr-stat-active')).toHaveTextContent('3'));
    if (view !== 'all') await openView(view);
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture(fixture, liveMarkup(container.firstElementChild!));
  });
});
