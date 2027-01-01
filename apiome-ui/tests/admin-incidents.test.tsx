/**
 * Incidents page in the admin console (OPS-1.17, #8190).
 *
 * * `lib/admin-incidents.ts`: durations in words, and which lines a form sends.
 * * `lib/auth/admin-incidents-proxy.ts`: forwards to `/v1/admin/incidents` with the verified session.
 * * the two proxy routes: an admin session only, never a monitor session, and same-origin writes.
 * * `IncidentsClient` (RTL, mocked proxy): the list, writing, changing and clearing the lines, and
 *   the messages when a call fails.
 *
 * The docs screenshot `admin-incidents` (`apiome-docs/screens.json`) is captured from the dump the
 * last test writes: `A11Y_FIXTURE_DUMP=1 npx jest tests/admin-incidents.test.tsx -t "docs fixture"`.
 */
import * as fs from 'fs';
import * as path from 'path';
import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';

import IncidentsClient from '../src/app/admin/dashboard/incidents/IncidentsClient';
import { changedLines, minutesBetween, type Incident } from '../lib/admin-incidents';
import { proxyListIncidents, proxyWriteIncidentLines } from '../lib/auth/admin-incidents-proxy';

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: jest.fn(), refresh: jest.fn() }),
  usePathname: () => '/admin/dashboard/incidents',
}));

const OPEN: Incident = {
  id: '11111111-1111-4111-8111-111111111111',
  started_at: '2027-01-02T14:10:00Z',
  noticed_at: '2027-01-02T14:15:00Z',
  ended_at: null,
  rules: [{ id: 'slow_requests', name: 'p99 over 1 s' }],
  saw: null,
  cause: null,
  changed: null,
  lines_updated_at: null,
};
const WRITTEN: Incident = {
  id: '22222222-2222-4222-8222-222222222222',
  started_at: '2026-12-10T09:02:00Z',
  noticed_at: '2026-12-10T09:05:00Z',
  ended_at: '2026-12-10T10:25:00Z',
  rules: [
    { id: 'job_waiting', name: 'Job waiting over 10 min' },
    { id: 'failed_requests', name: '5xx over 1%' },
  ],
  saw: 'Exports queued and REST slow',
  cause: 'Export pool too small for one bulk export',
  changed: 'Pool raised from 2 to 4',
  lines_updated_at: '2026-12-10T11:00:00Z',
};

/** JSON `Response` stand-in. */
function reply(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as unknown as Response;
}

/** Mock the proxy: GET lists `incidents`; PUT answers with `write`, or the incident with the lines sent. */
function mockFetch(incidents: Incident[], write?: Response) {
  const fetchMock = jest.fn(async (url: string, init?: RequestInit) => {
    if (init?.method !== 'PUT') return reply(200, { incidents });
    if (write) return write;
    const incident = incidents.find((one) => url.includes(one.id));
    const lines = Object.fromEntries(
      Object.entries(JSON.parse(String(init.body)) as Record<string, string>).map(([k, v]) => [k, v || null]),
    );
    return reply(200, { ...incident, ...lines, lines_updated_at: '2027-01-02T15:00:00Z' });
  });
  global.fetch = fetchMock as unknown as typeof fetch;
  return fetchMock;
}

afterEach(() => {
  jest.restoreAllMocks();
});

describe('incident helpers', () => {
  it('says a duration in minutes, and in hours from an hour on', () => {
    expect(minutesBetween(OPEN.started_at, OPEN.noticed_at)).toBe('5 min');
    expect(minutesBetween(WRITTEN.started_at, WRITTEN.ended_at as string)).toBe('1 h 23 min');
    expect(minutesBetween('2027-01-01T00:00:00Z', '2027-01-01T02:00:00Z')).toBe('2 h');
    expect(minutesBetween('nonsense', '2027-01-01T02:00:00Z')).toBe('—');
  });

  it('sends only the lines that differ, and an emptied one as empty', () => {
    const draft = { saw: WRITTEN.saw as string, cause: '  Another cause ', changed: '' };
    expect(changedLines(WRITTEN, draft)).toEqual({ cause: 'Another cause', changed: '' });
    expect(changedLines(OPEN, { saw: '', cause: ' ', changed: '' })).toEqual({});
  });
});

describe('incidents proxy', () => {
  it('forwards the list and a write with the admin session and relays the reply', async () => {
    const fetchImpl = jest.fn(async () => reply(200, { incidents: [] })) as unknown as typeof fetch;
    await expect(proxyListIncidents('token-1', fetchImpl)).resolves.toEqual({ status: 200, body: { incidents: [] } });
    await proxyWriteIncidentLines('token-1', 'a/b', { saw: 'x' }, fetchImpl);
    const calls = (fetchImpl as unknown as jest.Mock).mock.calls;
    expect(calls[0][0]).toMatch(/\/v1\/admin\/incidents$/);
    expect(calls[0][1]).toMatchObject({ method: 'GET', headers: { 'X-Admin-Session': 'token-1' } });
    expect(calls[1][0]).toMatch(/\/v1\/admin\/incidents\/a%2Fb\/lines$/);
    expect(calls[1][1]).toMatchObject({ method: 'PUT', body: '{"saw":"x"}', headers: { 'X-Admin-Session': 'token-1' } });
  });

  it('gates both routes on the admin session, and the write on the same origin too', () => {
    const read = (file: string) => fs.readFileSync(path.join(__dirname, '../src/app/api/admin/incidents', file), 'utf8');
    for (const source of [read('route.ts'), read('[incidentId]/lines/route.ts')]) {
      expect(source).toContain('await requireAdminSession()');
      expect(source).toContain("if ('response' in session) return session.response;");
    }
    const write = read('[incidentId]/lines/route.ts');
    expect(write.indexOf('isSameOriginRequest(request.headers)')).toBeLessThan(write.indexOf('proxyWriteIncidentLines('));
  });
});

