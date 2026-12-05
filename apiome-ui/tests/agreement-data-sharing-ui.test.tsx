/**
 * The Data sharing tab — CAG-2.1 (#6981), Schema-Based Data Sharing:
 * * a card per shared class: the address, the property tree (a checkbox per property and one for the
 *   class), the access level and the handling requirements; the tab row with Data sharing current;
 * * **Add schema**: the picker groups the workspace's captured schemas by project version, searches,
 *   and adds a class with every property included; a class already shared cannot be added again;
 * * changes stay on the page until **Save data sharing**, which sends the whole definition against
 *   the version read; **Discard changes** puts it back; a 412 offers **Reload**;
 * * a property is left out; a retention limit that is not 1–36500 days blocks the save;
 * * a non-draft is read-only; an unavailable schema is flagged; **Export spec** links the download; axe.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `agreement-data-sharing` and
 * `agreement-schema-picker`.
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

import { AgreementFrame, DataSharingEditor } from '../src/app/components/ade/agreements';
import type {
  DataSharingDefinition,
  DataSharingElement,
  ShareableSchema,
} from '../lib/agreement-data-sharing';
import type { Agreement } from '../lib/agreements';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const ID = '00000000-0000-4000-8000-000000000001';
const CUSTOMER_ID = 'c5000000-0000-4000-8000-000000000001';
const ORDER_ID = 'c5000000-0000-4000-8000-000000000002';
const EVENT_ID = 'c5000000-0000-4000-8000-000000000003';

const AGREEMENT: Agreement = {
  id: ID,
  title: 'Acme ↔ Globex Customer Data',
  status: 'draft',
  parties: [
    { name: 'Acme', role: 'provider' },
    { name: 'Globex', role: 'consumer' },
  ],
  terms: [],
  version: 4,
};

const CUSTOMER_PROPS = [
  { name: 'id', type: 'string', required: true },
  { name: 'email', type: 'string', required: false },
  { name: 'country', type: 'string', required: false },
  { name: 'lifetimeSpend', type: 'number', required: false },
];

const CUSTOMER: DataSharingElement = {
  class_schema_id: CUSTOMER_ID,
  project_slug: 'crm',
  version_label: '2.1.0',
  class_name: 'Customer',
  included_properties: ['id', 'country', 'lifetimeSpend'],
  access_level: 'aggregate_only',
  handling_requirements: { encryption_at_rest: true, no_export: true, retention_days: 90 },
  available: true,
  schema_id: 'https://apiome.dev/acme/crm/2.1.0/Customer.json',
  properties: CUSTOMER_PROPS,
  unknown_properties: [],
};

const SHAREABLE: ShareableSchema[] = [
  {
    class_schema_id: CUSTOMER_ID,
    project_slug: 'crm',
    project_name: 'CRM',
    version_label: '2.1.0',
    published: true,
    class_name: 'Customer',
    properties: CUSTOMER_PROPS,
  },
  {
    class_schema_id: ORDER_ID,
    project_slug: 'crm',
    project_name: 'CRM',
    version_label: '2.1.0',
    published: true,
    class_name: 'Order',
    class_description: 'A placed order.',
    properties: [
      { name: 'id', type: 'string', required: true },
      { name: 'total', type: 'number', required: true },
    ],
  },
  {
    class_schema_id: EVENT_ID,
    project_slug: 'telemetry',
    project_name: 'Telemetry',
    version_label: '0.9.0',
    published: false,
    class_name: 'EventLog',
    properties: [{ name: 'event_type', type: 'string', required: true }],
  },
];

type Call = { method: string; url: string; body: Record<string, unknown> | null };
let calls: Call[];
let agreement: Agreement;
let definition: DataSharingDefinition;
let put: (body: Record<string, unknown>) => { status: number; body: unknown };

beforeAll(() => {
  Element.prototype.scrollIntoView = jest.fn();
  Element.prototype.hasPointerCapture = jest.fn(() => false);
  Element.prototype.releasePointerCapture = jest.fn();
});

beforeEach(() => {
  calls = [];
  agreement = AGREEMENT;
  definition = {
    agreement_id: ID,
    version: 4,
    status: 'draft',
    editable: true,
    elements: [CUSTOMER],
  };
  put = (body) => {
    const elements = (body.elements as DataSharingElement[]).map((sent) => {
      const known = [CUSTOMER, ...SHAREABLE.map((row) => ({ ...CUSTOMER, ...row }))].find(
        (row) => row.class_schema_id === sent.class_schema_id,
      )!;
      return { ...known, ...sent, available: true, unknown_properties: [] };
    });
    agreement = { ...agreement, version: agreement.version + 1 };
    definition = { ...definition, version: agreement.version, elements, changed: true };
    return { status: 200, body: { success: true, ...definition } };
  };
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const method = (init?.method ?? 'GET').toUpperCase();
    const url = String(input);
    const body =
      typeof init?.body === 'string' ? (JSON.parse(init.body) as Record<string, unknown>) : null;
    calls.push({ method, url, body });
    let answer: { status: number; body: unknown };
    if (method === 'PUT') answer = put(body ?? {});
    else if (url.startsWith('/api/agreements/shareable-schemas')) {
      const q = new URL(url, 'http://x').searchParams.get('q')?.toLowerCase() ?? '';
      const items = SHAREABLE.filter(
        (row) => !q || `${row.class_name} ${row.project_slug}`.toLowerCase().includes(q),
      );
      answer = { status: 200, body: { success: true, items, next_cursor: null } };
    } else if (url.endsWith('/data-sharing'))
      answer = { status: 200, body: { success: true, ...definition } };
    else answer = { status: 200, body: { success: true, ...agreement } };
    return {
      ok: answer.status < 400,
      status: answer.status,
      json: async () => answer.body,
    } as Response;
  }) as unknown as typeof fetch;
});

/** Render the Data sharing tab and wait for its heading. */
async function openTab() {
  const view = render(
    <AgreementFrame id={ID} tab="data-sharing">
      {(api) => <DataSharingEditor {...api} />}
    </AgreementFrame>,
  );
  await screen.findByRole('heading', { level: 2, name: 'Shared schemas' });
  return view;
}

