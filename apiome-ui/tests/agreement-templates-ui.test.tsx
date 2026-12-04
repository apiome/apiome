/**
 * The Contract Template Library screens — CAG-1.3 (#6977):
 * * the gallery: a card per template (name, category, built-in or custom, clauses, fields to fill
 *   in, summary), the **Category** filter and its empty state, a failed read with **Try again**;
 * * **Use template**: a field per placeholder (required ones marked, defaults named), blanks named
 *   before anything is sent, the fields REST names marked, and a created draft opening its Terms;
 * * **Save as template** from an agreement's header: what it sends, the success link, a taken name;
 * * the Preview's legal text: paragraphs under **Terms and conditions**, **Edit legal text** for a
 *   draft only, the save, and a save someone else got in front of (412); axe.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `agreement-templates`,
 * `agreement-template-use`, `agreement-save-template` and `agreement-legal-text`.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import 'jest-axe/extend-expect';

const mockPush = jest.fn();
jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: jest.fn(), push: mockPush }),
  usePathname: () => '/ade/dashboard/agreements/templates',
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
  TemplateGalleryClient,
  TermsPreview,
} from '../src/app/components/ade/agreements';
import type { AgreementTemplate } from '../lib/agreement-templates';
import type { Agreement, AgreementTerm } from '../lib/agreements';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const AGREEMENT_ID = '00000000-0000-4000-8000-000000000001';

const UPTIME: AgreementTerm = {
  type: 'uptime',
  title: 'Uptime Guarantee',
  metric: 'uptime_percent',
  target: 99.9,
  window: 'monthly',
  breach_consequence: { type: 'credit', credit_percent: 10 },
};
const LATENCY: AgreementTerm = {
  type: 'latency',
  title: 'Response Latency',
  metric: 'p95',
  target: 300,
  window: 'rolling_24h',
  breach_consequence: { type: 'notification' },
};

const TEMPLATES: AgreementTemplate[] = [
  {
    id: 'c4a90000-0000-4000-8000-000000000003',
    builtin: true,
    name: 'Data Processing Agreement (DPA)',
    category: 'data_processing',
    summary: 'A processor handles personal data on behalf of a controller.',
    title: 'Data Processing Agreement — {{provider_name}} for {{consumer_name}}',
    parties: [
      { name: '{{provider_name}}', role: 'provider' },
      { name: '{{consumer_name}}', role: 'consumer' },
    ],
    terms: [UPTIME, LATENCY],
    legal_text: '1. Roles.\n\n2. Instructions.',
    placeholders: [
      { name: 'provider_name', label: 'Processor' },
      { name: 'consumer_name', label: 'Controller' },
      { name: 'processing_purpose', label: 'Purpose of processing' },
      { name: 'breach_notice_hours', label: 'Breach notice (hours)', default: '72' },
    ],
  },
  {
    id: 'c4a90000-0000-4000-8000-000000000002',
    builtin: true,
    name: 'Data Sharing Agreement',
    category: 'data_sharing',
    summary: 'One organization shares data with another for a stated purpose.',
    title: '{{provider_name}} ↔ {{consumer_name}} Data Sharing Agreement',
    parties: [
      { name: '{{provider_name}}', role: 'provider' },
      { name: '{{consumer_name}}', role: 'consumer' },
    ],
    terms: [UPTIME, LATENCY, UPTIME],
    legal_text: '1. Shared data.',
    placeholders: [
      { name: 'provider_name', label: 'Data provider' },
      { name: 'consumer_name', label: 'Data recipient' },
      { name: 'data_description', label: 'Data shared', default: 'the data' },
      { name: 'purpose', label: 'Permitted purpose' },
    ],
  },
  {
    id: 'c4a90000-0000-4000-8000-000000000004',
    builtin: true,
    name: 'Internal Service Level Agreement',
    category: 'internal',
    summary: 'Between two teams of the same organization, with escalation instead of credits.',
    title: '{{service_name}} — Internal SLA',
    parties: [
      { name: '{{provider_name}}', role: 'provider' },
      { name: '{{consumer_name}}', role: 'consumer' },
    ],
    terms: [UPTIME, LATENCY, UPTIME],
    legal_text: '1. Service.',
    placeholders: [
      { name: 'provider_name', label: 'Providing team' },
      { name: 'consumer_name', label: 'Consuming team' },
      { name: 'service_name', label: 'Service name' },
      { name: 'escalation_contact', label: 'Escalation contact', default: 'on-call' },
    ],
  },
  {
    id: 'c4a90000-0000-4000-8000-000000000005',
    builtin: true,
    name: 'Partner Integration Agreement',
    category: 'partner',
    summary: 'A partner builds an integration on your API: strict availability with credits.',
    title: '{{provider_name}} ↔ {{consumer_name}} Partner Integration Agreement',
    parties: [
      { name: '{{provider_name}}', role: 'provider' },
      { name: '{{consumer_name}}', role: 'consumer' },
    ],
    terms: [UPTIME, LATENCY, UPTIME, LATENCY],
    legal_text: '1. Integration.',
    placeholders: [
      { name: 'provider_name', label: 'Provider name' },
      { name: 'consumer_name', label: 'Partner name' },
      { name: 'integration_name', label: 'Integration name' },
      { name: 'support_hours', label: 'Support hours', default: '24/7' },
    ],
  },
  {
    id: 'c4a90000-0000-4000-8000-000000000001',
    builtin: true,
    name: 'Standard API Agreement',
    category: 'api',
    summary: 'A provider offers an API to a consumer: availability with service credits.',
    title: '{{provider_name}} ↔ {{consumer_name}} API Agreement',
    parties: [
      { name: '{{provider_name}}', role: 'provider' },
      { name: '{{consumer_name}}', role: 'consumer' },
    ],
    terms: [UPTIME, LATENCY, UPTIME, LATENCY],
    legal_text: '1. Scope.',
    placeholders: [
      {
        name: 'provider_name',
        label: 'Provider name',
        description: 'The organization offering the API.',
      },
      { name: 'consumer_name', label: 'Consumer name' },
      { name: 'api_name', label: 'API name', default: 'the API' },
    ],
  },
  {
    id: '5d1c0000-0000-4000-8000-000000000009',
    builtin: false,
    name: 'Acme partner terms',
    category: 'partner',
    summary: null,
    title: '{{provider_name}} ↔ Acme',
    parties: [
      { name: '{{provider_name}}', role: 'provider' },
      { name: 'Acme', role: 'consumer' },
    ],
    terms: [UPTIME],
    legal_text: null,
    placeholders: [{ name: 'provider_name', label: 'Provider name' }],
  },
];

const AGREEMENT: Agreement = {
  id: AGREEMENT_ID,
  title: 'Acme ↔ Globex API Agreement',
  status: 'draft',
  parties: [
    { name: 'Acme', role: 'provider' },
    { name: 'Globex', role: 'consumer' },
  ],
  terms: [UPTIME, LATENCY],
  effective_start: '2027-01-01',
  legal_text:
    '1. Scope. Acme ("Provider") makes the API available to Globex ("Consumer").\n\n2. Access. Consumer accesses the API only with the credentials Provider issues to it.',
  version: 1,
};

type Call = { method: string; url: string; body: Record<string, unknown> | null };
let calls: Call[];
let current: Agreement;
let answers: Record<string, (body: Record<string, unknown>) => { status: number; body: unknown }>;

beforeAll(() => {
  Element.prototype.scrollIntoView = jest.fn();
  Element.prototype.hasPointerCapture = jest.fn(() => false);
  Element.prototype.releasePointerCapture = jest.fn();
});

beforeEach(() => {
  mockPush.mockReset();
  calls = [];
  current = AGREEMENT;
  answers = {
    'GET /api/agreement-templates': () => ({
      status: 200,
      body: { success: true, items: TEMPLATES },
    }),
    'POST /api/agreement-templates': (body) => ({
      status: 201,
      body: { success: true, ...TEMPLATES[5], id: 'new', name: body.name },
    }),
    instantiate: () => ({ status: 201, body: { success: true, ...AGREEMENT, id: 'draft-1' } }),
    'PATCH agreement': (body) => {
      current = { ...current, legal_text: body.legal_text as string | null, version: 2 };
      return { status: 200, body: { success: true, ...current } };
    },
    'GET agreement': () => ({ status: 200, body: { success: true, ...current } }),
  };
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const method = (init?.method ?? 'GET').toUpperCase();
    const url = String(input);
    const body =
      typeof init?.body === 'string' ? (JSON.parse(init.body) as Record<string, unknown>) : null;
    calls.push({ method, url, body });
    const key = url.endsWith('/instantiate')
      ? 'instantiate'
      : url.startsWith('/api/agreements/')
        ? `${method} agreement`
        : `${method} ${url}`;
    const answer = answers[key](body ?? {});
    return {
      ok: answer.status < 400,
      status: answer.status,
      json: async () => answer.body,
    } as Response;
  }) as unknown as typeof fetch;
});

/** The whole page with its open dialog, for a docs screenshot of the dialog over its page. */
const bodyMarkup = () => liveMarkup(document.body).replace(/^<body[^>]*>|<\/body>$/g, '');

