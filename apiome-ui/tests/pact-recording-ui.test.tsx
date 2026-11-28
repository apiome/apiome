/**
 * **Keep it current from CI** — PFX-9.6 (#7324), the fourth source of `/ade/dashboard/pacts/from-mock`.
 *
 * * `?source=ci` opens on it (the landing's held status links there); the pipeline line names the
 *   mock and the consumer; the captured-calls and strictness cards are not drawn;
 * * the policy is read for the mock and consumer, saved as soon as a select changes (both values
 *   sent), and **The same, from anywhere** is that request; a role that cannot edit sees why; a
 *   refused save says so;
 * * the *Last run* line words REST's last run, or the defaults;
 * * held pacts: listed with what they no longer expect; **Review** shows the changes and the JSON;
 *   **Publish pact** approves (exactly the held document — REST's), **Discard** sends the note; a
 *   refused approval keeps the dialog open with the reason; the list is read again after a decision;
 * * axe passes for the panel and the dialog.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixture `pact-from-mock-ci`.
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
import { pageGateViolations } from './helpers/page-gates';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const EDITOR = {
  is_admin: false,
  permissions: ['pacts:view', 'pacts:create', 'pacts:edit', 'versions:view'],
};
const VIEWER = { is_admin: false, permissions: ['pacts:view', 'versions:view'] };
const SETTINGS = '/api/pact/from-mock/recording-settings';
const HELD = '/api/pact/from-mock/held';
const HELD_ID = '33333333-3333-4333-8333-333333333333';

const HELD_ROW = {
  id: HELD_ID,
  project: 'billing-api',
  version: '2.7.0',
  consumer: 'Orders UI',
  provider: 'Billing Service',
  consumer_version: '3.4.1+b2d0f13',
  branch: 'main',
  tags: ['ci'],
  build_url: null,
  sha: 'a'.repeat(64),
  interaction_count: 3,
  changes: {
    added: [],
    removed: [],
    changed: [
      {
        interaction: 'GET /customers/{id} returns 200',
        fields_added: [],
        fields_removed: ['$.phone'],
      },
    ],
    unchanged: 2,
    looser: true,
  },
  previous_consumer_version: '3.4.0+a1c9e02',
  status: 'held',
  held_by_label: 'orders-ui-ci',
  held_at: '2026-11-28T12:00:00Z',
  decided_by_label: null,
  decided_at: null,
  decision_note: null,
};

const SETTING = {
  project: 'billing-api',
  version: '2.7.0',
  consumer: 'Orders UI',
  publish_when: 'tests-pass',
  if_looser: 'publish-notify',
  saved: true,
  saved_at: '2026-11-27T09:00:00Z',
  updated_by_label: 'ada@example.com',
  can_edit: true,
  last_run: {
    outcome: 'published',
    reason: 'Published.',
    consumer_version: '3.4.0+a1c9e02',
    branch: 'main',
    provider: 'Billing Service',
    interactions: 6,
    change: 'unchanged',
    tests_passed: true,
    held_id: null,
  },
  last_run_at: '2026-11-28T08:00:00Z',
};

type Answer = { status: number; body: unknown };
type Call = { url: string; method: string; body: unknown };
let answers: Record<string, (call: Call) => Answer>;
let calls: Call[];
let heldRows: unknown[];

/** REST through the proxies: the longest route key the URL starts with answers. */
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

const PREFILL = {
  project: 'billing-api',
  version: '2.7.0',
  consumer: 'Orders UI',
  consumerVersion: '3.4.0',
  source: 'ci',
};

async function open(query: Record<string, string> = PREFILL) {
  const view = render(<FromMockClient prefill={readFromMockPrefill(query)} />);
  await screen.findByTestId('pfm-ci');
  return view;
}

const settingReads = () => calls.filter((call) => call.url.startsWith(SETTINGS) && call.method === 'GET');
const saves = () => calls.filter((call) => call.url === SETTINGS && call.method === 'PUT');

