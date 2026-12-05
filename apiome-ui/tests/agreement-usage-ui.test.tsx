/**
 * The Usage tab — CAG-2.4 (#6984), Data Usage Monitoring:
 * * the tab row with Usage current; the summary (compliance, today, open usage breaches); the
 *   deviations; one card per shared class with a bar chart against the dashed daily limit;
 * * the range switch asks REST for 7 / 30 / 90 days; the type switch charts another access type;
 * * the access log lists events and its filters ask REST for a type and a party; **Load more** pages;
 * * the retention form saves the archive days and refuses a bad number;
 * * an agreement that shares nothing points to the Data sharing tab; axe.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixture `agreement-usage`.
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

import { AgreementFrame, UsageMonitor } from '../src/app/components/ade/agreements';
import type {
  UsageCompliance,
  UsageDay,
  UsageEvent,
  UsageSettings,
  UsageSummary,
} from '../lib/agreement-usage';
import type { Agreement } from '../lib/agreements';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const ID = '00000000-0000-4000-8000-000000000001';
const CUSTOMER_ID = 'c5000000-0000-4000-8000-000000000001';
const ORDER_ID = 'c5000000-0000-4000-8000-000000000002';
const TODAY = '2026-12-04';

const AGREEMENT: Agreement = {
  id: ID,
  title: 'Acme ↔ Globex Customer Data',
  status: 'violated',
  parties: [
    { name: 'Acme', role: 'provider' },
    { name: 'Globex', role: 'consumer' },
  ],
  terms: [],
  version: 6,
};

/** 30 days of reads climbing towards (and past) 4,000 a day, a few exports. */
function customerSeries(): UsageDay[] {
  return Array.from({ length: 30 }, (_, index) => {
    const day = new Date(Date.UTC(2026, 10, 5 + index)).toISOString().slice(0, 10);
    const read = Math.round(900 + index * 110 + (index % 3) * 60);
    return { day, read, write: 0, export: index % 7 === 0 ? 2 : 0 };
  });
}

const SERIES = customerSeries();
const zero = { read: 0, write: 0, export: 0 };
const total = (kind: 'read' | 'write' | 'export') => SERIES.reduce((sum, d) => sum + d[kind], 0);
const peak = (kind: 'read' | 'write' | 'export') => Math.max(...SERIES.map((d) => d[kind]));

const SUMMARY: UsageSummary = {
  agreement_id: ID,
  agreement_status: 'violated',
  accepts_usage: true,
  from: '2026-11-05',
  to: TODAY,
  as_of: TODAY,
  status: 'red',
  thresholds: { warning_percent: 80, exceeded_percent: 100 },
  totals: { read: total('read') + 3400, write: 1200, export: total('export') },
  classes: [
    {
      class_schema_id: CUSTOMER_ID,
      project_slug: 'crm',
      version_label: '2.1.0',
      class_name: 'Customer',
      access_level: 'read',
      permitted_types: ['read', 'export'],
      usage_limits: { reads_per_day: 4000, writes_per_day: null, exports_per_day: 5 },
      limits: { read: 4000, write: 0, export: 5 },
      series: SERIES,
      totals: { read: total('read'), write: 0, export: total('export') },
      peaks: { read: peak('read'), write: 0, export: peak('export') },
      levels: { read: 'red', write: 'green', export: 'green' },
      status: 'red',
    },
    {
      class_schema_id: ORDER_ID,
      project_slug: 'crm',
      version_label: '2.1.0',
      class_name: 'Order',
      access_level: 'write',
      permitted_types: ['read', 'write'],
      usage_limits: { reads_per_day: null, writes_per_day: 500, exports_per_day: null },
      limits: { read: null, write: 500, export: 0 },
      series: SERIES.map((d) => ({ ...d, read: 110, write: 40, export: 0 })),
      totals: { ...zero, read: 3400, write: 1200 },
      peaks: { ...zero, read: 110, write: 40 },
      levels: { read: 'green', write: 'green', export: 'green' },
      status: 'green',
    },
  ],
  parties: ['Globex', 'Globex Analytics'],
};

const COMPLIANCE: UsageCompliance = {
  agreement_id: ID,
  agreement_status: 'violated',
  from: '2026-11-05',
  to: TODAY,
  as_of: TODAY,
  status: 'red',
  today_status: 'red',
  thresholds: { warning_percent: 80, exceeded_percent: 100 },
  counts: { yellow: 2, red: 2 },
  open_usage_breaches: 1,
  deviations: [
    {
      day: TODAY,
      class_schema_id: CUSTOMER_ID,
      class_name: 'Customer',
      access_type: 'read',
      used: SERIES[29].read,
      limit: 4000,
      percent: Math.floor((SERIES[29].read * 100) / 4000),
      permitted: true,
      level: 'red',
    },
    {
      day: '2026-12-03',
      class_schema_id: CUSTOMER_ID,
      class_name: 'Customer',
      access_type: 'read',
      used: SERIES[28].read,
      limit: 4000,
      percent: Math.floor((SERIES[28].read * 100) / 4000),
      permitted: true,
      level: 'red',
    },
    {
      day: '2026-12-02',
      class_schema_id: CUSTOMER_ID,
      class_name: 'Customer',
      access_type: 'read',
      used: 3820,
      limit: 4000,
      percent: 95,
      permitted: true,
      level: 'yellow',
    },
    {
      day: '2026-11-30',
      class_schema_id: CUSTOMER_ID,
      class_name: 'Customer',
      access_type: 'read',
      used: 3600,
      limit: 4000,
      percent: 90,
      permitted: true,
      level: 'yellow',
    },
  ],
  truncated: false,
};

