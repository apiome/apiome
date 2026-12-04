/**
 * The agreements screens — CAG-1.2 (#6976), the SLA Definition Editor:
 * * the list: rows that open the Terms tab, the empty state, a failed read with **Try again**;
 * * the Terms tab: a card per clause with its heading and auto-generated summary, the facts when a
 *   card is opened, the tab row with Terms current;
 * * **Add clause**: type, metric, target, window and breach consequence; an inconsistent target is
 *   named in the dialog and nothing is sent; a save sends the whole list against the version read;
 * * **Edit**, **Remove** (with its confirm), and reordering from the keyboard;
 * * a save someone else got in front of (412) offers **Reload**; a non-draft is read-only;
 * * the Preview tab: the parties, the dates and a numbered clause per term, as sentences; axe.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `agreements-list`, `agreement-terms`,
 * `agreement-term-dialog` and `agreement-preview`.
 */

import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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

import {
  AgreementFrame,
  AgreementsListClient,
  TermsEditor,
  TermsPreview,
} from '../src/app/components/ade/agreements';
import type { Agreement, AgreementTerm } from '../lib/agreements';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const ID = '00000000-0000-4000-8000-000000000001';

const UPTIME: AgreementTerm = {
  type: 'uptime',
  title: 'Uptime Guarantee',
  metric: 'uptime_percent',
  target: 99.95,
  window: 'monthly',
  breach_consequence: { type: 'credit', credit_percent: 15 },
  exclusions: 'Scheduled maintenance (up to 4h/month)',
};
const LATENCY: AgreementTerm = {
  type: 'latency',
  title: 'Response Latency',
  metric: 'p95',
  target: 200,
  window: 'rolling_24h',
  breach_consequence: { type: 'notification' },
  scope: 'GET endpoints only',
};
const RATE: AgreementTerm = {
  type: 'rate_limit',
  title: 'Rate Limits',
  metric: 'requests_per_minute',
  target: 1000,
  window: 'monthly',
  breach_consequence: { type: 'notification' },
};
const RETENTION: AgreementTerm = {
  type: 'data_retention',
  title: 'Data Retention',
  metric: 'retention_days',
  target: 30,
  window: 'monthly',
  breach_consequence: { type: 'termination' },
  delete_on_termination: true,
};

const AGREEMENT: Agreement = {
  id: ID,
  title: 'Acme ↔ Globex Data API',
  description: 'Service levels for the Globex integration with the Acme Data API.',
  status: 'draft',
  parties: [
    { name: 'Acme', role: 'provider', organization: 'acme.example' },
    { name: 'Globex', role: 'consumer' },
    { name: 'Audit LLP', role: 'observer' },
  ],
  terms: [UPTIME, LATENCY, RATE, RETENTION],
  effective_start: '2027-01-01',
  effective_end: '2027-12-31',
  renewal_date: '2027-11-01',
  legal_text:
    '1. Scope. Acme ("Provider") makes the Acme Data API available to Globex ("Consumer") on the terms of this agreement.\n\n2. Service levels. Provider measures each service level over the window stated for it.',
  version: 3,
};

type Call = { method: string; url: string; body: Record<string, unknown> | null };
let calls: Call[];
let current: Agreement;
let list: () => { status: number; body: unknown };
let patch: (body: Record<string, unknown>) => { status: number; body: unknown };

beforeAll(() => {
  Element.prototype.scrollIntoView = jest.fn();
  Element.prototype.hasPointerCapture = jest.fn(() => false);
  Element.prototype.releasePointerCapture = jest.fn();
});

beforeEach(() => {
  calls = [];
  current = AGREEMENT;
  list = () => ({ status: 200, body: { success: true, items: [AGREEMENT], next_cursor: null } });
  patch = (body) => {
    current = { ...current, terms: body.terms as AgreementTerm[], version: current.version + 1 };
    return { status: 200, body: { success: true, ...current } };
  };
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const method = (init?.method ?? 'GET').toUpperCase();
    const url = String(input);
    const body =
      typeof init?.body === 'string' ? (JSON.parse(init.body) as Record<string, unknown>) : null;
    calls.push({ method, url, body });
    const answer =
      method === 'PATCH'
        ? patch(body ?? {})
        : url.startsWith('/api/agreements?')
          ? list()
          : { status: 200, body: { success: true, ...current } };
    return {
      ok: answer.status < 400,
      status: answer.status,
      json: async () => answer.body,
    } as Response;
  }) as unknown as typeof fetch;
});