/** Render the gallery and wait for its cards. */
async function openGallery() {
  const view = render(<TemplateGalleryClient />);
  await screen.findByTestId('agr-tpl-grid');
  return view;
}

/** Open **Use template** on a template's card. */
async function useTemplate(id: string) {
  fireEvent.click(screen.getByTestId(`agr-tpl-use-${id}`));
  return screen.findByTestId('agr-use-dialog');
}

describe('the template gallery', () => {
  it('shows a card per template with its category, kind, clauses, fields and summary', async () => {
    const { container } = await openGallery();
    const cards = within(screen.getByTestId('agr-tpl-grid')).getAllByRole('listitem');
    expect(cards).toHaveLength(6);
    const dpa = screen.getByTestId(`agr-tpl-card-${TEMPLATES[0].id}`);
    expect(
      within(dpa).getByRole('heading', { level: 2, name: 'Data Processing Agreement (DPA)' }),
    ).toBeInTheDocument();
    expect(dpa).toHaveTextContent('Data processing');
    expect(dpa).toHaveTextContent('Built-in');
    expect(dpa).toHaveTextContent('2 clauses · 3 fields to fill in');
    expect(dpa).toHaveTextContent('A processor handles personal data');
    const custom = screen.getByTestId(`agr-tpl-card-${TEMPLATES[5].id}`);
    expect(custom).toHaveTextContent('Custom');
    expect(custom).toHaveTextContent('1 clause · 1 field to fill in');
    expect(screen.getByTestId('agr-tpl-count')).toHaveTextContent('6 templates');
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-templates', liveMarkup(container.firstElementChild!));
  });

  it('narrows the grid by category and says when a category is empty', async () => {
    await openGallery();
    fireEvent.click(screen.getByTestId('agr-tpl-category'));
    fireEvent.click(await screen.findByRole('option', { name: 'Partner' }));
    expect(within(screen.getByTestId('agr-tpl-grid')).getAllByRole('listitem')).toHaveLength(2);
    expect(screen.getByTestId('agr-tpl-count')).toHaveTextContent('2 templates');
    fireEvent.click(screen.getByTestId('agr-tpl-category'));
    fireEvent.click(await screen.findByRole('option', { name: 'Internal' }));
    expect(screen.getByTestId('agr-tpl-count')).toHaveTextContent('1 template');
    fireEvent.click(screen.getByTestId('agr-tpl-category'));
    fireEvent.click(await screen.findByRole('option', { name: 'Other' }));
    expect(screen.getByTestId('agr-tpl-empty')).toHaveTextContent('No templates in this category');
  });

  it('says so when the templates cannot be read, and tries again', async () => {
    answers['GET /api/agreement-templates'] = () => ({
      status: 503,
      body: { success: false, error: 'Agreements are unavailable.' },
    });
    render(<TemplateGalleryClient />);
    expect(await screen.findByText('Agreements are unavailable.')).toBeInTheDocument();
    answers['GET /api/agreement-templates'] = () => ({
      status: 200,
      body: { success: true, items: TEMPLATES },
    });
    fireEvent.click(screen.getByRole('button', { name: /Try again/ }));
    expect(await screen.findByTestId('agr-tpl-grid')).toBeInTheDocument();
  });
});

