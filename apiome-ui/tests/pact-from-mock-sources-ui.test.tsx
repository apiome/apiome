/**
 * **Generate a pact from a mock — more sources** — PFX-9.5 (#7323), `/ade/dashboard/pacts/from-mock`.
 *
 * * the source choice: **Record a session**, **Use past traffic**, **Build from scenarios** (and
 *   PFX-9.6's **Keep it current from CI**, tested in `pact-recording-ui.test.tsx`);
 * * past traffic: the window and the caller are read from the capture history and sent to the
 *   generation; the environment label is shown disabled and says why; an empty range and a refused
 *   read say so; the mock need not be on;
 * * scenarios: the operations × scenarios matrix opens with the default answers ticked, a pair the mock
 *   cannot serve is a `—` that says why, ticking sends the pairs, the interactions carry the scenario as
 *   their state, and the review says where they came from; a refused read says so;
 * * axe passes for both panels.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixture `pact-from-mock-scenarios`.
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
const EDITOR = { is_admin: false, permissions: ['pacts:view', 'pacts:create', 'versions:view'] };
const GENERATE = '/api/pact/from-mock/generate';
const SESSIONS = '/api/pact/from-mock/sessions';
const TRAFFIC = '/api/pact/from-mock/traffic';
const SCENARIOS = '/api/pact/from-mock/scenarios';
const KEY = '44444444-4444-4444-8444-444444444444';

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
    [GENERATE]: (call) => ({
      status: 200,
      body: (call.body as Record<string, unknown>).scenarios
        ? fixture.generatedScenarios
        : fixture.generated,
    }),
    [TRAFFIC]: () => ({ status: 200, body: fixture.traffic }),
    [SCENARIOS]: () => ({ status: 200, body: fixture.scenarioMatrix }),
  };
  as(EDITOR);
  installFetch();
  Object.assign(navigator, { clipboard: { writeText: jest.fn().mockResolvedValue(undefined) } });
});

afterEach(() => {
  jest.useRealTimers();
});

/** Choose a source by its card. */
function choose(source: 'record' | 'traffic' | 'scenarios') {
  fireEvent.click(within(screen.getByTestId(`pfm-source-${source}`)).getByRole('radio'));
}

describe('the source choice', () => {
  it('offers the four sources and starts on recording', async () => {
    await open();
    const radios = within(screen.getByTestId('pfm-sources')).getAllByRole('radio');
    expect(radios).toHaveLength(4);
    expect(screen.getByRole('radio', { name: /Keep it current from CI/ })).not.toBeChecked();
    expect(screen.getByRole('radio', { name: /Record a session/ })).toBeChecked();
    expect(screen.getByRole('radio', { name: /Use past traffic/ })).not.toBeChecked();
    expect(screen.getByRole('radio', { name: /Build from scenarios/ })).not.toBeChecked();
    expect(screen.getByTestId('pfm-record-idle')).toBeInTheDocument();
    expect(
      calls.some((call) => call.url.startsWith(TRAFFIC) || call.url.startsWith(SCENARIOS)),
    ).toBe(false);
  });
});