/** Render the Terms tab and wait for its cards. */
async function openTerms(agreement: Agreement = AGREEMENT) {
  current = agreement;
  const view = render(
    <AgreementFrame id={ID} tab="terms">
      {(api) => <TermsEditor {...api} />}
    </AgreementFrame>,
  );
  await screen.findByRole('heading', { level: 2, name: 'SLA terms' });
  return view;
}

/** The PATCH calls made so far. */
const saves = () => calls.filter((call) => call.method === 'PATCH');

/** Pick an option of a Radix select by its label. */
async function choose(label: RegExp, option: string) {
  fireEvent.keyDown(screen.getByRole('combobox', { name: label }), { key: 'Enter' });
  fireEvent.click(await screen.findByRole('option', { name: option }));
}

/** The dialog markup with the page behind it, for the dialog fixture. */
const bodyMarkup = () => liveMarkup(document.body).replace(/^<body[^>]*>|<\/body>$/g, '');

describe('the agreements list', () => {
  it('lists each agreement with its parties, status and clause count, linking to its Terms', async () => {
    const { container } = render(<AgreementsListClient />);
    const table = await screen.findByTestId('agr-list');
    const row = within(table).getAllByRole('row')[1];
    expect(within(row).getByRole('link', { name: 'Acme ↔ Globex Data API' })).toHaveAttribute(
      'href',
      `/ade/dashboard/agreements/${ID}/terms`,
    );
    expect(row).toHaveTextContent('Acme ↔ Globex');
    expect(row).toHaveTextContent('Draft');
    expect(row).toHaveTextContent('4');
    expect(row).toHaveTextContent('v3');
    expect(calls).toEqual([{ method: 'GET', url: '/api/agreements?limit=200', body: null }]);
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreements-list', liveMarkup(container.firstElementChild!));
  });

  it('says how to create one when there are none', async () => {
    list = () => ({ status: 200, body: { success: true, items: [], next_cursor: null } });
    render(<AgreementsListClient />);
    const empty = await screen.findByTestId('agr-list-empty');
    // CAG-1.3 (#6977): a draft starts from a template.
    expect(empty).toHaveTextContent('Start one from a template, or create one with the REST API.');
    expect(within(empty).getByRole('link', { name: /Browse templates/ })).toHaveAttribute(
      'href',
      '/ade/dashboard/agreements/templates',
    );
  });

  it('links the template gallery from the header', async () => {
    render(<AgreementsListClient />);
    await screen.findByTestId('agr-list');
    expect(screen.getByTestId('agr-open-templates')).toHaveAttribute(
      'href',
      '/ade/dashboard/agreements/templates',
    );
  });

  it('shows a failed read with Try again', async () => {
    list = () => ({ status: 503, body: { success: false, error: 'Agreements are unavailable.' } });
    render(<AgreementsListClient />);
    expect(await screen.findByText('Agreements are unavailable.')).toBeInTheDocument();
    list = () => ({ status: 200, body: { success: true, items: [AGREEMENT], next_cursor: null } });
    fireEvent.click(screen.getByRole('button', { name: /Try again/ }));
    expect(await screen.findByTestId('agr-list')).toBeInTheDocument();
  });
});