describe('Use template', () => {
  it('asks for each placeholder, marking the required ones and naming defaults', async () => {
    await openGallery();
    const dialog = await useTemplate(TEMPLATES[4].id);
    expect(
      within(dialog).getByRole('heading', { name: 'Use “Standard API Agreement”' }),
    ).toBeInTheDocument();
    expect(dialog).toHaveTextContent('The draft starts with 4 clauses and the legal text');
    expect(within(dialog).getByLabelText(/Provider name/)).toBeRequired();
    expect(dialog).toHaveTextContent('The organization offering the API.');
    expect(within(dialog).getByLabelText(/API name/)).not.toBeRequired();
    expect(dialog).toHaveTextContent('Optional; “the API” when left blank.');
    expect(await axe(dialog, AXE_OPTIONS)).toHaveNoViolations();
    fireEvent.change(screen.getByTestId('agr-use-provider_name'), { target: { value: 'Acme' } });
    fireEvent.change(screen.getByTestId('agr-use-consumer_name'), { target: { value: 'Globex' } });
    writeA11yFixture('agreement-template-use', bodyMarkup());
  });

  it('names a blank required field and sends nothing', async () => {
    await openGallery();
    await useTemplate(TEMPLATES[4].id);
    fireEvent.change(screen.getByTestId('agr-use-provider_name'), { target: { value: 'Acme' } });
    fireEvent.click(screen.getByTestId('agr-use-create'));
    expect(await screen.findByTestId('agr-use-failure')).toHaveTextContent(
      'Fill in the fields marked as required.',
    );
    expect(screen.getByTestId('agr-use-consumer_name')).toHaveAttribute('aria-invalid', 'true');
    expect(calls.filter((call) => call.method === 'POST')).toHaveLength(0);
  });

  it('creates the draft with the values, title and dates, and opens its Terms', async () => {
    await openGallery();
    await useTemplate(TEMPLATES[4].id);
    fireEvent.change(screen.getByTestId('agr-use-provider_name'), { target: { value: ' Acme ' } });
    fireEvent.change(screen.getByTestId('agr-use-consumer_name'), { target: { value: 'Globex' } });
    fireEvent.change(screen.getByTestId('agr-use-title'), { target: { value: 'Orders SLA' } });
    fireEvent.change(screen.getByTestId('agr-use-start'), { target: { value: '2027-01-01' } });
    fireEvent.click(screen.getByTestId('agr-use-create'));
    await waitFor(() =>
      expect(mockPush).toHaveBeenCalledWith('/ade/dashboard/agreements/draft-1/terms'),
    );
    const post = calls.find((call) => call.url.endsWith('/instantiate'))!;
    expect(post.url).toBe(`/api/agreement-templates/${TEMPLATES[4].id}/instantiate`);
    expect(post.body).toEqual({
      variables: { provider_name: 'Acme', consumer_name: 'Globex' },
      title: 'Orders SLA',
      effective_start: '2027-01-01',
    });
  });

  it('marks the fields REST names and shows its message', async () => {
    answers.instantiate = () => ({
      status: 422,
      body: {
        success: false,
        error: 'Fill in: Purpose of processing.',
        code: 'missing_variables',
        names: ['processing_purpose'],
      },
    });
    await openGallery();
    await useTemplate(TEMPLATES[0].id);
    fireEvent.change(screen.getByTestId('agr-use-provider_name'), { target: { value: 'Acme' } });
    fireEvent.change(screen.getByTestId('agr-use-consumer_name'), { target: { value: 'Globex' } });
    fireEvent.change(screen.getByTestId('agr-use-processing_purpose'), {
      target: { value: 'x' },
    });
    fireEvent.click(screen.getByTestId('agr-use-create'));
    expect(await screen.findByTestId('agr-use-failure')).toHaveTextContent(
      'Fill in: Purpose of processing.',
    );
    expect(screen.getByTestId('agr-use-processing_purpose')).toHaveAttribute(
      'aria-invalid',
      'true',
    );
    expect(mockPush).not.toHaveBeenCalled();
  });
});