const saves = () => calls.filter((call) => call.method === 'PUT');

/** The dialog markup with the page behind it, for the dialog fixture. */
const bodyMarkup = () => liveMarkup(document.body).replace(/^<body[^>]*>|<\/body>$/g, '');

describe('the Data sharing tab', () => {
  it('draws a card per shared class with its property tree, access and handling', async () => {
    const { container } = await openTab();
    const tabs = screen.getByRole('navigation', { name: 'Agreement' });
    expect(within(tabs).getByRole('link', { name: 'Data sharing' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(within(tabs).getByRole('link', { name: 'Data sharing' })).toHaveAttribute(
      'href',
      `/ade/dashboard/agreements/${ID}/data-sharing`,
    );

    const card = screen.getByTestId('agr-ds-element-Customer');
    expect(card).toHaveTextContent(
      'crm · 2.1.0 · Customer · Aggregate only · Encrypted at rest · No export · Kept 90 days',
    );
    expect(within(card).getByTestId('agr-ds-all')).toHaveAttribute('data-state', 'indeterminate');
    expect(within(card).getByTestId('agr-ds-prop-id')).toHaveAttribute('data-state', 'checked');
    expect(within(card).getByTestId('agr-ds-prop-email')).toHaveAttribute(
      'data-state',
      'unchecked',
    );
    expect(within(card).getByTestId('agr-ds-retention')).toHaveValue(90);
    expect(screen.getByTestId('agr-ds-save')).toBeDisabled();
    expect(screen.getByTestId('agr-ds-export')).toHaveAttribute(
      'href',
      `/api/agreements/${ID}/data-sharing/spec`,
    );

    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-data-sharing', liveMarkup(container.firstElementChild!));
  });

  it('adds a class from the picker with every property, then saves the whole definition', async () => {
    await openTab();
    fireEvent.click(screen.getByTestId('agr-ds-add'));
    const picker = await screen.findByTestId('agr-schema-picker');
    await within(picker).findByTestId('agr-schema-groups');
    expect(within(picker).getByRole('region', { name: 'CRM 2.1.0' })).toBeInTheDocument();
    expect(within(picker).getByRole('region', { name: 'Telemetry 0.9.0' })).toHaveTextContent(
      'Frozen',
    );
    expect(within(picker).getByTestId('agr-schema-pick-Customer')).toBeDisabled();
    expect(await axe(picker, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-schema-picker', bodyMarkup());

    fireEvent.change(within(picker).getByTestId('agr-schema-search'), { target: { value: 'ord' } });
    await waitFor(() =>
      expect(within(picker).queryByTestId('agr-schema-pick-Customer')).toBeNull(),
    );
    fireEvent.click(within(picker).getByTestId('agr-schema-pick-Order'));
    await waitFor(() => expect(screen.queryByTestId('agr-schema-picker')).toBeNull());

    const order = screen.getByTestId('agr-ds-element-Order');
    expect(within(order).getByTestId('agr-ds-all')).toHaveAttribute('data-state', 'checked');
    expect(order).toHaveTextContent('Read · No handling requirements');
    expect(screen.getByTestId('agr-ds-status')).toHaveTextContent('You have unsaved changes.');

    fireEvent.click(screen.getByTestId('agr-ds-save'));
    await waitFor(() => expect(saves()).toHaveLength(1));
    expect(saves()[0]).toEqual({
      method: 'PUT',
      url: `/api/agreements/${ID}/data-sharing`,
      body: {
        version: 4,
        elements: [
          {
            class_schema_id: CUSTOMER_ID,
            included_properties: ['id', 'country', 'lifetimeSpend'],
            access_level: 'aggregate_only',
            handling_requirements: {
              encryption_at_rest: true,
              no_export: true,
              retention_days: 90,
            },
            usage_limits: { reads_per_day: null, writes_per_day: null, exports_per_day: null },
          },
          {
            class_schema_id: ORDER_ID,
            included_properties: ['id', 'total'],
            access_level: 'read',
            handling_requirements: {
              encryption_at_rest: false,
              no_export: false,
              retention_days: null,
            },
            usage_limits: { reads_per_day: null, writes_per_day: null, exports_per_day: null },
          },
        ],
      },
    });
    expect(await screen.findByText('Saved as version 5.')).toBeInTheDocument();
    expect(screen.getByTestId('agr-ds-save')).toBeDisabled();
  });

  it('leaves out properties, sets handling and discards changes', async () => {
    await openTab();
    const card = screen.getByTestId('agr-ds-element-Customer');
    fireEvent.click(within(card).getByTestId('agr-ds-prop-country'));
    expect(within(card).getByTestId('agr-ds-prop-country')).toHaveAttribute(
      'data-state',
      'unchecked',
    );
    fireEvent.click(within(card).getByTestId('agr-ds-all'));
    expect(within(card).getByTestId('agr-ds-prop-email')).toHaveAttribute('data-state', 'checked');
    fireEvent.click(within(card).getByTestId('agr-ds-all'));
    expect(within(card).getByTestId('agr-ds-problem')).toHaveTextContent(
      'Include at least one property.',
    );
    expect(screen.getByTestId('agr-ds-save')).toBeDisabled();

    fireEvent.click(screen.getByTestId('agr-ds-discard'));
    expect(within(card).getByTestId('agr-ds-prop-id')).toHaveAttribute('data-state', 'checked');
    expect(screen.getByTestId('agr-ds-save')).toBeDisabled();
  });

  it('blocks a retention limit out of range and drops the limit when unticked', async () => {
    await openTab();
    const card = screen.getByTestId('agr-ds-element-Customer');
    fireEvent.change(within(card).getByTestId('agr-ds-retention'), { target: { value: '0' } });
    expect(card).toHaveTextContent('A retention limit is 1 to 36500 days.');
    expect(screen.getByTestId('agr-ds-save')).toBeDisabled();
    fireEvent.click(within(card).getByTestId('agr-ds-retention-on'));
    expect(within(card).queryByTestId('agr-ds-retention')).toBeNull();
    fireEvent.click(screen.getByTestId('agr-ds-save'));
    await waitFor(() => expect(saves()).toHaveLength(1));
    const sent = (saves()[0].body!.elements as { handling_requirements: unknown }[])[0];
    expect(sent.handling_requirements).toEqual({
      encryption_at_rest: true,
      no_export: true,
      retention_days: null,
    });
  });

  it('sets daily usage limits and blocks one below 1 (CAG-2.4)', async () => {
    await openTab();
    const card = screen.getByTestId('agr-ds-element-Customer');
    expect(within(card).getByTestId('agr-ds-limits')).toHaveTextContent('Usage limits');
    fireEvent.change(within(card).getByTestId('agr-ds-limit-reads_per_day'), {
      target: { value: '0' },
    });
    expect(within(card).getByTestId('agr-ds-limits-error')).toHaveTextContent(
      'A daily limit is a whole number from 1',
    );
    expect(screen.getByTestId('agr-ds-save')).toBeDisabled();
    fireEvent.change(within(card).getByTestId('agr-ds-limit-reads_per_day'), {
      target: { value: '4000' },
    });
    fireEvent.change(within(card).getByTestId('agr-ds-limit-exports_per_day'), {
      target: { value: '10' },
    });
    expect(card).toHaveTextContent('4,000 reads · 10 exports a day');
    fireEvent.click(screen.getByTestId('agr-ds-save'));
    await waitFor(() => expect(saves()).toHaveLength(1));
    const sent = (saves()[0].body!.elements as { usage_limits: unknown }[])[0];
    expect(sent.usage_limits).toEqual({
      reads_per_day: 4000,
      writes_per_day: null,
      exports_per_day: 10,
    });
  });

  it('removes a class and offers Reload after a 412', async () => {
    put = () => ({
      status: 412,
      body: {
        success: false,
        error: 'The agreement is at version 5.',
        code: 'precondition_failed',
      },
    });
    await openTab();
    fireEvent.click(screen.getByTestId('agr-ds-remove'));
    expect(screen.getByTestId('agr-ds-empty')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('agr-ds-save'));
    expect(await screen.findByTestId('agr-ds-save-problem')).toHaveTextContent(
      'Someone else changed this agreement',
    );
    expect(screen.getByTestId('agr-ds-reload')).toBeInTheDocument();
  });

  it('is read-only for an agreement that is not a draft and flags an unavailable schema', async () => {
    agreement = { ...AGREEMENT, status: 'active' };
    definition = {
      ...definition,
      status: 'active',
      editable: false,
      elements: [{ ...CUSTOMER, available: false, class_schema_id: null, properties: [] }],
    };
    await openTab();
    expect(screen.getByText(/Only a draft’s data sharing can be changed/)).toBeInTheDocument();
    expect(screen.queryByTestId('agr-ds-add')).toBeNull();
    expect(screen.queryByTestId('agr-ds-save')).toBeNull();
    expect(screen.getByTestId('agr-ds-unavailable')).toHaveTextContent('Schema unavailable');
    expect(screen.getByTestId('agr-ds-export')).toBeInTheDocument();
  });
});
