/**
 * **Generate a pact from a mock** — PFX-9.3 (#7321), `/ade/dashboard/pacts/from-mock`.
 *
 * * the page: three sections, the aside, one primary and one secondary header action; axe passes;
 * * record → review → publish: starting watches the capture session, its calls are generated into a
 *   pact, the table carries a reason on every row, the review shows the changes first and the JSON
 *   second, and publishing goes through the Publish page's route and links to the matrix;
 * * every state of the mockup's **Notes → States**: mock off (with the switch inline), waiting for
 *   the first call, only off-spec calls, field usage unknown, capture expired;
 * * strictness presets, overrides and unticked interactions are sent to the generation;
 * * every failure path: a refused mock switch, an unreadable session list, a refused generation, a
 *   provider that must be named, a refused *Start clean*, capture URL and publish, a read-only role.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `pact-from-mock` and
 * `pact-from-mock-review`.
 */

import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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
import { POLL_MS, readFromMockPrefill } from '../lib/pact-from-mock';
import { countHeaderActions, pageGateViolations } from './helpers/page-gates';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const EDITOR = { is_admin: false, permissions: ['pacts:view', 'pacts:create', 'versions:view'] };
const VIEWER = { is_admin: false, permissions: ['pacts:view', 'versions:view'] };
const [BILLING] = fixture.projects;
const [LIVE, DRAFT] = fixture.versions;
const SESSION = fixture.sessions.sessions[0];
const GENERATE = '/api/pact/from-mock/generate';
const SESSIONS = '/api/pact/from-mock/sessions';

type Answer = { status: number; body: unknown };
type Call = { url: string; method: string; body: unknown };
let answers: Record<string, (call: Call) => Answer>;
let calls: Call[];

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

/** The generation with parts of its report replaced. */
function generated(report: Record<string, unknown> = {}, pact: unknown = fixture.generated.pact) {
  return { pact, report: { ...fixture.generated.report, ...report } };
}

const generations = () => calls.filter((call) => call.url === GENERATE);
const lastGeneration = () => generations().at(-1)?.body as Record<string, unknown>;

const PREFILL = {
  project: 'billing-api',
  version: '2.7.0',
  consumer: 'Orders UI',
  consumerVersion: '3.4.0',
};

/** Render the page pre-filled and wait until the mock's versions are read. */
async function open(query: Record<string, string> = PREFILL) {
  const view = render(<FromMockClient prefill={readFromMockPrefill(query)} />);
  if (query.project && query.version) {
    await waitFor(() =>
      expect(screen.getByTestId('pfm-mock-url')).not.toHaveTextContent(
        'The mock’s address appears here.',
      ),
    );
  }
  return view;
}

/** Start recording and wait for the first generation's table. */
async function record() {
  fireEvent.click(screen.getByTestId('pfm-start'));
  return screen.findByTestId('pfm-calls');
}

beforeEach(() => {
  calls = [];
  answers = {
    '/api/projects': () => ({ status: 200, body: { success: true, projects: fixture.projects } }),
    '/api/versions?': () => ({ status: 200, body: { success: true, versions: fixture.versions } }),
    '/api/pact/pacticipants': () => ({ status: 200, body: { pacticipants: fixture.pacticipants } }),
    '/api/pact/environments': () => ({
      status: 200,
      body: { environments: [{ name: 'production', production: true }] },
    }),
    [SESSIONS]: () => ({ status: 200, body: fixture.sessions }),
    [GENERATE]: () => ({ status: 200, body: fixture.generated }),
  };
  as(EDITOR);
  installFetch();
  Object.assign(navigator, { clipboard: { writeText: jest.fn().mockResolvedValue(undefined) } });
});

afterEach(() => {
  jest.useRealTimers();
});