/** Render an agreement's Preview and wait for the document. */
async function openPreview(agreement: Agreement = AGREEMENT) {
  current = agreement;
  const view = render(
    <AgreementFrame id={AGREEMENT_ID} tab="preview">
      {(api) => <TermsPreview {...api} />}
    </AgreementFrame>,
  );
  await screen.findByTestId('agr-preview');
  return view;
}

describe('Save as template', () => {
  it('saves the agreement with a name, category, summary and placeholder names', async () => {
    await openPreview();
    fireEvent.click(screen.getByTestId('agr-save-template'));
    const dialog = await screen.findByTestId('agr-save-tpl-dialog');
    expect(screen.getByTestId('agr-save-tpl-name')).toHaveValue('Acme ↔ Globex API Agreement');
    expect(screen.getByTestId('agr-save-tpl-replace')).toBeChecked();
    expect(await axe(dialog, AXE_OPTIONS)).toHaveNoViolations();
    fireEvent.change(screen.getByTestId('agr-save-tpl-name'), {
      target: { value: 'Our API terms' },
    });
    fireEvent.change(screen.getByTestId('agr-save-tpl-summary'), {
      target: { value: 'What we offer partners.' },
    });
    writeA11yFixture('agreement-save-template', bodyMarkup());
    fireEvent.click(screen.getByTestId('agr-save-tpl-save'));
    const done = await screen.findByTestId('agr-save-tpl-done');
    expect(done).toHaveTextContent('Saved “Our API terms”.');
    expect(within(done).getByRole('link', { name: 'Open the templates' })).toHaveAttribute(
      'href',
      '/ade/dashboard/agreements/templates',
    );
    const post = calls.find((call) => call.method === 'POST')!;
    expect(post.body).toEqual({
      name: 'Our API terms',
      category: 'api',
      summary: 'What we offer partners.',
      replace_party_names: true,
      source_agreement_id: AGREEMENT_ID,
    });
  });

  it('asks for a name and shows a taken name', async () => {
    answers['POST /api/agreement-templates'] = () => ({
      status: 409,
      body: {
        success: false,
        error: "This workspace already has a template named 'X'.",
        code: 'template_name_taken',
      },
    });
    await openPreview();
    fireEvent.click(screen.getByTestId('agr-save-template'));
    await screen.findByTestId('agr-save-tpl-dialog');
    fireEvent.change(screen.getByTestId('agr-save-tpl-name'), { target: { value: '  ' } });
    fireEvent.click(screen.getByTestId('agr-save-tpl-save'));
    expect(await screen.findByText('Give the template a name.')).toBeInTheDocument();
    expect(calls.filter((call) => call.method === 'POST')).toHaveLength(0);
    fireEvent.change(screen.getByTestId('agr-save-tpl-name'), { target: { value: 'X' } });
    fireEvent.click(screen.getByTestId('agr-save-tpl-replace'));
    fireEvent.click(screen.getByTestId('agr-save-tpl-save'));
    expect(await screen.findByTestId('agr-save-tpl-failure')).toHaveTextContent(
      'already has a template named',
    );
    expect(calls.find((call) => call.method === 'POST')!.body?.replace_party_names).toBe(false);
  });
});

