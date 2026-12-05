/**
 * The Consent tab — CAG-2.2 (#6982), Consent Tracking Engine:
 * * the tab row with Consent current; the summary (status, classes consented, expiring soon); the
 *   shared classes with Consented / Missing; the consent log with party, class, method, status;
 * * **Record consent** checks the form (party, dates, links) and sends the grant; the tab reloads;
 * * the status filter asks REST for one status;
 * * **View** opens a grant: facts, evidence links, its log; **Revoke consent** needs a reason;
 * * Record consent is off for an agreement that is not in review or in effect, or shares nothing;
 * * **Export CSV / JSON** link the audit-trail downloads; axe.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `agreement-consent`,
 * `agreement-consent-record` and `agreement-consent-grant`.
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

import { AgreementFrame, ConsentTracker } from '../src/app/components/ade/agreements';
import type { ConsentGrant, ConsentGrantDetail, ConsentSummary } from '../lib/agreement-consent';
import type { Agreement } from '../lib/agreements';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const ID = '00000000-0000-4000-8000-000000000001';
const CUSTOMER_ID = 'c5000000-0000-4000-8000-000000000001';
const ORDER_ID = 'c5000000-0000-4000-8000-000000000002';
const G1 = 'c0a50000-0000-4000-8000-000000000001';
const G2 = 'c0a50000-0000-4000-8000-000000000002';
const G3 = 'c0a50000-0000-4000-8000-000000000003';

const AGREEMENT: Agreement = {
  id: ID,
  title: 'Acme ↔ Globex Customer Data',
  status: 'active',
  parties: [
    { name: 'Acme', role: 'provider' },
    { name: 'Globex', role: 'consumer' },
  ],
  terms: [],
  version: 6,
};

const BASE_GRANT = {
  project_slug: 'crm',
  version_label: '2.1.0',
  recorded_by: 'ada@acme.example',
  ended_at: null,
  ended_by: null,
  ended_reason: null,
};

const GRANTS: ConsentGrant[] = [
  {
    ...BASE_GRANT,
    id: G1,
    class_schema_id: CUSTOMER_ID,
    class_name: 'Customer',
    granting_party: 'Globex Corporation',
    granting_party_kind: 'organization',
    granting_party_reference: 'CRM-20417',
    collection_method: 'contractual_obligation',
    granted_at: '2026-03-02T00:00:00Z',
    expires_at: '2027-03-01T23:59:59Z',
    evidence_urls: [
      'https://docs.globex.example/dpa-2026.pdf',
      'https://mail.globex.example/confirm/8812',
    ],
    note: 'Signed DPA on file.',
    recorded_at: '2026-03-02T15:00:00Z',
    status: 'active',
    expiring_soon: false,
  },
  {
    ...BASE_GRANT,
    id: G2,
    class_schema_id: CUSTOMER_ID,
    class_name: 'Customer',
    granting_party: 'Ada Byron',
    granting_party_kind: 'data_subject',
    collection_method: 'explicit_opt_in',
    granted_at: '2026-06-10T00:00:00Z',
    expires_at: '2026-12-20T23:59:59Z',
    evidence_urls: ['https://consent.acme.example/r/5521'],
    recorded_at: '2026-06-10T08:00:00Z',
    status: 'active',
    expiring_soon: true,
  },
  {
    ...BASE_GRANT,
    id: G3,
    class_schema_id: CUSTOMER_ID,
    class_name: 'Customer',
    granting_party: 'Charles Babbage',
    granting_party_kind: 'data_subject',
    collection_method: 'implied',
    granted_at: '2026-02-01T00:00:00Z',
    expires_at: null,
    evidence_urls: [],
    recorded_at: '2026-02-01T08:00:00Z',
    status: 'revoked',
    expiring_soon: false,
    ended_at: '2026-11-18T10:00:00Z',
    ended_by: 'ada@acme.example',
    ended_reason: 'Withdrew consent by email.',
  },
];

const SUMMARY: ConsentSummary = {
  agreement_id: ID,
  agreement_status: 'active',
  accepts_consent: true,
  status: 'partial',
  classes_total: 2,
  classes_consented: 1,
  active_grants: 2,
  expiring_soon: 1,
  classes: [
    {
      class_schema_id: CUSTOMER_ID,
      project_slug: 'crm',
      version_label: '2.1.0',
      class_name: 'Customer',
      consented: true,
      active_grants: 2,
      expiring_soon: 1,
      next_expiry: '2026-12-20T23:59:59Z',
    },
    {
      class_schema_id: ORDER_ID,
      project_slug: 'crm',
      version_label: '2.1.0',
      class_name: 'Order',
      consented: false,
      active_grants: 0,
      expiring_soon: 0,
      next_expiry: null,
    },
  ],
};

type Call = { method: string; url: string; body: Record<string, unknown> | null };
let calls: Call[];
let summary: ConsentSummary;
let grants: ConsentGrant[];

function detail(grant: ConsentGrant): ConsentGrantDetail {
  const entries = [
    {
      entry_id: grant.id,
      grant_id: grant.id,
      status: 'active' as const,
      recorded_at: grant.recorded_at,
      recorded_by: grant.recorded_by,
      note: grant.note,
    },
  ];
  if (grant.status !== 'active')
    entries.push({
      entry_id: `${grant.id}-end`,
      grant_id: grant.id,
      status: grant.status,
      recorded_at: grant.ended_at!,
      recorded_by: grant.ended_by,
      note: grant.ended_reason,
    });
  return { ...grant, entries };
}

beforeAll(() => {
  Element.prototype.scrollIntoView = jest.fn();
  Element.prototype.hasPointerCapture = jest.fn(() => false);
  Element.prototype.releasePointerCapture = jest.fn();
});

beforeEach(() => {
  calls = [];
  summary = SUMMARY;
  grants = GRANTS;
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const method = (init?.method ?? 'GET').toUpperCase();
    const url = String(input);
    const body =
      typeof init?.body === 'string' ? (JSON.parse(init.body) as Record<string, unknown>) : null;
    calls.push({ method, url, body });
    let answer: { status: number; body: unknown };
    const path = url.split('?')[0];
    if (method === 'POST' && path.endsWith('/revoke')) {
      const grant = grants.find((row) => path.includes(row.id))!;
      const revoked = {
        ...grant,
        status: 'revoked' as const,
        ended_at: '2026-12-04T12:00:00Z',
        ended_by: 'ada@acme.example',
        ended_reason: String(body?.reason),
      };
      grants = grants.map((row) => (row.id === grant.id ? revoked : row));
      answer = { status: 200, body: { success: true, ...detail(revoked) } };
    } else if (method === 'POST') {
      const created: ConsentGrant = {
        ...GRANTS[0],
        id: 'c0a50000-0000-4000-8000-000000000009',
        class_schema_id: String(body?.class_schema_id),
        class_name: body?.class_schema_id === ORDER_ID ? 'Order' : 'Customer',
        granting_party: String(body?.granting_party),
        evidence_urls: (body?.evidence_urls as string[]) ?? [],
      };
      grants = [created, ...grants];
      answer = { status: 201, body: { success: true, ...detail(created) } };
    } else if (path.endsWith('/consent/status'))
      answer = { status: 200, body: { success: true, ...summary } };
    else if (path.endsWith('/consent')) {
      const status = new URL(url, 'http://x').searchParams.get('status');
      const items = grants.filter((row) => !status || row.status === status);
      answer = { status: 200, body: { success: true, items, next_cursor: null } };
    } else if (path.includes('/consent/')) {
      const grant = grants.find((row) => path.endsWith(row.id))!;
      answer = { status: 200, body: { success: true, ...detail(grant) } };
    } else answer = { status: 200, body: { success: true, ...AGREEMENT } };
    return {
      ok: answer.status < 400,
      status: answer.status,
      json: async () => answer.body,
    } as Response;
  }) as unknown as typeof fetch;
});

/** Render the Consent tab and wait for its log. */
async function openTab() {
  const view = render(
    <AgreementFrame id={ID} tab="consent">
      {(api) => <ConsentTracker {...api} />}
    </AgreementFrame>,
  );
  await screen.findByTestId('agr-consent-grants');
  return view;
}