function event(n: number, extra: Partial<UsageEvent> = {}): UsageEvent {
  return {
    id: `e0000000-0000-4000-8000-${String(n).padStart(12, '0')}`,
    class_schema_id: CUSTOMER_ID,
    class_name: 'Customer',
    access_type: 'read',
    party: 'Globex',
    quantity: 250,
    detail: 'GET /customers',
    external_id: null,
    occurred_at: `2026-12-04T${String(14 - n).padStart(2, '0')}:05:00Z`,
    reported_by: 'gateway-prod key',
    reported_at: '2026-12-04T14:06:00Z',
    ...extra,
  };
}

const EVENTS: UsageEvent[] = [
  event(1),
  event(2, { party: 'Globex Analytics', quantity: 1200, detail: 'POST /customers:search' }),
  event(3, { access_type: 'export', quantity: 2, detail: 'export job nightly-crm' }),
  event(4, {
    class_schema_id: ORDER_ID,
    class_name: 'Order',
    access_type: 'write',
    quantity: 40,
    detail: 'PATCH /orders/{id}',
  }),
];

type Call = { method: string; url: string; body: Record<string, unknown> | null };
let calls: Call[];
let summary: UsageSummary;
let settings: UsageSettings;

beforeAll(() => {
  Element.prototype.scrollIntoView = jest.fn();
  Element.prototype.hasPointerCapture = jest.fn(() => false);
  Element.prototype.releasePointerCapture = jest.fn();
});

beforeEach(() => {
  calls = [];
  summary = SUMMARY;
  settings = {
    agreement_id: ID,
    archive_days: 365,
    is_default: true,
    ended_on: null,
    retained_until: null,
  };
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const method = (init?.method ?? 'GET').toUpperCase();
    const url = String(input);
    const body =
      typeof init?.body === 'string' ? (JSON.parse(init.body) as Record<string, unknown>) : null;
    calls.push({ method, url, body });
    const path = url.split('?')[0];
    const query = new URL(url, 'http://x').searchParams;
    let answer: { status: number; body: unknown };
    if (path.endsWith('/usage/settings') && method === 'PUT') {
      settings = { ...settings, archive_days: Number(body?.archive_days), is_default: false };
      answer = { status: 200, body: { success: true, ...settings } };
    } else if (path.endsWith('/usage/settings'))
      answer = { status: 200, body: { success: true, ...settings } };
    else if (path.endsWith('/usage/compliance'))
      answer = { status: 200, body: { success: true, ...COMPLIANCE } };
    else if (path.endsWith('/usage/logs')) {
      const type = query.get('access_type');
      const party = query.get('party');
      const items = EVENTS.filter(
        (row) => (!type || row.access_type === type) && (!party || row.party === party),
      );
      const cursor = query.get('cursor');
      answer = {
        status: 200,
        body: cursor
          ? {
              success: true,
              items: [event(9, { party: 'Globex', quantity: 7 })],
              next_cursor: null,
            }
          : { success: true, items, next_cursor: type || party ? null : 'page-2' },
      };
    } else if (path.endsWith('/usage'))
      answer = { status: 200, body: { success: true, ...summary } };
    else answer = { status: 200, body: { success: true, ...AGREEMENT } };
    return {
      ok: answer.status < 400,
      status: answer.status,
      json: async () => answer.body,
    } as Response;
  }) as unknown as typeof fetch;
});

/** Render the Usage tab and wait for its log. */
async function openTab() {
  const view = render(
    <AgreementFrame id={ID} tab="usage">
      {(api) => <UsageMonitor {...api} />}
    </AgreementFrame>,
  );
  await screen.findByTestId('agr-usage-log');
  return view;
}