describe('past traffic', () => {
  it('reads the window, sends it to the generation and lists the calls, with nothing to run', async () => {
    const { container } = await open();
    choose('traffic');
    await waitFor(() =>
      expect(screen.getByTestId('pfm-traffic-line')).toHaveTextContent(
        '1,840 calls in range · 3 consumer versions · kept for 7 days',
      ),
    );
    const read = calls.find((call) => call.url.startsWith(TRAFFIC))!;
    const query = new URL(read.url, 'http://x').searchParams;
    expect(query.get('project')).toBe('billing-api');
    expect(query.get('consumer')).toBe('Orders UI');
    const since = Date.parse(query.get('since')!);
    expect(Date.now() - since).toBeGreaterThanOrEqual(24 * 60 * 60 * 1000 - 60_000);
    await screen.findByTestId('pfm-calls');
    expect(lastGeneration()).toEqual({
      traffic: {
        project: 'billing-api',
        version: '2.7.0',
        consumer: 'Orders UI',
        consumer_version: '3.4.0',
        since: query.get('since'),
      },
      matching: 'type',
      fields: 'all',
      overrides: [],
      leave_out: [],
    });
    expect(screen.queryByTestId('pfm-record-idle')).toBeNull();
    // The environment label is shown, disabled, and says why.
    expect(screen.getByLabelText('Environment label')).toBeDisabled();
    expect(screen.getByText(/carry no environment label yet/)).toBeInTheDocument();
    // The block is the REST request: no command generates from past traffic yet.
    const block = screen.getByTestId('pfm-command-block');
    expect(block).toHaveTextContent('"traffic"');
    expect(pageGateViolations(container)).toEqual([]);
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
  });

  it('narrows to a caller and to everything kept', async () => {
    await open();
    choose('traffic');
    await screen.findByTestId('pfm-calls');
    const select = screen.getByLabelText('Caller');
    expect(
      within(select)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['Anyone', 'API key · orders-ui-ci (1,796 calls)', 'No API key (44 calls)']);
    fireEvent.change(select, { target: { value: KEY } });
    await waitFor(() =>
      expect((lastGeneration().traffic as Record<string, unknown>).caller).toBe(KEY),
    );
    fireEvent.change(screen.getByLabelText('From'), { target: { value: 'all' } });
    await waitFor(() =>
      expect(lastGeneration().traffic as Record<string, unknown>).not.toHaveProperty('since'),
    );
    const reads = calls.filter((call) => call.url.startsWith(TRAFFIC));
    expect(reads.at(-1)!.url).toContain(`caller=${KEY}`);
    expect(reads.at(-1)!.url).not.toContain('since=');
  });

  it('says when the range holds no calls, and generates nothing', async () => {
    answers[TRAFFIC] = () => ({ status: 200, body: { ...fixture.traffic, calls: 0, callers: [] } });
    await open();
    choose('traffic');
    await waitFor(() =>
      expect(screen.getByTestId('pfm-captured-empty')).toHaveTextContent(
        'No captured calls for this consumer in the range',
      ),
    );
    expect(generations()).toHaveLength(0);
    expect(screen.getByTestId('pfm-review-open')).toBeDisabled();
  });

  it('shows a history that cannot be read', async () => {
    answers[TRAFFIC] = () => ({
      status: 403,
      body: { success: false, error: 'Missing permission versions:view' },
    });
    await open();
    choose('traffic');
    await waitFor(() =>
      expect(screen.getByTestId('pfm-traffic-line')).toHaveTextContent(
        'Missing permission versions:view',
      ),
    );
    expect(generations()).toHaveLength(0);
  });

  it('does not need the mock on, and asks for the mock first', async () => {
    answers['/api/versions?'] = () => ({
      status: 200,
      body: {
        success: true,
        versions: fixture.versions.map((version) => ({
          ...version,
          mockEnabled: false,
          mockBaseUrl: null,
        })),
      },
    });
    render(<FromMockClient prefill={readFromMockPrefill(PREFILL)} />);
    expect(await screen.findByTestId('pfm-status')).toHaveAttribute('data-state', 'mock-off');
    choose('traffic');
    await screen.findByTestId('pfm-calls');
    expect(screen.queryByTestId('pfm-status')).toBeNull();
  });

  it('asks for the mock before reading any history', async () => {
    await open({});
    choose('traffic');
    expect(screen.getByTestId('pfm-traffic-line')).toHaveTextContent('Choose the mock');
    expect(calls.some((call) => call.url.startsWith(TRAFFIC))).toBe(false);
  });
});