describe('the Terms tab', () => {
  it('draws a card per clause with its heading and summary, the first one open', async () => {
    const { container } = await openTerms();
    expect(
      screen.getByRole('heading', { level: 1, name: /Acme ↔ Globex Data API/ }),
    ).toBeInTheDocument();
    expect(screen.getByTestId('agr-status')).toHaveTextContent('Draft');
    const tabs = screen.getByRole('navigation', { name: 'Agreement' });
    expect(within(tabs).getByRole('link', { name: 'Terms' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(within(tabs).getByRole('link', { name: 'Preview' })).toHaveAttribute(
      'href',
      `/ade/dashboard/agreements/${ID}/preview`,
    );

    expect(screen.getByTestId('agr-term-0-toggle')).toHaveTextContent(
      'Uptime Guarantee99.95% uptime measured monthly; breach triggers 15% service credit',
    );
    expect(screen.getByTestId('agr-term-1-toggle')).toHaveTextContent(
      'p95 latency under 200 ms measured over a rolling 24 hours; breach triggers a notification',
    );
    expect(screen.getByTestId('agr-term-0-toggle')).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByTestId('agr-term-1-toggle')).toHaveAttribute('aria-expanded', 'false');
    const first = screen.getByTestId('agr-term-0');
    expect(first).toHaveTextContent('Target99.95%');
    expect(first).toHaveTextContent('Breach15% service credit');
    expect(first).toHaveTextContent('ExclusionsScheduled maintenance (up to 4h/month)');

    fireEvent.click(screen.getByTestId('agr-term-1-toggle'));
    expect(screen.getByTestId('agr-term-1')).toHaveTextContent('MeasurementGET endpoints only');

    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-terms', liveMarkup(container.firstElementChild!));
  });

  it('adds a clause: the dialog’s choices become one clause, saved with the whole list against the version read', async () => {
    await openTerms();
    fireEvent.click(screen.getByTestId('agr-add-clause'));
    const dialog = await screen.findByTestId('agr-term-dialog');
    expect(within(dialog).getByRole('heading', { name: 'Add clause' })).toBeInTheDocument();

    await choose(/Measures/, 'Error rate');
    expect(screen.getByTestId('agr-term-target')).toHaveValue(0.1);
    await choose(/Metric/, 'All errors (4xx and 5xx) %');
    fireEvent.change(screen.getByTestId('agr-term-target'), { target: { value: '0.5' } });
    await choose(/Measurement window/, 'Quarterly');
    fireEvent.click(
      within(screen.getByTestId('agr-term-breach')).getByRole('radio', { name: /Service credit/ }),
    );
    fireEvent.change(screen.getByTestId('agr-term-credit'), { target: { value: '5' } });
    fireEvent.change(screen.getByTestId('agr-term-title'), {
      target: { value: '  Error Budget ' },
    });
    expect(screen.getByTestId('agr-term-summary')).toHaveTextContent(
      'error rate (4xx and 5xx) at most 0.5% measured quarterly; breach triggers 5% service credit',
    );
    expect(await axe(document.body, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-term-dialog', bodyMarkup());

    fireEvent.click(screen.getByTestId('agr-term-save'));
    await waitFor(() => expect(screen.queryByTestId('agr-term-dialog')).not.toBeInTheDocument());
    expect(saves()).toEqual([
      {
        method: 'PATCH',
        url: `/api/agreements/${ID}`,
        body: {
          version: 3,
          terms: [
            UPTIME,
            LATENCY,
            RATE,
            RETENTION,
            {
              type: 'error_rate',
              metric: 'error_percent',
              target: 0.5,
              window: 'quarterly',
              breach_consequence: { type: 'credit', credit_percent: 5 },
              title: 'Error Budget',
            },
          ],
        },
      },
    ]);
    expect(screen.getByTestId('agr-term-4-toggle')).toHaveTextContent('Error Budget');
    expect(screen.getByTestId('agr-terms-status')).toHaveTextContent(
      'Added “Error Budget”. Saved as version 4.',
    );
  });

  it('names an inconsistent target in the dialog and sends nothing', async () => {
    await openTerms();
    fireEvent.click(screen.getByTestId('agr-add-clause'));
    await screen.findByTestId('agr-term-dialog');
    fireEvent.change(screen.getByTestId('agr-term-target'), { target: { value: '150' } });
    fireEvent.click(screen.getByTestId('agr-term-save'));
    expect(await screen.findByText('A percentage at most 100.')).toBeInTheDocument();
    expect(screen.getByTestId('agr-term-target')).toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByTestId('agr-term-summary')).toHaveTextContent(
      'Fill in the clause to see its summary.',
    );
    expect(saves()).toEqual([]);

    fireEvent.click(
      within(screen.getByTestId('agr-term-breach')).getByRole('radio', { name: /Service credit/ }),
    );
    fireEvent.change(screen.getByTestId('agr-term-target'), { target: { value: '99.5' } });
    fireEvent.change(screen.getByTestId('agr-term-credit'), { target: { value: '0' } });
    expect(
      screen.getByText('A service credit is a percentage above 0 and at most 100.'),
    ).toBeInTheDocument();
    expect(saves()).toEqual([]);
  });

  it('edits a clause in place, keeping its place in the list', async () => {
    await openTerms();
    fireEvent.click(screen.getByTestId('agr-term-0-edit'));
    expect(await screen.findByRole('heading', { name: 'Edit clause' })).toBeInTheDocument();
    expect(screen.getByTestId('agr-term-target')).toHaveValue(99.95);
    expect(screen.getByTestId('agr-term-credit')).toHaveValue(15);
    fireEvent.change(screen.getByTestId('agr-term-target'), { target: { value: '99.99' } });
    fireEvent.click(screen.getByTestId('agr-term-save'));
    await waitFor(() => expect(saves()).toHaveLength(1));
    const terms = saves()[0].body?.terms as AgreementTerm[];
    expect(terms.map((term) => term.type)).toEqual([
      'uptime',
      'latency',
      'rate_limit',
      'data_retention',
    ]);
    expect(terms[0]).toEqual({ ...UPTIME, target: 99.99 });
    expect(await screen.findByTestId('agr-term-0-toggle')).toHaveTextContent('99.99% uptime');
  });

  it('removes a clause after its confirm', async () => {
    await openTerms();
    fireEvent.click(screen.getByTestId('agr-term-0-remove'));
    const confirm = await screen.findByTestId('agr-remove-dialog');
    expect(confirm).toHaveTextContent('Remove “Uptime Guarantee”?');
    fireEvent.click(screen.getByTestId('agr-remove-confirm'));
    await waitFor(() => expect(saves()).toHaveLength(1));
    expect((saves()[0].body?.terms as AgreementTerm[]).map((term) => term.title)).toEqual([
      'Response Latency',
      'Rate Limits',
      'Data Retention',
    ]);
    expect(await screen.findByTestId('agr-terms-status')).toHaveTextContent(
      'Removed “Uptime Guarantee”.',
    );
  });

  it('reorders from the keyboard: Space on the handle, an arrow, Space again', async () => {
    await openTerms();
    // jsdom lays nothing out: give each card a box so the sortable can measure where it moves to.
    const cards = [0, 1, 2, 3].map((index) => screen.getByTestId(`agr-term-${index}`));
    cards.forEach((card, index) => {
      card.getBoundingClientRect = () =>
        ({
          top: index * 60,
          bottom: index * 60 + 50,
          left: 0,
          right: 600,
          width: 600,
          height: 50,
          x: 0,
          y: index * 60,
        }) as DOMRect;
    });
    const handle = screen.getByTestId('agr-term-0-handle');
    expect(handle).toHaveAccessibleName('Move Uptime Guarantee');
    handle.focus();
    const press = async (code: string, key: string) => {
      await act(async () => {
        fireEvent.keyDown(handle, { code, key });
        await new Promise((resolve) => setTimeout(resolve, 20));
      });
    };
    await press('Space', ' ');
    await press('ArrowDown', 'ArrowDown');
    await press('Space', ' ');
    await waitFor(() => expect(saves()).toHaveLength(1));
    expect((saves()[0].body?.terms as AgreementTerm[]).map((term) => term.title)).toEqual([
      'Response Latency',
      'Uptime Guarantee',
      'Rate Limits',
      'Data Retention',
    ]);
    expect(await screen.findByTestId('agr-terms-status')).toHaveTextContent(
      'Moved “Uptime Guarantee”.',
    );
  });

  it('puts the list back and offers Reload when someone else saved first (412)', async () => {
    patch = () => ({
      status: 412,
      body: {
        success: false,
        error: 'The agreement is at version 4.',
        code: 'precondition_failed',
      },
    });
    await openTerms();
    fireEvent.click(screen.getByTestId('agr-term-0-remove'));
    fireEvent.click(await screen.findByTestId('agr-remove-confirm'));
    const problem = await screen.findByTestId('agr-terms-problem');
    expect(problem).toHaveTextContent('Someone else changed this agreement since you opened it.');
    expect(screen.getByTestId('agr-term-0-toggle')).toHaveTextContent('Uptime Guarantee');

    current = { ...AGREEMENT, version: 4, terms: [LATENCY] };
    fireEvent.click(within(problem).getByRole('button', { name: /Reload/ }));
    await waitFor(() => expect(screen.queryByTestId('agr-term-1')).not.toBeInTheDocument());
    expect(screen.getByTestId('agr-term-0-toggle')).toHaveTextContent('Response Latency');
  });

  it('shows a non-draft read-only: no Add clause, no handles, no Edit or Remove', async () => {
    await openTerms({ ...AGREEMENT, status: 'active' });
    expect(screen.getByTestId('agr-status')).toHaveTextContent('Active');
    expect(screen.getByText(/Only a draft’s terms can be changed/)).toBeInTheDocument();
    expect(screen.queryByTestId('agr-add-clause')).not.toBeInTheDocument();
    expect(screen.queryByTestId('agr-term-0-handle')).not.toBeInTheDocument();
    expect(screen.queryByTestId('agr-term-0-edit')).not.toBeInTheDocument();
  });

  it('invites the first clause when there are none', async () => {
    await openTerms({ ...AGREEMENT, terms: [] });
    expect(screen.getByTestId('agr-terms-empty')).toHaveTextContent('No clauses yet');
  });

  it('says so when the agreement cannot be read', async () => {
    global.fetch = jest.fn(async () => ({
      ok: false,
      status: 404,
      json: async () => ({ success: false, error: 'Agreement not found.' }),
    })) as unknown as typeof fetch;
    render(
      <AgreementFrame id={ID} tab="terms">
        {(api) => <TermsEditor {...api} />}
      </AgreementFrame>,
    );
    expect(await screen.findByText('Agreement not found.')).toBeInTheDocument();
  });
});

describe('the Preview tab', () => {
  it('renders the terms as a numbered legal-style document', async () => {
    const { container } = render(
      <AgreementFrame id={ID} tab="preview">
        {(api) => <TermsPreview {...api} />}
      </AgreementFrame>,
    );
    const doc = await screen.findByTestId('agr-preview');
    expect(
      within(doc).getByRole('heading', { level: 2, name: 'Acme ↔ Globex Data API' }),
    ).toBeInTheDocument();
    expect(doc).toHaveTextContent('ProviderAcme (acme.example)');
    expect(doc).toHaveTextContent('ConsumerGlobex');
    expect(doc).toHaveTextContent('ObserverAudit LLP');
    expect(doc).toHaveTextContent(
      'This agreement is in effect from 2027-01-01 to 2027-12-31, and is up for renewal on 2027-11-01.',
    );
    expect(screen.getByTestId('agr-preview-clause-0')).toHaveTextContent(
      '1. Uptime Guarantee99.95% uptime measured monthly; breach triggers 15% service credit. Excluded from the measurement: Scheduled maintenance (up to 4h/month).',
    );
    expect(screen.getByTestId('agr-preview-clause-1')).toHaveTextContent(
      '2. Response Latencyp95 latency under 200 ms measured over a rolling 24 hours; breach triggers a notification. Measurement: GET endpoints only.',
    );
    expect(screen.getByTestId('agr-preview-clause-3')).toHaveTextContent(
      'Data kept at most 30 days measured monthly, deleted when the agreement ends; breach triggers a right to terminate.',
    );
    // CAG-1.3 (#6977): the legal text follows the service levels.
    expect(screen.getByTestId('agr-preview-legal')).toHaveTextContent(
      'Terms and conditions1. Scope. Acme ("Provider") makes the Acme Data API available',
    );
    const tabs = screen.getByRole('navigation', { name: 'Agreement' });
    expect(within(tabs).getByRole('link', { name: 'Preview' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-preview', liveMarkup(container.firstElementChild!));
  });

  it('says when nothing has been agreed and there are no dates', async () => {
    current = {
      ...AGREEMENT,
      terms: [],
      effective_start: null,
      effective_end: null,
      renewal_date: null,
    };
    render(
      <AgreementFrame id={ID} tab="preview">
        {(api) => <TermsPreview {...api} />}
      </AgreementFrame>,
    );
    const doc = await screen.findByTestId('agr-preview');
    expect(doc).toHaveTextContent('This agreement has no effective dates yet.');
    expect(doc).toHaveTextContent('No service levels have been agreed.');
  });
});