describe('IncidentsClient', () => {
  it('lists each incident with its times, rules and lines', async () => {
    mockFetch([OPEN, WRITTEN]);
    render(<IncidentsClient />);
    const [open, written] = await screen.findAllByTestId('incident');
    expect(open).toHaveTextContent('Going on');
    expect(open).toHaveTextContent('Noticed after 5 min. Not back to normal yet.');
    expect(within(open).getByRole('button', { name: 'Write the lines' })).toBeInTheDocument();
    expect(written).toHaveTextContent('Noticed after 3 min. Back to normal after 1 h 23 min.');
    expect(written).toHaveTextContent('Job waiting over 10 min');
    expect(within(written).getByText('Pool raised from 2 to 4')).toBeInTheDocument();
    expect(written).toHaveTextContent(/Written .*2026/);
    expect(within(written).getByRole('button', { name: 'Change the lines' })).toBeInTheDocument();
  });

  it('writes the lines of an incident and shows them with the time', async () => {
    const fetchMock = mockFetch([OPEN]);
    render(<IncidentsClient />);
    fireEvent.click(await screen.findByRole('button', { name: 'Write the lines' }));
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('What people saw'), { target: { value: 'Search was slow' } });
    fireEvent.change(screen.getByLabelText('Cause'), { target: { value: 'A missing index' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    expect(await screen.findByText('Search was slow')).toBeInTheDocument();
    expect(screen.getByText('A missing index')).toBeInTheDocument();
    expect(screen.getByTestId('incident')).toHaveTextContent(/Written .*2027/);
    const [url, init] = fetchMock.mock.calls[1];
    expect(url).toBe(`/api/admin/incidents/${OPEN.id}/lines`);
    expect(JSON.parse(String(init?.body))).toEqual({ saw: 'Search was slow', cause: 'A missing index' });
  });

  it('clears a line, and Cancel changes nothing', async () => {
    const fetchMock = mockFetch([WRITTEN]);
    render(<IncidentsClient />);
    fireEvent.click(await screen.findByRole('button', { name: 'Change the lines' }));
    fireEvent.change(screen.getByLabelText('Cause'), { target: { value: 'nonsense' } });
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getByText('Export pool too small for one bulk export')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: 'Change the lines' }));
    expect(screen.getByLabelText('Cause')).toHaveValue('Export pool too small for one bulk export');
    fireEvent.change(screen.getByLabelText('Cause'), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(screen.queryByText('Export pool too small for one bulk export')).not.toBeInTheDocument());
    expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({ cause: '' });
  });

  it('keeps the form open and says why a save failed', async () => {
    mockFetch([OPEN], reply(405, { detail: 'The monitor site is read-only.' }));
    render(<IncidentsClient />);
    fireEvent.click(await screen.findByRole('button', { name: 'Write the lines' }));
    fireEvent.change(screen.getByLabelText('Cause'), { target: { value: 'A cause' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('The monitor site is read-only.');
    expect(screen.getByLabelText('Cause')).toHaveValue('A cause');
  });

  it('says when there is no incident, when the session expired and when nobody answers', async () => {
    mockFetch([]);
    const { unmount } = render(<IncidentsClient />);
    expect(await screen.findByTestId('incidents-empty')).toHaveTextContent('No incident has been recorded');
    unmount();

    global.fetch = jest.fn(async () => reply(403, { error: 'forbidden' })) as unknown as typeof fetch;
    const second = render(<IncidentsClient />);
    expect(await screen.findByRole('alert')).toHaveTextContent('Your admin session has expired');
    second.unmount();

    global.fetch = jest.fn().mockRejectedValue(new Error('down')) as unknown as typeof fetch;
    render(<IncidentsClient />);
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not load the incidents: the server could not be reached.',
    );
  });
});

describe('the docs fixture', () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { liveMarkup, writeA11yFixture } = require('./helpers/a11y-fixture-dump') as typeof import('./helpers/a11y-fixture-dump');
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const AdminSidebar = require('../src/app/admin/dashboard/AdminSidebar').default as React.ComponentType;

  it('renders an incident being written above one that is', async () => {
    mockFetch([{ ...OPEN, ended_at: '2027-01-02T15:33:00Z' }, WRITTEN]);
    render(
      <div className="flex h-screen overflow-hidden bg-slate-100 text-slate-900 dark:bg-slate-950 dark:text-slate-100">
        <AdminSidebar />
        <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
          <IncidentsClient />
        </div>
      </div>,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Write the lines' }));
    fireEvent.change(screen.getByLabelText('What people saw'), { target: { value: 'Search answered slowly' } });
    await waitFor(() => expect(screen.getByRole('button', { name: 'Refresh' })).toBeEnabled());
    expect(screen.getByRole('button', { name: /Incidents/ })).toBeInTheDocument();
    writeA11yFixture('admin-incidents', liveMarkup(document.body).replace(/^<body[^>]*>|<\/body>$/g, ''));
  });
});