describe('operations × scenarios', () => {
  it('opens with the default answers ticked, says why a pair cannot be served, and builds the pact', async () => {
    const { container } = await open();
    choose('scenarios');
    const matrix = await screen.findByTestId('pfm-matrix');
    expect(
      within(matrix)
        .getAllByRole('columnheader')
        .map((cell) => cell.textContent),
    ).toEqual([
      'Operation',
      'happy-path',
      'server-error',
      'not-found',
      'slow',
      'validation-error',
      'rate-limited',
    ]);
    expect(within(matrix).getAllByTestId('pfm-matrix-row')).toHaveLength(8);
    expect(calls.find((call) => call.url.startsWith(SCENARIOS))!.url).toBe(
      `${SCENARIOS}?project=billing-api&version=2.7.0`,
    );
    // The default answers are ticked; the rest of the servable pairs are not.
    const notFound = screen.getByRole('checkbox', {
      name: 'GET /invoices/{id} in not-found, answers 404',
    });
    expect(notFound).not.toBeChecked();
    expect(
      screen.getByRole('checkbox', { name: 'GET /invoices/{id} in happy-path, answers 200' }),
    ).toBeChecked();
    // A pair the mock cannot serve is a dash that says why.
    fireEvent.click(
      screen.getByRole('button', {
        name: 'GET /invoices in rate-limited: the mock cannot serve it. Show why',
      }),
    );
    expect(screen.getByTestId('pfm-matrix-why')).toHaveTextContent(
      'GET /invoices · rate-limited: rate-limited answers GET /invoices by rules over the request',
    );
    await screen.findByTestId('pfm-calls');
    const first = lastGeneration().scenarios as { pairs: unknown[] };
    expect(first.pairs).toHaveLength(7);
    // Ticking a pair sends it, and the line goes back to the count.
    fireEvent.click(notFound);
    await waitFor(() =>
      expect((lastGeneration().scenarios as { pairs: unknown[] }).pairs).toContainEqual({
        operation: 'GET /invoices/{id}',
        scenario: 'not-found',
      }),
    );
    expect(screen.getByTestId('pfm-matrix-why')).toHaveTextContent('8 interactions.');
    expect(screen.getByRole('link', { name: 'Edit scenarios' })).toHaveAttribute(
      'href',
      '/ade/dashboard/published',
    );
    // The interactions carry the scenario as their provider state.
    expect(screen.getAllByRole('heading', { level: 2 })[1]).toHaveTextContent('Interactions');
    const rows = within(screen.getByTestId('pfm-calls')).getAllByTestId('pfm-call-row');
    expect(rows[1]).toHaveTextContent('scenario: validation-error');
    expect(screen.getByTestId('pfm-captured-count')).toHaveTextContent('4 pairs → 4 distinct');
    expect(screen.getByTestId('pfm-command-block')).toHaveTextContent('"scenarios"');
    // The review says where the interactions came from.
    fireEvent.click(screen.getByTestId('pfm-review-open'));
    await waitFor(() =>
      expect(screen.getByTestId('pfm-review')).toHaveTextContent('from the mock’s scenarios'),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Keep editing' }));

    expect(pageGateViolations(container)).toEqual([]);
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('pact-from-mock-scenarios', liveMarkup(container.firstElementChild!));
  });

  it('unticking every pair generates nothing and says to tick one', async () => {
    await open();
    choose('scenarios');
    await screen.findByTestId('pfm-calls');
    for (const box of screen.getAllByTestId('pfm-matrix-tick'))
      if ((box as HTMLInputElement).checked) fireEvent.click(box);
    await waitFor(() =>
      expect(screen.getByTestId('pfm-captured-empty')).toHaveTextContent(
        'Tick at least one operation × scenario pair.',
      ),
    );
    expect(screen.getByTestId('pfm-matrix-why')).toHaveTextContent('0 interactions.');
  });

  it('shows a matrix that cannot be read, and a spec with no operations', async () => {
    answers[SCENARIOS] = () => ({
      status: 404,
      body: { success: false, error: "No version '2.7.0' of project 'billing-api'." },
    });
    await open();
    choose('scenarios');
    await waitFor(() =>
      expect(screen.getByTestId('pfm-scenarios-lead')).toHaveTextContent(
        "No version '2.7.0' of project 'billing-api'.",
      ),
    );
    expect(generations()).toHaveLength(0);
  });

  it('says why there are no operations', async () => {
    answers[SCENARIOS] = () => ({
      status: 200,
      body: {
        ...fixture.scenarioMatrix,
        operations: [],
        cells: [],
        spec_reason: 'The mocked spec revision could not be rendered.',
      },
    });
    await open();
    choose('scenarios');
    await waitFor(() =>
      expect(screen.getByTestId('pfm-scenarios-lead')).toHaveTextContent(
        'The mocked spec revision could not be rendered.',
      ),
    );
  });

  it('shows a refused generation', async () => {
    answers[GENERATE] = () => ({
      status: 422,
      body: {
        success: false,
        error: 'The mocked spec revision could not be rendered.',
        code: 'pact-generate-scenarios-spec-unavailable',
      },
    });
    await open();
    choose('scenarios');
    await waitFor(() =>
      expect(screen.getByTestId('pfm-status')).toHaveTextContent(
        'The mocked spec revision could not be rendered',
      ),
    );
  });
});