describe('the Usage tab', () => {
  it('shows the compliance, the deviations, the charts and the access log', async () => {
    const { container } = await openTab();
    const tabs = screen.getByRole('navigation', { name: 'Agreement' });
    expect(within(tabs).getByRole('link', { name: /Usage/ })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(within(tabs).getByRole('link', { name: /Usage/ })).toHaveAttribute(
      'href',
      `/ade/dashboard/agreements/${ID}/usage`,
    );

    expect(screen.getByTestId('agr-usage-status')).toHaveTextContent('Limit exceeded');
    expect(screen.getByTestId('agr-usage-today')).toHaveAttribute('data-level', 'red');
    expect(screen.getByTestId('agr-usage-breaches')).toHaveTextContent('1');

    const deviations = screen.getByTestId('agr-usage-deviations');
    expect(within(deviations).getAllByRole('row')).toHaveLength(5);
    expect(deviations).toHaveTextContent('Reads of Customer: 3,820 of 4,000 (95%)');

    const customer = screen.getByTestId('agr-usage-class-Customer');
    expect(customer).toHaveTextContent(
      'Reads 4,000 a day · Writes not permitted · Exports 5 a day',
    );
    expect(within(customer).getByTestId('agr-usage-class-status')).toHaveTextContent(
      'Limit exceeded',
    );
    const chart = within(customer).getByRole('img');
    expect(chart.getAttribute('aria-label')).toContain('limit 4,000 a day');
    expect(chart.querySelectorAll('rect')).toHaveLength(30);
    expect(chart.querySelectorAll('.agu-chart__bar--red').length).toBeGreaterThan(0);
    expect(within(customer).getByTestId('agr-usage-limit-line')).toBeInTheDocument();
    expect(screen.getByTestId('agr-usage-class-Order')).toHaveTextContent('Reads no limit');

    const log = screen.getByTestId('agr-usage-log');
    expect(within(log).getAllByRole('row')).toHaveLength(EVENTS.length + 1);
    expect(log).toHaveTextContent('2026-12-04 13:05 UTC');
    expect(log).toHaveTextContent('Globex Analytics');
    expect(log).toHaveTextContent('1,200');

    const first = calls.find((call) => call.url.includes('/usage/logs'))!;
    expect(first.url).toContain('from=2026-11-05');
    expect(first.url).toContain('to=2026-12-04');

    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-usage', liveMarkup(container.firstElementChild!));
  });

  it('asks REST for another range and charts another access type', async () => {
    await openTab();
    fireEvent.click(screen.getByRole('radio', { name: '7 days' }));
    await waitFor(() =>
      expect(calls.some((call) => call.url.includes('/usage?from=2026-11-28&to=2026-12-04'))).toBe(
        true,
      ),
    );
    expect(calls.some((call) => call.url.includes('/usage/compliance?from=2026-11-28'))).toBe(true);

    const customer = await screen.findByTestId('agr-usage-class-Customer');
    fireEvent.click(within(customer).getByRole('radio', { name: /Exports/ }));
    expect(within(customer).getByRole('img').getAttribute('aria-label')).toContain(
      'Exports of Customer',
    );
  });

  it('filters the log by type and party and loads more', async () => {
    await openTab();
    fireEvent.click(screen.getByTestId('agr-usage-log-more'));
    await waitFor(() =>
      expect(within(screen.getByTestId('agr-usage-log')).getAllByRole('row')).toHaveLength(
        EVENTS.length + 2,
      ),
    );
    expect(calls.some((call) => call.url.includes('cursor=page-2'))).toBe(true);

    fireEvent.click(screen.getByTestId('agr-usage-log-type'));
    fireEvent.click(await screen.findByRole('option', { name: 'Exports' }));
    await waitFor(() =>
      expect(within(screen.getByTestId('agr-usage-log')).getAllByRole('row')).toHaveLength(2),
    );
    expect(calls.some((call) => call.url.includes('access_type=export'))).toBe(true);

    fireEvent.click(screen.getByTestId('agr-usage-log-party'));
    fireEvent.click(await screen.findByRole('option', { name: 'Globex Analytics' }));
    expect(await screen.findByTestId('agr-usage-log-empty')).toBeInTheDocument();
    expect(calls.some((call) => call.url.includes('party=Globex+Analytics'))).toBe(true);
  });

  it('saves the retention and refuses a bad number', async () => {
    await openTab();
    const archive = () => screen.getByTestId('agr-usage-archive');
    const save = () => screen.getByTestId('agr-usage-retention-save');
    await waitFor(() => expect(archive()).toHaveValue(365));
    // The form is read once: nothing remounts it while the rest of the tab loads.
    expect(calls.filter((call) => call.url.endsWith('/usage/settings'))).toHaveLength(1);
    expect(save()).toBeDisabled();
    fireEvent.change(archive(), { target: { value: '5000' } });
    expect(save()).toBeDisabled();
    expect(screen.getByTestId('agr-usage-retention')).toHaveTextContent('0 to 3,650 days');
    fireEvent.change(archive(), { target: { value: '90' } });
    await waitFor(() => expect(save()).toBeEnabled());
    fireEvent.click(save());
    await waitFor(() => expect(calls.some((call) => call.method === 'PUT')).toBe(true));
    expect(await screen.findByText(/Retention saved/)).toBeInTheDocument();
    expect(calls.find((call) => call.method === 'PUT')?.body).toEqual({ archive_days: 90 });
  });

  it('points to the Data sharing tab when the agreement shares nothing', async () => {
    summary = { ...SUMMARY, classes: [], accepts_usage: false, parties: [] };
    await openTab();
    expect(screen.getByTestId('agr-usage-no-classes')).toHaveTextContent('Open Data sharing');
    expect(screen.getByTestId('agr-usage-not-in-effect')).toBeInTheDocument();
  });
});