beforeEach(() => {
  calls = [];
  heldRows = [HELD_ROW];
  answers = {
    '/api/projects': () => ({ status: 200, body: { success: true, projects: fixture.projects } }),
    '/api/versions?': () => ({ status: 200, body: { success: true, versions: fixture.versions } }),
    '/api/pact/pacticipants': () => ({ status: 200, body: { pacticipants: fixture.pacticipants } }),
    [SETTINGS]: (call) =>
      call.method === 'PUT'
        ? { status: 200, body: { ...SETTING, ...(call.body as object), can_edit: true } }
        : { status: 200, body: SETTING },
    [`${HELD}?`]: () => ({ status: 200, body: { held: heldRows, held_count: heldRows.length } }),
    [`${HELD}/${HELD_ID}`]: (call) => {
      if (call.url.endsWith('/approve')) {
        heldRows = [];
        return { status: 200, body: { held: { ...HELD_ROW, status: 'published' }, publish: {} } };
      }
      if (call.url.endsWith('/discard')) {
        heldRows = [];
        return { status: 200, body: { ...HELD_ROW, status: 'discarded' } };
      }
      return { status: 200, body: { ...HELD_ROW, pact: { consumer: { name: 'Orders UI' }, interactions: [] } } };
    },
  };
  as(EDITOR);
  installFetch();
  Object.assign(navigator, { clipboard: { writeText: jest.fn().mockResolvedValue(undefined) } });
});

describe('Keep it current from CI', () => {
  it('opens from ?source=ci with the pipeline line, the policy and the last run, and passes axe', async () => {
    const { container } = await open();
    expect(screen.getByRole('radio', { name: /Keep it current from CI/ })).toBeChecked();
    expect(screen.getByText('Set once')).toBeInTheDocument();
    expect(screen.getByTestId('pfm-ci-snippet')).toHaveTextContent(
      '- run: apiome pact record --mock billing-api/2.7.0 --consumer "Orders UI" --publish -- npm test',
    );
    await waitFor(() =>
      expect(screen.getByTestId('pfm-ci-line')).toHaveTextContent(
        'Last run: main · 3.4.0+a1c9e02 · 6 interactions · unchanged.',
      ),
    );
    expect(settingReads()[0].url).toBe(
      `${SETTINGS}?project=billing-api&version=2.7.0&consumer=Orders+UI`,
    );
    expect(screen.getByLabelText('Publish when')).toHaveValue('tests-pass');
    expect(screen.getByLabelText('If the pact got looser')).toHaveValue('publish-notify');
    expect(screen.queryByTestId('pfm-calls')).not.toBeInTheDocument();
    expect(await screen.findAllByTestId('pfm-held-row')).toHaveLength(1);
    expect(screen.getByTestId('pfm-held')).toHaveTextContent(
      'Orders UI → Billing Service 3.4.1+b2d0f13 on main · mock billing-api/2.7.0 · 1 field no longer expected since 3.4.0+a1c9e02.',
    );
    expect(pageGateViolations(container)).toEqual([]);
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('pact-from-mock-ci', liveMarkup(container.firstElementChild!));
  });

  it('saves a changed choice with the other kept, and shows the settings request', async () => {
    await open();
    await waitFor(() => expect(screen.getByLabelText('If the pact got looser')).toBeEnabled());
    fireEvent.change(screen.getByLabelText('If the pact got looser'), { target: { value: 'hold' } });
    await waitFor(() => expect(saves()).toHaveLength(1));
    expect(saves()[0].body).toEqual({
      project: 'billing-api',
      version: '2.7.0',
      consumer: 'Orders UI',
      publish_when: 'tests-pass',
      if_looser: 'hold',
    });
    await waitFor(() =>
      expect(screen.getByTestId('pfm-ci-line')).toHaveTextContent('Saved. The next CI run uses it.'),
    );
    expect(screen.getByText(/waits here, unpublished/)).toBeInTheDocument();
    const block = screen.getByTestId('pfm-command-block');
    await waitFor(() => expect(block).toHaveTextContent('"if_looser": "hold"'));
    expect(block).toHaveTextContent('pact-recording/settings');
  });

  it('says why a role that cannot edit the policy cannot change it', async () => {
    answers[SETTINGS] = () => ({ status: 200, body: { ...SETTING, can_edit: false } });
    as(VIEWER);
    await open();
    await waitFor(() =>
      expect(screen.getByTestId('pfm-ci-line')).toHaveTextContent('it needs the Pacts edit permission'),
    );
    expect(screen.getByLabelText('Publish when')).toBeDisabled();
    expect(screen.getByLabelText('If the pact got looser')).toBeDisabled();
  });

  it('says the defaults apply until changed, and reports a refused save', async () => {
    answers[SETTINGS] = (call) =>
      call.method === 'PUT'
        ? { status: 403, body: { success: false, error: 'Missing permission: pacts:edit' } }
        : { status: 200, body: { ...SETTING, saved: false, last_run: null } };
    await open();
    await waitFor(() =>
      expect(screen.getByTestId('pfm-ci-line')).toHaveTextContent(
        'No run yet. The first CI run with --publish shows here. The defaults apply until you change them.',
      ),
    );
    fireEvent.change(screen.getByLabelText('Publish when'), { target: { value: 'always' } });
    await waitFor(() =>
      expect(screen.getByTestId('pfm-ci-line')).toHaveTextContent('Missing permission: pacts:edit'),
    );
  });

  it('asks for the mock and the consumer before reading the policy, and still lists held pacts', async () => {
    await open({ source: 'ci' });
    expect(screen.getByTestId('pfm-ci-line')).toHaveTextContent('Choose the mock');
    expect(await screen.findAllByTestId('pfm-held-row')).toHaveLength(1);
    expect(settingReads()).toHaveLength(0);
  });

  it('says when nothing is held', async () => {
    heldRows = [];
    await open();
    expect(await screen.findByTestId('pfm-held-empty')).toHaveTextContent('Nothing is held.');
  });
});

