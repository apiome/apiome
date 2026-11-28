/**
 * **Serve pacts as a mock** — PFX-9.7 (#7325), the dialog of `/ade/dashboard/pacts/from-mock`.
 *
 * * the header's **Serve pacts as a mock** opens it, and `?stub=open&provider=…` (the landing's row
 *   menu) opens it on that provider with the row's consumer version offered;
 * * Provider, Pacts to serve, When no interaction matches, the stub's URL and **The same, from
 *   anywhere** are drawn as the mockup's dialog; *Answer from the spec* is the page's mock, and is
 *   disabled with the reason while the page names none;
 * * **Create stub** sends the chosen source and fallback; the answer lists the pacts, the provider
 *   states and everything not served; a refusal is shown; a role without `pacts:create` sees why;
 * * axe passes.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixture `pact-stub-dialog`.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import 'jest-axe/extend-expect';

jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: jest.fn(), push: jest.fn() }),
}));
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...props }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

import fixture from './fixtures/pact-from-mock.json';
import { FromMockClient } from '../src/app/components/ade/pactFromMock';
import { readFromMockPrefill } from '../lib/pact-from-mock';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';
import { STUB_ANSWER } from './fixtures/pact-stub-answer';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const EDITOR = {
  is_admin: false,
  permissions: ['pacts:view', 'pacts:create', 'pacts:edit', 'versions:view'],
};
const VIEWER = { is_admin: false, permissions: ['pacts:view', 'versions:view'] };
const STUBS = '/api/pact/stubs/';

type Answer = { status: number; body: unknown };
type Call = { url: string; method: string; body: unknown };
let answers: Record<string, (call: Call) => Answer>;
let calls: Call[];

function installFetch() {
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const call = {
      url,
      method: init?.method ?? 'GET',
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    };
    calls.push(call);
    const key = Object.keys(answers)
      .sort((a, b) => b.length - a.length)
      .find((candidate) => url.startsWith(candidate));
    const { status, body } = key
      ? answers[key](call)
      : { status: 404, body: { success: false, error: 'not found' } };
    return { ok: status < 400, status, json: async () => body } as Response;
  }) as unknown as typeof fetch;
}

function as(role: typeof EDITOR) {
  answers['/api/access/permissions/me'] = () => ({
    status: 200,
    body: { success: true, data: role },
  });
}

const MOCK = {
  project: 'billing-api',
  version: '2.7.0',
  consumer: 'Orders UI',
  consumerVersion: '3.4.0',
};

async function openFromHeader(query: Record<string, string> = MOCK) {
  const view = render(<FromMockClient prefill={readFromMockPrefill(query)} />);
  await screen.findByTestId('pact-from-mock');
  fireEvent.click(screen.getByTestId('pfm-stub-open'));
  return { view, dialog: await screen.findByTestId('pfm-stub') };
}

const saves = () => calls.filter((call) => call.url.startsWith(STUBS));

beforeEach(() => {
  calls = [];
  answers = {
    '/api/projects': () => ({ status: 200, body: { success: true, projects: fixture.projects } }),
    '/api/versions?': () => ({ status: 200, body: { success: true, versions: fixture.versions } }),
    '/api/pact/pacticipants': () => ({ status: 200, body: { pacticipants: fixture.pacticipants } }),
    '/api/pact/environments': () => ({
      status: 200,
      body: { _embedded: { environments: [{ name: 'production', production: true }] } },
    }),
    [STUBS]: () => ({ status: 200, body: STUB_ANSWER }),
  };
  as(EDITOR);
  installFetch();
  Object.assign(navigator, { clipboard: { writeText: jest.fn().mockResolvedValue(undefined) } });
});

describe('Serve pacts as a mock', () => {
  it('opens from the header as the mockup draws it, and passes axe', async () => {
    const { dialog } = await openFromHeader();
    expect(
      within(dialog).getByRole('heading', { name: 'Serve pacts as a mock' }),
    ).toBeInTheDocument();
    await waitFor(() =>
      expect(
        within(dialog).getByRole('option', { name: 'Whatever is deployed to production' }),
      ).toBeInTheDocument(),
    );
    const pacts = within(dialog).getByLabelText('Pacts to serve') as HTMLSelectElement;
    expect([...pacts.options].map((option) => option.text)).toEqual([
      'All consumers · latest on main',
      'Orders UI · 3.4.0',
      'Whatever is deployed to production',
      'Whatever is deployed anywhere',
    ]);
    await waitFor(() =>
      expect(within(dialog).getByRole('radio', { name: 'Answer from the spec' })).toBeEnabled(),
    );
    expect(within(dialog).getByRole('radio', { name: 'Answer from the spec' })).toBeChecked();
    expect(dialog).toHaveTextContent(
      'Falling back to the spec mock means the stub is never a dead end.',
    );
    expect(within(dialog).getByTestId('pfm-stub-url')).toHaveTextContent('…/~pacts/');
    expect(within(dialog).getByRole('button', { name: 'Create stub' })).toBeInTheDocument();
    expect(await axe(document.body, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('pact-stub-dialog', liveMarkup(dialog));
  });

  it('creates the stub with the chosen pacts and fallback, and shows what it serves', async () => {
    const { dialog } = await openFromHeader();
    fireEvent.change(within(dialog).getByLabelText('Provider'), {
      target: { value: 'Billing Service' },
    });
    fireEvent.change(within(dialog).getByLabelText('Pacts to serve'), {
      target: { value: 'version:Orders UI@3.4.0' },
    });
    expect(within(dialog).getByTestId('pfm-stub-url')).toHaveTextContent(
      '…/~pacts/billing-service/orders-ui-3-4-0',
    );
    await waitFor(() => expect(within(dialog).getByTestId('pfm-stub-create')).toBeEnabled());
    fireEvent.click(within(dialog).getByTestId('pfm-stub-create'));
    const result = await within(dialog).findByTestId('pfm-stub-result');
    expect(saves()).toEqual([
      {
        url: '/api/pact/stubs/Billing%20Service/orders-ui-3-4-0',
        method: 'PUT',
        body: {
          sources: [{ kind: 'version', consumer: 'Orders UI', version: '3.4.0' }],
          fallback: 'spec',
          fallback_mock: { project: 'billing-api', version: '2.7.0' },
        },
      },
    ]);
    expect(result).toHaveTextContent('Stub created. Serving 2 interactions from 1 pact.');
    expect(result).toHaveTextContent("invoice 7's here");
    expect(within(result).getByTestId('pfm-stub-skipped')).toHaveTextContent('Source deployed');
    expect(within(dialog).getByTestId('pfm-stub-url')).toHaveTextContent(STUB_ANSWER.url);
    expect(within(dialog).getByRole('button', { name: 'Update stub' })).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Done' })).toBeInTheDocument();
    expect(await axe(document.body, AXE_OPTIONS)).toHaveNoViolations();
  });

  it('opens from the landing row on its provider and returns 501 without a mock', async () => {
    render(
      <FromMockClient
        prefill={readFromMockPrefill({
          stub: 'open',
          provider: 'Billing Service',
          consumer: 'Orders UI',
          consumerVersion: '3.4.0',
        })}
      />,
    );
    const dialog = await screen.findByTestId('pfm-stub');
    expect(within(dialog).getByLabelText('Provider')).toHaveValue('Billing Service');
    const spec = within(dialog).getByRole('radio', { name: 'Answer from the spec' });
    expect(spec).toBeDisabled();
    expect(spec).toHaveAttribute('title', expect.stringContaining('Choose the mock in section 1'));
    expect(within(dialog).getByRole('radio', { name: 'Return 501' })).toBeChecked();
    await waitFor(() => expect(within(dialog).getByTestId('pfm-stub-create')).toBeEnabled());
    fireEvent.click(within(dialog).getByTestId('pfm-stub-create'));
    await within(dialog).findByTestId('pfm-stub-result');
    expect(saves()[0].body).toEqual({ sources: [{ kind: 'main' }], fallback: 'not-implemented' });
  });

  it('shows a refusal and keeps the form', async () => {
    answers[STUBS] = () => ({
      status: 404,
      body: { success: false, error: "No pacticipant 'Billing Service'." },
    });
    const { dialog } = await openFromHeader();
    fireEvent.change(within(dialog).getByLabelText('Provider'), {
      target: { value: 'Billing Service' },
    });
    await waitFor(() => expect(within(dialog).getByTestId('pfm-stub-create')).toBeEnabled());
    fireEvent.click(within(dialog).getByTestId('pfm-stub-create'));
    expect(await within(dialog).findByTestId('pfm-stub-problem')).toHaveTextContent(
      "No pacticipant 'Billing Service'.",
    );
    expect(within(dialog).queryByTestId('pfm-stub-result')).toBeNull();
  });

  it('tells a role without pacts:create why it cannot create one', async () => {
    as(VIEWER);
    const { dialog } = await openFromHeader();
    await waitFor(() =>
      expect(within(dialog).getByTestId('pfm-stub-blocked')).toHaveTextContent('pacts:create'),
    );
    expect(within(dialog).getByTestId('pfm-stub-create')).toBeDisabled();
  });

  it('shows the command and the REST request', async () => {
    const { dialog } = await openFromHeader();
    fireEvent.change(within(dialog).getByLabelText('Provider'), {
      target: { value: 'Billing Service' },
    });
    const block = within(dialog).getByRole('region', { name: 'The same, from anywhere' });
    expect((block.textContent ?? '').replace(/\\\s*/g, ' ').replace(/\s+/g, ' ')).toContain(
      "apiome pact stub --provider 'Billing Service' --pacts main --fallback spec --fallback-mock billing-api/2.7.0",
    );
  });
});