/** The dialog markup with the page behind it, for the dialog fixtures. */
const bodyMarkup = () => liveMarkup(document.body).replace(/^<body[^>]*>|<\/body>$/g, '');

describe('the Consent tab', () => {
  it('shows the summary, the shared classes and the consent log', async () => {
    const { container } = await openTab();
    const tabs = screen.getByRole('navigation', { name: 'Agreement' });
    const tab = within(tabs).getByRole('link', { name: 'Consent' });
    expect(tab).toHaveAttribute('aria-current', 'page');
    expect(tab).toHaveAttribute('href', `/ade/dashboard/agreements/${ID}/consent`);

    expect(screen.getByTestId('agr-consent-aggregate')).toHaveTextContent('Partial');
    expect(screen.getByTestId('agr-consent-classes-count')).toHaveTextContent('1 of 2');
    expect(screen.getByTestId('agr-consent-expiring')).toHaveTextContent('1');
    expect(screen.getByTestId('agr-consent-class-Customer')).toHaveTextContent('Consented');
    expect(screen.getByTestId('agr-consent-class-Customer')).toHaveTextContent('Dec 20, 2026');
    expect(screen.getByTestId('agr-consent-class-Order')).toHaveTextContent('Missing');

    const row = screen.getByTestId(`agr-consent-row-${G1}`);
    expect(row).toHaveTextContent('Globex Corporation');
    expect(row).toHaveTextContent('Organization · CRM-20417');
    expect(row).toHaveTextContent('Contractual obligation');
    expect(row).toHaveTextContent('Expires Mar 1, 2027');
    expect(row).toHaveTextContent('2 links');
    expect(screen.getByTestId(`agr-consent-row-${G3}`)).toHaveTextContent('Revoked Nov 18, 2026');

    expect(screen.getByTestId('agr-consent-export-csv')).toHaveAttribute(
      'href',
      `/api/agreements/${ID}/consent/export?format=csv`,
    );
    expect(screen.getByTestId('agr-consent-export-json')).toHaveAttribute(
      'href',
      `/api/agreements/${ID}/consent/export?format=json`,
    );
    expect(screen.getByTestId('agr-consent-record')).toBeEnabled();

    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-consent', liveMarkup(container.firstElementChild!));
  });

  it('records consent after checking the form, then reloads', async () => {
    await openTab();
    fireEvent.click(screen.getByTestId('agr-consent-record'));
    const dialog = await screen.findByTestId('agr-consent-record-dialog');
    expect(await axe(dialog, AXE_OPTIONS)).toHaveNoViolations();

    fireEvent.click(within(dialog).getByTestId('agr-consent-record-save'));
    expect(await within(dialog).findByText('Name who granted consent.')).toBeInTheDocument();
    expect(calls.filter((call) => call.method === 'POST')).toEqual([]);

    fireEvent.change(within(dialog).getByTestId('agr-consent-party'), {
      target: { value: 'Initech Ltd' },
    });
    fireEvent.change(within(dialog).getByTestId('agr-consent-reference'), {
      target: { value: 'CRM-30001' },
    });
    fireEvent.change(within(dialog).getByTestId('agr-consent-expires'), {
      target: { value: '2027-12-31' },
    });
    fireEvent.change(within(dialog).getByTestId('agr-consent-evidence'), {
      target: { value: 'not a link' },
    });
    fireEvent.click(within(dialog).getByTestId('agr-consent-record-save'));
    expect(
      await within(dialog).findByText('“not a link” is not an http or https link.'),
    ).toBeInTheDocument();
    fireEvent.change(within(dialog).getByTestId('agr-consent-evidence'), {
      target: { value: 'https://docs.initech.example/consent.pdf' },
    });
    writeA11yFixture('agreement-consent-record', bodyMarkup());

    fireEvent.click(within(dialog).getByTestId('agr-consent-record-save'));
    await waitFor(() => expect(screen.queryByTestId('agr-consent-record-dialog')).toBeNull());
    const post = calls.find((call) => call.method === 'POST')!;
    expect(post.url).toBe(`/api/agreements/${ID}/consent`);
    expect(post.body).toEqual({
      class_schema_id: CUSTOMER_ID,
      granting_party: 'Initech Ltd',
      granting_party_kind: 'organization',
      granting_party_reference: 'CRM-30001',
      collection_method: 'explicit_opt_in',
      expires_at: '2027-12-31T23:59:59Z',
      evidence_urls: ['https://docs.initech.example/consent.pdf'],
    });
    expect(await screen.findByText('Initech Ltd')).toBeInTheDocument();
  });

  it('filters the log by status', async () => {
    await openTab();
    const trigger = screen.getByTestId('agr-consent-filter');
    fireEvent.keyDown(trigger, { key: 'ArrowDown' });
    fireEvent.click(await screen.findByRole('option', { name: 'Revoked' }));
    await waitFor(() =>
      expect(
        calls.some((call) => call.url.includes('/consent?') && call.url.includes('status=revoked')),
      ).toBe(true),
    );
    await waitFor(() => expect(screen.queryByTestId(`agr-consent-row-${G1}`)).toBeNull());
    expect(screen.getByTestId(`agr-consent-row-${G3}`)).toBeInTheDocument();
  });

  it('opens a grant with its evidence and log, and revokes it with a reason', async () => {
    await openTab();
    fireEvent.click(screen.getByTestId(`agr-consent-view-${G1}`));
    const dialog = await screen.findByTestId('agr-consent-grant-dialog');
    await within(dialog).findByTestId('agr-consent-log');
    expect(within(dialog).getByRole('heading', { name: 'Globex Corporation' })).toBeInTheDocument();
    expect(within(dialog).getByTestId('agr-consent-facts')).toHaveTextContent(
      'Contractual obligation',
    );
    const links = within(dialog).getByTestId('agr-consent-evidence-links');
    expect(
      within(links)
        .getAllByRole('link')
        .map((link) => link.getAttribute('href')),
    ).toEqual(GRANTS[0].evidence_urls);
    expect(within(dialog).getByTestId('agr-consent-log')).toHaveTextContent(
      'Granted Mar 2, 2026 by ada@acme.example',
    );
    expect(await axe(dialog, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-consent-grant', bodyMarkup());

    fireEvent.click(within(dialog).getByTestId('agr-consent-revoke'));
    fireEvent.click(within(dialog).getByTestId('agr-consent-revoke-confirm'));
    expect(await within(dialog).findByText('Say why consent is revoked.')).toBeInTheDocument();
    fireEvent.change(within(dialog).getByTestId('agr-consent-revoke-reason'), {
      target: { value: 'Contract ended early.' },
    });
    fireEvent.click(within(dialog).getByTestId('agr-consent-revoke-confirm'));
    await waitFor(() =>
      expect(within(dialog).getByTestId('agr-consent-grant-status')).toHaveTextContent('Revoked'),
    );
    const revoke = calls.find((call) => call.url.endsWith('/revoke'))!;
    expect(revoke.url).toBe(`/api/agreements/${ID}/consent/${G1}/revoke`);
    expect(revoke.body).toEqual({ reason: 'Contract ended early.' });
    expect(within(dialog).getByTestId('agr-consent-log')).toHaveTextContent(
      'Contract ended early.',
    );
    expect(within(dialog).queryByTestId('agr-consent-revoke')).toBeNull();
  });

  it('turns Record consent off when the agreement takes no consent', async () => {
    summary = { ...SUMMARY, accepts_consent: false, agreement_status: 'terminated' };
    await openTab();
    expect(screen.getByTestId('agr-consent-record')).toBeDisabled();
    expect(screen.getByTestId('agr-consent-record-hint')).toHaveTextContent(
      'Consent is recorded while the agreement is in review or in effect.',
    );
  });

  it('sends the reader to Data sharing when nothing is shared', async () => {
    summary = {
      ...SUMMARY,
      status: 'no_data_sharing',
      classes: [],
      classes_total: 0,
      classes_consented: 0,
    };
    grants = [];
    render(
      <AgreementFrame id={ID} tab="consent">
        {(api) => <ConsentTracker {...api} />}
      </AgreementFrame>,
    );
    const empty = await screen.findByTestId('agr-consent-no-classes');
    expect(within(empty).getByRole('link', { name: 'Open Data sharing' })).toHaveAttribute(
      'href',
      `/ade/dashboard/agreements/${ID}/data-sharing`,
    );
    expect(screen.getByTestId('agr-consent-aggregate')).toHaveTextContent('No data shared');
    expect(screen.getByTestId('agr-consent-record')).toBeDisabled();
    expect(screen.getByTestId('agr-consent-empty')).toHaveTextContent('No consent recorded yet');
  });
});