describe('the legal text on the Preview', () => {
  it('shows the paragraphs under Terms and conditions', async () => {
    const { container } = await openPreview();
    const legal = screen.getByTestId('agr-preview-legal');
    expect(
      within(legal).getByRole('heading', { level: 3, name: 'Terms and conditions' }),
    ).toBeInTheDocument();
    const paragraphs = within(legal).getAllByText(/^\d\. /);
    expect(paragraphs.map((p) => p.textContent)).toEqual([
      '1. Scope. Acme ("Provider") makes the API available to Globex ("Consumer").',
      '2. Access. Consumer accesses the API only with the credentials Provider issues to it.',
    ]);
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
  });

  it('edits a draft’s legal text and saves it against the version read', async () => {
    await openPreview();
    fireEvent.click(screen.getByTestId('agr-preview-edit-legal'));
    const dialog = await screen.findByTestId('agr-legal-dialog');
    expect(screen.getByTestId('agr-legal-text')).toHaveValue(AGREEMENT.legal_text);
    expect(await axe(dialog, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-legal-text', bodyMarkup());
    fireEvent.change(screen.getByTestId('agr-legal-text'), {
      target: { value: '1. Scope.\n\n2. Term.\n\n3. Law.' },
    });
    fireEvent.click(screen.getByTestId('agr-legal-save'));
    await waitFor(() => expect(screen.queryByTestId('agr-legal-dialog')).not.toBeInTheDocument());
    const patch = calls.find((call) => call.method === 'PATCH')!;
    expect(patch.url).toBe(`/api/agreements/${AGREEMENT_ID}`);
    expect(patch.body).toEqual({ legal_text: '1. Scope.\n\n2. Term.\n\n3. Law.', version: 1 });
    expect(within(screen.getByTestId('agr-preview-legal')).getByText('3. Law.')).toBeInTheDocument();
  });

  it('says to reload when someone else saved first (412)', async () => {
    answers['PATCH agreement'] = () => ({
      status: 412,
      body: { success: false, error: 'stale', code: 'precondition_failed' },
    });
    await openPreview();
    fireEvent.click(screen.getByTestId('agr-preview-edit-legal'));
    await screen.findByTestId('agr-legal-dialog');
    fireEvent.click(screen.getByTestId('agr-legal-save'));
    expect(await screen.findByTestId('agr-legal-failure')).toHaveTextContent(
      'Someone else changed this agreement.',
    );
  });

  it('offers no editing for an agreement that is not a draft, and no section without text', async () => {
    await openPreview({ ...AGREEMENT, status: 'active', legal_text: null });
    expect(screen.queryByTestId('agr-preview-edit-legal')).not.toBeInTheDocument();
    expect(screen.queryByTestId('agr-preview-legal')).not.toBeInTheDocument();
  });
});