describe('the page', () => {
  it('draws the three sections and the aside before anything is recorded, and passes axe', async () => {
    const { container } = await open();
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(
      'Generate a pact from a mock',
    );
    expect(
      screen.getAllByRole('heading', { level: 2 }).map((heading) => heading.textContent),
    ).toEqual([
      expect.stringContaining('Where the interactions come from'),
      expect.stringContaining('Captured calls'),
      expect.stringContaining('How strict the pact should be'),
      'The pact so far',
    ]);
    expect(screen.getByLabelText('Mock — project')).toHaveValue('billing-api');
    expect(screen.getByLabelText('Mock — version')).toHaveValue('2.7.0');
    expect(screen.getByTestId('pfm-mock-url')).toHaveTextContent(LIVE.mockBaseUrl as string);
    expect(screen.getByTestId('pfm-captured-empty')).toHaveTextContent('Nothing recorded yet.');
    expect(screen.getByTestId('pfm-so-far-empty')).toBeInTheDocument();
    expect(screen.getByTestId('pfm-review-open')).toBeDisabled();
    expect(screen.queryByTestId('pfm-status')).toBeNull();
    // No session is read and nothing is generated until recording starts.
    expect(calls.some((call) => call.url.startsWith(SESSIONS) || call.url === GENERATE)).toBe(
      false,
    );

    const header = container.querySelector('[data-testid="page-header"]')!;
    // Serve pacts as a mock (PFX-9.7) and Other ways to publish: DESIGN.md §5.3 allows two.
    expect(countHeaderActions(header)).toEqual({
      primary: 1,
      secondary: 2,
      overflow: 0,
      selects: [],
    });
    expect(pageGateViolations(container)).toEqual([]);
    expect(screen.getByTestId('pacts-tabs')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Other ways to publish' })).toHaveAttribute(
      'href',
      '/ade/dashboard/pacts/publish',
    );
    // The block opens on `apiome pact record` (PFX-9.4) for the chosen mock and consumer.
    const block = screen.getByTestId('pfm-command-block');
    expect(block).toHaveTextContent('apiome pact record');
    expect(block).toHaveTextContent(`--mock ${BILLING.slug}/`);
    expect(block).toHaveTextContent('-- npm test');
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
  });

  it('reports what in the address it cannot use', async () => {
    await open({ ...PREFILL, tenant: 'other' });
    expect(await screen.findByTestId('pfm-status')).toHaveTextContent(
      'The address has tenant, which this page does not read.',
    );
  });

  it('refuses to start without a mock, or with a name the mock would not record', async () => {
    await open({});
    fireEvent.click(screen.getByTestId('pfm-start'));
    expect(screen.getByTestId('pfm-start-problem')).toHaveTextContent('Choose the mock');
    expect(calls.some((call) => call.url.startsWith(SESSIONS))).toBe(false);
  });

  it('names the missing consumer version before any call is made', async () => {
    await open({ ...PREFILL, consumerVersion: '' });
    fireEvent.click(screen.getByTestId('pfm-start'));
    expect(screen.getByTestId('pfm-start-problem')).toHaveTextContent('Give the consumer version.');
    fireEvent.change(screen.getByLabelText('Consumer version'), { target: { value: ' 3.4.0' } });
    fireEvent.click(screen.getByTestId('pfm-start'));
    expect(screen.getByTestId('pfm-start-problem')).toHaveTextContent(
      'has a space at its start or end',
    );
    expect(calls.some((call) => call.url.startsWith(SESSIONS))).toBe(false);
  });
});