describe('a held pact', () => {
  it('reviews the changes and the JSON, then publishes exactly it', async () => {
    await open();
    fireEvent.click(await screen.findByRole('button', { name: 'Review' }));
    const dialog = await screen.findByTestId('pfm-held-review');
    expect(within(dialog).getByTestId('pfm-held-changes')).toHaveTextContent('$.phone');
    expect(within(dialog).getByText(/Looser than before in one place/)).toBeInTheDocument();
    await waitFor(() => expect(within(dialog).getByTestId('pfm-held-approve')).toBeEnabled());
    expect(await axe(dialog, AXE_OPTIONS)).toHaveNoViolations();
    fireEvent.click(within(dialog).getByTestId('pfm-held-approve'));
    expect(await screen.findByTestId('pfm-held-done')).toHaveTextContent(
      'Published Orders UI 3.4.1+b2d0f13’s pact with Billing Service, exactly as recorded.',
    );
    expect(calls.some((call) => call.url === `${HELD}/${HELD_ID}/approve` && call.method === 'POST')).toBe(true);
    expect(await screen.findByTestId('pfm-held-empty')).toBeInTheDocument();
  });

  it('discards with the note', async () => {
    await open();
    fireEvent.click(await screen.findByRole('button', { name: 'Review' }));
    const dialog = await screen.findByTestId('pfm-held-review');
    fireEvent.change(within(dialog).getByLabelText('Why discard it (optional)'), {
      target: { value: 'The field moved to v2' },
    });
    fireEvent.click(within(dialog).getByTestId('pfm-held-discard'));
    expect(await screen.findByTestId('pfm-held-done')).toHaveTextContent('It is kept, marked discarded.');
    const discard = calls.find((call) => call.url === `${HELD}/${HELD_ID}/discard`);
    expect(discard?.body).toEqual({ note: 'The field moved to v2' });
  });

  it('keeps the dialog open with the reason when the publish is refused', async () => {
    answers[`${HELD}/${HELD_ID}/approve`] = () => ({
      status: 409,
      body: { success: false, error: 'This pact was already published; it is no longer held.' },
    });
    await open();
    fireEvent.click(await screen.findByRole('button', { name: 'Review' }));
    const dialog = await screen.findByTestId('pfm-held-review');
    await waitFor(() => expect(within(dialog).getByTestId('pfm-held-approve')).toBeEnabled());
    fireEvent.click(within(dialog).getByTestId('pfm-held-approve'));
    expect(await within(dialog).findByTestId('pfm-held-problem')).toHaveTextContent('already published');
    expect(screen.queryByTestId('pfm-held-done')).not.toBeInTheDocument();
  });

  it('cannot be published or discarded by a role without the permissions', async () => {
    as(VIEWER);
    await open();
    fireEvent.click(await screen.findByRole('button', { name: 'Review' }));
    const dialog = await screen.findByTestId('pfm-held-review');
    await waitFor(() =>
      expect(within(dialog).getByText(/publishing needs the Pacts create permission/)).toBeInTheDocument(),
    );
    expect(within(dialog).getByTestId('pfm-held-approve')).toBeDisabled();
    expect(within(dialog).getByTestId('pfm-held-discard')).toBeDisabled();
  });
});