describe('record → review → publish', () => {
  it('records, groups the calls with a reason on every row, and fills the aside', async () => {
    const { container } = await open();
    const table = await record();

    // The session of this mock version, consumer and consumer version — and only it.
    const listed = calls.find((call) => call.url.startsWith(SESSIONS))!;
    expect(new URL(listed.url, 'http://x').searchParams.toString()).toBe(
      'project=billing-api&version=2.7.0&consumer=Orders+UI',
    );
    expect(lastGeneration()).toEqual({
      session: SESSION.id,
      matching: 'type',
      fields: 'all',
      overrides: [],
      leave_out: [],
    });

    expect(screen.getByTestId('pfm-snippet')).toHaveTextContent(`API_BASE_URL=${LIVE.mockBaseUrl}`);
    expect(screen.getByTestId('pfm-snippet')).toHaveTextContent('X-Api-Key: <an API key of this workspace>');
    expect(screen.getByTestId('pfm-snippet')).toHaveTextContent('X-Mock-Capture: Orders UI@3.4.0');
    expect(screen.getByTestId('pfm-counter')).toHaveTextContent('Recording for 00:00 · 23 calls');
    expect(screen.getByTestId('pfm-captured-count')).toHaveTextContent('23 calls → 6 distinct');

    const rows = within(table).getAllByTestId('pfm-call-row');
    expect(rows).toHaveLength(6);
    for (const row of rows)
      expect(within(row).getByTestId('pfm-call-reason').textContent).not.toBe('');
    expect(rows[0]).toHaveTextContent(
      '3 paths merged into one interaction · Answered from the spec · 1 field left out',
    );
    expect(rows[1]).toHaveTextContent('State from X-Mock-Scenario');
    expect(rows[1]).toHaveTextContent('scenario: not-found');
    expect(rows[3]).toHaveTextContent('Stateful: answered from the X-Mock-Session');
    expect(rows[3]).toHaveTextContent('“a resource exists at /customers/{id}”');
    // What the pact cannot use is listed, grouped, with why — and cannot be ticked.
    expect(rows[4]).toHaveTextContent('Injected by chaos mode');
    expect(rows[4]).toHaveTextContent('chaos');
    expect(within(rows[4]).getByRole('checkbox')).toBeDisabled();
    expect(within(rows[4]).getByRole('checkbox')).not.toBeChecked();
    expect(rows[4].lastElementChild).toHaveTextContent('2');
    expect(rows[5]).toHaveTextContent('Nothing in the spec matched this call');

    expect(screen.getByTestId('pfm-pair')).toHaveTextContent('Orders UI → Billing Service');
    expect(screen.getByTestId('pfm-usage')).toHaveTextContent(
      '3 of 12 operations · 9 of 31 response fields',
    );
    expect(screen.getByRole('progressbar', { name: '3 of 12 operations used' })).toHaveAttribute(
      'value',
      '25',
    );
    expect(screen.getByTestId('pfm-against-mocked')).toHaveTextContent('2.7.0 — the mocked spec');
    expect(screen.getByTestId('pfm-redactions')).toHaveTextContent('GET /customers/{id} → $.email');
    expect(screen.getByTestId('pfm-redactions')).toHaveTextContent('Removed');
    expect(screen.getByTestId('pfm-review-open')).toBeEnabled();
    expect(screen.queryByTestId('pfm-status')).toBeNull();
    // The mock and the consumer cannot change under a recording.
    expect(screen.getByLabelText('Consumer')).toBeDisabled();

    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('pact-from-mock', liveMarkup(container.firstElementChild!));
  });

  it('copies the set-up, stops and records more', async () => {
    await open();
    await record();
    fireEvent.click(screen.getByTestId('pfm-copy'));
    await waitFor(() => expect(screen.getByTestId('pfm-copy')).toHaveTextContent('Copied'));
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
      expect.stringContaining('X-Mock-Capture: Orders UI@3.4.0'),
    );

    const before = calls.filter((call) => call.url.startsWith(SESSIONS)).length;
    fireEvent.click(screen.getByTestId('pfm-stop'));
    expect(screen.getByTestId('pfm-counter')).toHaveTextContent('Stopped after');
    await waitFor(() =>
      expect(calls.filter((call) => call.url.startsWith(SESSIONS)).length).toBe(before + 1),
    );
    expect(screen.getByLabelText('Consumer')).toBeEnabled();
    fireEvent.click(screen.getByTestId('pfm-resume'));
    expect(screen.getByTestId('pfm-counter')).toHaveTextContent('Recording for');
  });

  it('watches the session while it records and regenerates when calls arrive', async () => {
    let count = 0;
    answers[SESSIONS] = () => ({
      status: 200,
      body: { ...fixture.sessions, sessions: count ? [{ ...SESSION, call_count: count }] : [] },
    });
    jest.useFakeTimers();
    await open();
    await act(async () => {
      fireEvent.click(screen.getByTestId('pfm-start'));
    });
    expect(screen.getByTestId('pfm-status')).toHaveAttribute('data-state', 'waiting');
    expect(generations()).toHaveLength(0);

    count = 5;
    await act(async () => {
      jest.advanceTimersByTime(POLL_MS);
    });
    await act(async () => {});
    expect(generations()).toHaveLength(1);
    expect(screen.getByTestId('pfm-counter')).toHaveTextContent('00:05 · 5 calls');

    // The same count again generates nothing; a new call does.
    await act(async () => {
      jest.advanceTimersByTime(POLL_MS);
    });
    expect(generations()).toHaveLength(1);
    count = 6;
    await act(async () => {
      jest.advanceTimersByTime(POLL_MS);
    });
    await act(async () => {});
    expect(generations()).toHaveLength(2);
  });

  it('reviews the changes first and the JSON second, then publishes and links to the matrix', async () => {
    answers['/api/pact/publish'] = () => ({
      status: 200,
      body: {
        notices: [
          {
            type: 'success',
            text: 'Pact successfully published for Orders UI version 3.4.0 and provider Billing Service.',
          },
        ],
        _links: { 'pb:contracts': [{ pactVersionSha: 'aaaa0' }] },
      },
    });
    await open();
    await record();
    fireEvent.click(screen.getByTestId('pfm-review-open'));
    const dialog = await screen.findByTestId('pfm-review');
    expect(dialog).toHaveTextContent(
      'Orders UI 3.4.0 → Billing Service · 4 interactions · from capture Orders UI@3.4.0',
    );
    const tabs = within(dialog).getAllByRole('tab');
    expect(tabs.map((tab) => tab.textContent)).toEqual([
      'Changes since the last pact',
      'Pact JSON',
    ]);
    expect(tabs[0]).toHaveAttribute('aria-selected', 'true');
    const changes = within(dialog).getByTestId('pfm-changes');
    expect(changes).toHaveTextContent('New GET /invoices/{id} returns 404 given not-found');
    expect(changes).toHaveTextContent(
      'No longer needed $.phone on GET /customers/{id} returns 200',
    );
    expect(changes).toHaveTextContent('2 interactions unchanged');
    expect(within(dialog).getByTestId('pfm-looser')).toHaveTextContent(
      'Looser than before in one place',
    );
    expect(await axe(document.body, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('pact-from-mock-review', liveMarkup(dialog));

    fireEvent.mouseDown(tabs[1]);
    expect(await within(dialog).findByTestId('pfm-json')).toHaveTextContent('"pactSpecification"');

    fireEvent.change(within(dialog).getByLabelText('Branch (optional)'), {
      target: { value: 'main' },
    });
    fireEvent.click(within(dialog).getByTestId('pfm-publish'));
    const result = await screen.findByTestId('ppub-result');
    const sent = calls.find((call) => call.url === '/api/pact/publish')!.body as {
      consumerName: string;
      version: string;
      branch: string;
      pacts: Array<{ providerName: string; pact: string }>;
    };
    expect(sent).toMatchObject({ consumerName: 'Orders UI', version: '3.4.0', branch: 'main' });
    expect(sent.pacts).toHaveLength(1);
    expect(sent.pacts[0].providerName).toBe('Billing Service');
    expect(JSON.parse(sent.pacts[0].pact)).toEqual(fixture.generated.pact);
    expect(result).toHaveTextContent('1 pact published');
    const matrix = within(result).getByTestId('ppub-result-matrix');
    expect(matrix).toHaveTextContent('See it in the matrix');
    const href = new URL(matrix.getAttribute('href')!, 'http://x');
    expect(href.pathname).toBe('/ade/dashboard/pacts/matrix');
    expect(href.searchParams.get('q[0][pacticipant]')).toBe('Orders UI');
    expect(href.searchParams.get('q[0][version]')).toBe('3.4.0');
    expect(screen.queryByTestId('pfm-review')).toBeNull();
  });

  it('downloads the pact as a file', async () => {
    const createObjectURL = jest.fn(() => 'blob:pact');
    Object.assign(URL, { createObjectURL, revokeObjectURL: jest.fn() });
    const click = jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    await open();
    await record();
    fireEvent.click(screen.getByTestId('pfm-review-open'));
    fireEvent.click(await screen.findByTestId('pfm-download'));
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(click).toHaveBeenCalledTimes(1);
    click.mockRestore();
  });

  it('keeps the dialog open and says why when the publish is refused', async () => {
    answers['/api/pact/publish'] = () => ({
      status: 409,
      body: { success: false, error: 'Orders UI 3.4.0 already published a different pact' },
    });
    await open();
    await record();
    fireEvent.click(screen.getByTestId('pfm-review-open'));
    fireEvent.click(await screen.findByTestId('pfm-publish'));
    expect(await screen.findByTestId('pfm-review-problem')).toHaveTextContent(
      'already published a different pact',
    );
    expect(screen.getByTestId('pfm-review')).toBeInTheDocument();
    expect(screen.queryByTestId('ppub-result')).toBeNull();
  });

  it('does not publish a pact over the limit, or for a role without pacts:create', async () => {
    answers[GENERATE] = () => ({
      status: 200,
      body: generated({
        publish_problem: 'The pact is 9000000 bytes, over the publish limit of 8388608.',
      }),
    });
    await open();
    await record();
    fireEvent.click(screen.getByTestId('pfm-review-open'));
    expect(await screen.findByTestId('pfm-review-blocked')).toHaveTextContent(
      'over the publish limit',
    );
    expect(screen.getByTestId('pfm-publish')).toBeDisabled();
  });

  it('lets a read-only role review and download, and says why it cannot publish', async () => {
    as(VIEWER);
    await open();
    await record();
    fireEvent.click(screen.getByTestId('pfm-review-open'));
    await waitFor(() =>
      expect(screen.getByTestId('pfm-review-blocked')).toHaveTextContent(
        'Your role cannot publish pacts',
      ),
    );
    expect(screen.getByTestId('pfm-publish')).toBeDisabled();
    expect(screen.getByTestId('pfm-download')).toBeEnabled();
    expect(calls.some((call) => call.url === '/api/pact/publish')).toBe(false);
  });

  it('compares the pact with the provider’s main branch, what is deployed and the latest draft', async () => {
    answers['/api/pact/publish/compare'] = () => ({
      status: 422,
      body: { success: false, error: 'Billing Service has no contract to compare with' },
    });
    await open();
    await record();
    fireEvent.click(screen.getByTestId('pfm-compare'));
    await waitFor(() =>
      expect(calls.some((call) => call.url === '/api/pact/publish/compare')).toBe(true),
    );
    expect(calls.find((call) => call.url === '/api/pact/publish/compare')!.body).toEqual({
      pact: fixture.generated.pact,
      against: ['main', 'deployed:production', 'draft:latest'],
    });
    expect(await screen.findByText(/no contract to compare with/)).toBeInTheDocument();
  });
});

describe('states', () => {
  it('mock off: says so, offers the switch inline and turns the mock on', async () => {
    answers['/api/versions/'] = () => ({
      status: 200,
      body: {
        success: true,
        version: {
          ...DRAFT,
          mockEnabled: true,
          mockPrivate: true,
          mockBaseUrl: 'https://mock.apiome.dev/acme/billing-api/2.8.0-rc1',
        },
      },
    });
    await open({ ...PREFILL, version: '2.8.0-rc1' });
    const status = screen.getByTestId('pfm-status');
    expect(status).toHaveAttribute('data-state', 'mock-off');
    expect(status).toHaveTextContent(
      'Turn on the hosted mock for Billing API 2.8.0-rc1 to record against it.',
    );
    fireEvent.click(screen.getByTestId('pfm-start'));
    expect(screen.getByTestId('pfm-start-problem')).toHaveTextContent(
      'Turn on the hosted mock for Billing API 2.8.0-rc1 first.',
    );

    fireEvent.click(within(status).getByRole('switch', { name: 'Hosted mock' }));
    await waitFor(() =>
      expect(screen.getByTestId('pfm-mock-url')).toHaveTextContent(
        'https://mock.apiome.dev/acme/billing-api/2.8.0-rc1',
      ),
    );
    expect(calls.find((call) => call.method === 'PUT')).toMatchObject({
      url: `/api/versions/${DRAFT.id}/mock`,
      body: { projectId: BILLING.id, enabled: true },
    });
    // A draft's mock is private: the page says a key is needed too.
    expect(screen.getByTestId('pfm-status')).toHaveAttribute('data-state', 'private');
  });

  it('mock off: keeps the state and shows the refusal when the switch is not allowed', async () => {
    answers['/api/versions/'] = () => ({
      status: 403,
      body: {
        success: false,
        error: 'Only the version creator or a tenant administrator can change mock settings',
      },
    });
    await open({ ...PREFILL, version: '2.8.0-rc1' });
    fireEvent.click(screen.getByRole('switch', { name: 'Hosted mock' }));
    await waitFor(() =>
      expect(screen.getByTestId('pfm-status')).toHaveTextContent(
        'Only the version creator or a tenant administrator',
      ),
    );
    expect(screen.getByTestId('pfm-mock-url')).toHaveTextContent(
      'The hosted mock is off for this version.',
    );
  });

  it('waiting for the first call: says what to check and generates nothing', async () => {
    answers[SESSIONS] = () => ({ status: 200, body: { ...fixture.sessions, sessions: [] } });
    await open();
    fireEvent.click(screen.getByTestId('pfm-start'));
    const status = await screen.findByTestId('pfm-status');
    expect(status).toHaveAttribute('data-state', 'waiting');
    expect(status).toHaveTextContent(
      'Waiting for the first call. Check the URL, the X-Mock-Capture header and the API key.',
    );
    expect(screen.getByTestId('pfm-captured-empty')).toHaveTextContent('No calls yet.');
    expect(generations()).toHaveLength(0);
    expect(screen.getByTestId('pfm-review-open')).toBeDisabled();
  });

  it('only off-spec calls: says there is nothing to put in a pact and still lists the calls', async () => {
    answers[GENERATE] = () => ({
      status: 200,
      body: generated(
        {
          interactions: [],
          spec_usage: null,
          spec_check: null,
          previous: null,
          empty_reason: 'Nothing here matches the spec, so there is nothing to put in a pact.',
          excluded: fixture.generated.report.excluded.slice(2),
        },
        null,
      ),
    });
    await open();
    const table = await record();
    const status = screen.getByTestId('pfm-status');
    expect(status).toHaveAttribute('data-state', 'off-spec');
    expect(status).toHaveTextContent(
      'Nothing here matches the spec, so there is nothing to put in a pact.',
    );
    expect(within(table).getAllByTestId('pfm-call-row')).toHaveLength(1);
    expect(table).toHaveTextContent('/health');
    expect(screen.getByTestId('pfm-review-open')).toBeDisabled();
    expect(screen.getByTestId('pfm-so-far-empty')).toBeInTheDocument();
  });

  it('field usage unknown: Only what was read is disabled and says why, and so is Loose', async () => {
    await open();
    const fields = screen.getByTestId('pfm-fields');
    expect(within(fields).getByRole('radio', { name: 'Only what was read' })).toBeDisabled();
    expect(within(fields).getByRole('radio', { name: 'All returned' })).toBeChecked();
    expect(screen.getByTestId('pfm-fields-hint')).toHaveTextContent(
      'Only what was read is not available: needs field-usage reports',
    );
    expect(
      within(screen.getByTestId('pfm-preset')).getByRole('radio', { name: 'Loose' }),
    ).toBeDisabled();
  });

  it('field usage reported: Loose and Only what was read send fields read, and say what had no report', async () => {
    const reported = {
      ...SESSION,
      field_usage: { operations: 1, reports: 4, last_reported_at: null },
    };
    answers[SESSIONS] = () => ({
      status: 200,
      body: { ...fixture.sessions, sessions: [reported] },
    });
    answers[GENERATE] = (call) => {
      const read = (call.body as { fields?: string }).fields === 'read';
      const interactions = (
        fixture.generated.report.interactions as Array<Record<string, unknown>>
      ).map((row, index) => ({ ...row, fields: read && index === 0 ? 'read' : 'all' }));
      return {
        status: 200,
        body: generated({
          fields: read ? 'read' : 'all',
          field_usage: {
            available: true,
            operations: 1,
            reports: 4,
            sources: ['sdk'],
            unmatched: [],
          },
          interactions,
        }),
      };
    };
    await open();
    await record();
    const fields = screen.getByTestId('pfm-fields');
    const loose = within(screen.getByTestId('pfm-preset')).getByRole('radio', { name: 'Loose' });
    await waitFor(() =>
      expect(within(fields).getByRole('radio', { name: 'Only what was read' })).toBeEnabled(),
    );
    expect(loose).toBeEnabled();
    expect(screen.getByTestId('pfm-fields-hint')).toHaveTextContent(
      'Field-usage reports are in: 1 operation',
    );

    fireEvent.click(loose);
    await waitFor(() => expect(lastGeneration().fields).toBe('read'));
    expect(lastGeneration().matching).toBe('type');
    expect(within(fields).getByRole('radio', { name: 'Only what was read' })).toBeChecked();
    expect(loose).toBeChecked();
    const others = fixture.generated.report.interactions.length - 1;
    if (others > 0)
      await waitFor(() =>
        expect(screen.getByTestId('pfm-fields-hint')).toHaveTextContent(
          'no report and keep every field',
        ),
      );

    fireEvent.click(within(fields).getByRole('radio', { name: 'All returned' }));
    await waitFor(() => expect(lastGeneration().fields).toBe('all'));
    expect(
      within(screen.getByTestId('pfm-preset')).getByRole('radio', { name: 'Balanced' }),
    ).toBeChecked();
  });

  it('capture expired: a generation that finds no session says the calls are gone', async () => {
    answers[GENERATE] = () => ({
      status: 404,
      body: {
        success: false,
        error: `No capture session ${SESSION.id}.`,
        code: 'capture-session-not-found',
      },
    });
    await open();
    fireEvent.click(screen.getByTestId('pfm-start'));
    await waitFor(() =>
      expect(screen.getByTestId('pfm-status')).toHaveAttribute('data-state', 'expired'),
    );
    expect(screen.getByTestId('pfm-status')).toHaveTextContent(
      'This session’s calls are gone (kept 7 days).',
    );
    expect(screen.getByTestId('pfm-captured-empty')).toHaveTextContent(
      'This session’s calls are gone.',
    );
    expect(screen.getByTestId('pfm-counter')).toHaveTextContent('Stopped after');
    expect(screen.getByTestId('pfm-review-open')).toBeDisabled();
  });

  it('capture expired: a session that stops being listed while it is watched', async () => {
    let listed = true;
    answers[SESSIONS] = () => ({
      status: 200,
      body: { ...fixture.sessions, sessions: listed ? [SESSION] : [] },
    });
    await open();
    await record();
    listed = false;
    fireEvent.click(screen.getByTestId('pfm-stop'));
    await waitFor(() =>
      expect(screen.getByTestId('pfm-status')).toHaveAttribute('data-state', 'expired'),
    );
    expect(screen.queryByTestId('pfm-calls')).toBeNull();
  });
});

describe('what goes into the pact', () => {
  it('leaves an unticked interaction out, lists it with the reason, and takes it back', async () => {
    const [kept, dropped] = fixture.generated.report.interactions;
    answers[GENERATE] = (call) => {
      const out = (call.body as { leave_out: string[] }).leave_out;
      const report = fixture.generated.report;
      return {
        status: 200,
        body: generated({
          interactions: report.interactions.filter((row) => !out.includes(row.description)),
          left_out_interactions: report.interactions
            .filter((row) => out.includes(row.description))
            .map((row) => ({ ...row, reason: 'Left out by request.' })),
        }),
      };
    };
    await open();
    const table = await record();
    fireEvent.click(
      within(table).getByRole('checkbox', { name: /Include GET \/invoices\/\{id\} returning 404/ }),
    );
    await waitFor(() => expect(lastGeneration().leave_out).toEqual([dropped.description]));
    await waitFor(() =>
      expect(screen.getAllByTestId('pfm-call-row')[3]).toHaveTextContent('Left out by request.'),
    );
    const row = screen.getAllByTestId('pfm-call-row')[3];
    expect(within(row).getByRole('checkbox')).not.toBeChecked();
    expect(within(row).getByRole('checkbox')).toBeEnabled();
    expect(screen.getAllByTestId('pfm-call-row')[0]).toHaveTextContent(
      kept.operation.split(' ')[1],
    );

    fireEvent.click(within(row).getByRole('checkbox'));
    await waitFor(() => expect(lastGeneration().leave_out).toEqual([]));

    // Include all: off leaves every interaction out; on brings them back.
    await waitFor(() =>
      expect(screen.getByRole('checkbox', { name: 'Include every interaction' })).toBeChecked(),
    );
    fireEvent.click(screen.getByRole('checkbox', { name: 'Include every interaction' }));
    await waitFor(() => expect(lastGeneration().leave_out).toHaveLength(4));
    await waitFor(() =>
      expect(screen.getByRole('checkbox', { name: 'Include every interaction' })).not.toBeChecked(),
    );
    fireEvent.click(screen.getByRole('checkbox', { name: 'Include every interaction' }));
    await waitFor(() => expect(lastGeneration().leave_out).toEqual([]));
  });

  it('sends the strictness: Strict is from the spec, Exact has no preset', async () => {
    await open();
    await record();
    const preset = screen.getByTestId('pfm-preset');
    expect(within(preset).getByRole('radio', { name: 'Balanced' })).toBeChecked();
    fireEvent.click(within(preset).getByRole('radio', { name: 'Strict' }));
    await waitFor(() => expect(lastGeneration().matching).toBe('spec'));
    expect(screen.getByTestId('pfm-matching-hint')).toHaveTextContent(
      'formats (uuid, date-time, date) and patterns',
    );

    fireEvent.click(
      within(screen.getByTestId('pfm-matching')).getByRole('radio', { name: 'Exact' }),
    );
    await waitFor(() => expect(lastGeneration().matching).toBe('exact'));
    for (const name of ['Balanced', 'Strict'])
      expect(within(preset).getByRole('radio', { name })).not.toBeChecked();
  });

  it('adds an override, says when it did not apply, and removes it', async () => {
    answers[GENERATE] = (call) => ({
      status: 200,
      body: generated({
        overrides: (call.body as { overrides: Array<Record<string, string>> }).overrides.map(
          (override) => ({
            ...override,
            applied_to: [],
            not_applied: [
              {
                interaction: 'POST /invoices returns 201',
                reason: 'The captured value is not a UUID.',
              },
            ],
          }),
        ),
      }),
    });
    await open();
    await record();
    fireEvent.click(screen.getByTestId('pfm-override-open'));
    const form = screen.getByTestId('pfm-override-form');
    fireEvent.click(within(form).getByTestId('pfm-override-add'));
    expect(screen.getByTestId('pfm-override-problem')).toHaveTextContent(
      'Give the field, e.g. $.id.',
    );
    fireEvent.change(within(form).getByLabelText('Response field'), { target: { value: 'id' } });
    fireEvent.click(within(form).getByTestId('pfm-override-add'));
    expect(screen.getByTestId('pfm-override-problem')).toHaveTextContent(
      'A field path starts with $',
    );
    expect(generations()).toHaveLength(1);

    fireEvent.change(within(form).getByLabelText('Operation'), {
      target: { value: 'POST /invoices' },
    });
    fireEvent.change(within(form).getByLabelText('Response field'), { target: { value: '$.id' } });
    fireEvent.click(within(form).getByTestId('pfm-override-add'));
    await waitFor(() =>
      expect(lastGeneration().overrides).toEqual([
        { interaction: 'POST /invoices', path: '$.id', match: 'uuid' },
      ]),
    );
    const list = await screen.findByTestId('pfm-overrides');
    await waitFor(() =>
      expect(list).toHaveTextContent('Not applied: The captured value is not a UUID.'),
    );

    fireEvent.click(
      within(list).getByRole('button', { name: 'Remove the override on $.id of POST /invoices' }),
    );
    await waitFor(() => expect(lastGeneration().overrides).toEqual([]));
    expect(screen.queryByTestId('pfm-overrides')).toBeNull();
  });

  it('asks for the provider when the mocked project does not name one, then sends it', async () => {
    answers[GENERATE] = (call) =>
      (call.body as { provider?: string }).provider
        ? { status: 200, body: fixture.generated }
        : {
            status: 422,
            body: {
              success: false,
              error:
                "No pacticipant is bound to the mocked project; name the provider with 'provider'.",
              code: 'pact-generate-provider-unknown',
            },
          };
    await open();
    fireEvent.click(screen.getByTestId('pfm-start'));
    await waitFor(() =>
      expect(screen.getByTestId('pfm-provider-hint')).toHaveTextContent(
        'No pacticipant is bound to the mocked project',
      ),
    );
    expect(screen.getByTestId('pfm-captured-empty')).toHaveTextContent(
      'the pact needs its provider',
    );
    expect(screen.getByLabelText('Provider (optional)')).toHaveAttribute('aria-invalid', 'true');

    fireEvent.change(screen.getByLabelText('Provider (optional)'), {
      target: { value: ' Billing Service ' },
    });
    fireEvent.blur(screen.getByLabelText('Provider (optional)'));
    await screen.findByTestId('pfm-calls');
    expect(lastGeneration().provider).toBe('Billing Service');
    expect(screen.getByTestId('pfm-provider-hint')).toHaveTextContent(
      'Leave empty when one pacticipant is linked',
    );
  });
});

describe('failure paths', () => {
  it('shows a session list that cannot be read, and recovers on the next read', async () => {
    let fail = true;
    answers[SESSIONS] = () =>
      fail
        ? { status: 403, body: { success: false, error: 'Missing permission pacts:view' } }
        : { status: 200, body: fixture.sessions };
    await open();
    fireEvent.click(screen.getByTestId('pfm-start'));
    await waitFor(() =>
      expect(screen.getByTestId('pfm-status')).toHaveAttribute('data-state', 'error'),
    );
    expect(screen.getByTestId('pfm-status')).toHaveTextContent('Missing permission pacts:view');
    fail = false;
    fireEvent.click(screen.getByTestId('pfm-stop'));
    await screen.findByTestId('pfm-calls');
    expect(screen.queryByTestId('pfm-status')).toBeNull();
  });

  it('shows a refused generation (the budget) and keeps the last pact', async () => {
    await open();
    await record();
    answers[GENERATE] = () => ({
      status: 429,
      body: {
        success: false,
        error: 'this workspace may generate 60 pacts per 60 seconds',
        code: 'pact-generate-rate-limited',
      },
    });
    fireEvent.click(
      within(screen.getByTestId('pfm-preset')).getByRole('radio', { name: 'Strict' }),
    );
    await waitFor(() =>
      expect(screen.getByTestId('pfm-status')).toHaveTextContent(
        'this workspace may generate 60 pacts per 60 seconds',
      ),
    );
    expect(screen.getByTestId('pfm-calls')).toBeInTheDocument();
  });

  it('offers Start clean for calls captured earlier, and shows its refusal', async () => {
    let refuse = true;
    answers[`${SESSIONS}/`] = () =>
      refuse
        ? { status: 403, body: { success: false, error: 'Missing permission pacts:delete' } }
        : { status: 200, body: {} };
    await open();
    await record();
    expect(screen.getByTestId('pfm-earlier')).toHaveTextContent(
      'Orders UI 3.4.0 already had 23 captured calls',
    );
    fireEvent.click(screen.getByTestId('pfm-clean'));
    expect(await screen.findByTestId('pfm-record-problem')).toHaveTextContent(
      'Missing permission pacts:delete',
    );
    expect(screen.getByTestId('pfm-calls')).toBeInTheDocument();

    refuse = false;
    answers[SESSIONS] = () => ({ status: 200, body: { ...fixture.sessions, sessions: [] } });
    fireEvent.click(screen.getByTestId('pfm-clean'));
    await waitFor(() => expect(screen.queryByTestId('pfm-calls')).toBeNull());
    expect(calls.find((call) => call.method === 'DELETE')!.url).toBe(`${SESSIONS}/${SESSION.id}`);
    expect(screen.getByTestId('pfm-counter')).toHaveTextContent('0 calls');
    expect(screen.queryByTestId('pfm-earlier')).toBeNull();
    expect(screen.getByTestId('pfm-status')).toHaveAttribute('data-state', 'waiting');
  });

  it('creates a capture URL once, and shows a refusal', async () => {
    let refuse = true;
    answers['/api/pact/from-mock/links'] = () =>
      refuse
        ? { status: 403, body: { success: false, error: 'Missing permission pacts:create' } }
        : {
            status: 201,
            body: {
              url: 'https://mock.apiome.dev/acme/billing-api/2.7.0/~capture/mcap_k3f9',
              expires_at: '2026-12-05T10:00:00Z',
            },
          };
    await open();
    await record();
    fireEvent.click(screen.getByTestId('pfm-create-link'));
    expect(await screen.findByTestId('pfm-record-problem')).toHaveTextContent(
      'Missing permission pacts:create',
    );
    refuse = false;
    fireEvent.click(screen.getByTestId('pfm-create-link'));
    expect(await screen.findByTestId('pfm-link-url')).toHaveTextContent('~capture/mcap_k3f9');
    expect(calls.filter((call) => call.url === '/api/pact/from-mock/links').at(-1)!.body).toEqual({
      project: 'billing-api',
      version: '2.7.0',
      consumer: 'Orders UI',
      consumer_version: '3.4.0',
    });
    expect(screen.queryByTestId('pfm-create-link')).toBeNull();
    expect(screen.queryByTestId('pfm-record-problem')).toBeNull();
  });

  it('says when the projects or the versions cannot be read', async () => {
    answers['/api/versions?'] = () => ({
      status: 500,
      body: { success: false, error: 'Failed to fetch versions' },
    });
    render(<FromMockClient prefill={readFromMockPrefill(PREFILL)} />);
    expect(await screen.findByTestId('pfm-status')).toHaveTextContent('Failed to fetch versions');
  });
});
