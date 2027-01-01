/**
 * The monitor site's screens (OPS-1.26, #8383): the gate (`src/app/monitor/layout.tsx`), the
 * password screen and the page behind it, which is the Operations page (OPS-1.8, #8179;
 * `tests/monitor-operations.test.tsx` covers what it draws).
 *
 * The sign-in screen is captured for the docs (`apiome-docs/screens.json`, `monitor-sign-in`) from
 * the dump this suite writes:
 *
 *     A11Y_FIXTURE_DUMP=1 npx jest tests/monitor-site.test.tsx
 */
import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { jest } from '@jest/globals';

const mockRefresh = jest.fn();
const mockNotFound = jest.fn(() => {
  throw new Error('NEXT_NOT_FOUND');
});
jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: jest.fn(), refresh: mockRefresh, replace: jest.fn(), back: jest.fn(), prefetch: jest.fn() }),
  usePathname: () => '/monitor',
  useSearchParams: () => new URLSearchParams(),
  notFound: () => mockNotFound(),
}));

const mockSignedIn = { value: false };
jest.mock('../src/app/utils/monitorAuth', () => ({
  isMonitorAuthenticated: jest.fn(async () => mockSignedIn.value),
}));

import MonitorLayout from '../src/app/monitor/layout';
import MonitorLoginClient from '../src/app/monitor/MonitorLoginClient';
import MonitorPage from '../src/app/monitor/page';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const ORIGINAL_ENV = { ...process.env };

/** A fetch answer with `status` and a JSON `body` (jsdom has no `Response`). */
function answer(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
}
const originalFetch = global.fetch;
let mockFetch: jest.Mock<typeof fetch>;

beforeEach(() => {
  process.env = { ...ORIGINAL_ENV, MONITOR_PASSWORD: 'route-test-monitor-value' };
  mockSignedIn.value = false;
  mockRefresh.mockClear();
  mockNotFound.mockClear();
  // The page behind the gate asks for its panels as soon as it is shown; by default nothing answers.
  mockFetch = jest.fn<typeof fetch>(() => new Promise<Response>(() => undefined));
  global.fetch = mockFetch as unknown as typeof fetch;
});

afterEach(() => {
  process.env = { ...ORIGINAL_ENV };
  global.fetch = originalFetch;
});

describe('the gate', () => {
  it('is a 404 with MONITOR_PASSWORD unset', async () => {
    delete process.env.MONITOR_PASSWORD;
    await expect(MonitorLayout({ children: <MonitorPage /> })).rejects.toThrow('NEXT_NOT_FOUND');
    expect(mockNotFound).toHaveBeenCalled();
  });

  it('shows the password screen without a monitor session', async () => {
    render(await MonitorLayout({ children: <MonitorPage /> }));
    expect(screen.getByTestId('monitor-sign-in')).toBeInTheDocument();
    expect(screen.queryByTestId('monitor-site')).not.toBeInTheDocument();
  });

  it('opens the site with a monitor session', async () => {
    mockSignedIn.value = true;
    render(await MonitorLayout({ children: <MonitorPage /> }));
    expect(screen.getByTestId('monitor-site')).toBeInTheDocument();
  });
});

describe('the password screen', () => {
  it('asks for one password and opens the site with the right one', async () => {
    mockFetch.mockResolvedValue(answer(200, { success: true }));
    render(<MonitorLoginClient />);
    expect(screen.getByRole('heading', { name: 'Monitor' })).toBeInTheDocument();
    expect(screen.getAllByLabelText(/password/i)).toHaveLength(1);
    await userEvent.type(screen.getByLabelText('Monitor password'), 'route-test-monitor-value');
    await userEvent.click(screen.getByRole('button', { name: /open the monitor/i }));
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
    expect(mockFetch).toHaveBeenCalledWith(
      '/api/monitor/auth',
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ password: 'route-test-monitor-value' }) })
    );
  });

  it('says why a password was refused', async () => {
    mockFetch.mockResolvedValue(answer(401, { error: 'Invalid password' }));
    render(<MonitorLoginClient />);
    await userEvent.type(screen.getByLabelText('Monitor password'), 'nope');
    await userEvent.click(screen.getByRole('button', { name: /open the monitor/i }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid password');
    expect(mockRefresh).not.toHaveBeenCalled();
  });

  it('fixture: the sign-in screen', () => {
    render(<MonitorLoginClient />);
    writeA11yFixture('monitor-sign-in', liveMarkup(document.body.firstElementChild as Element));
  });
});

describe('the site', () => {
  it('is the Operations page, and has no control that writes but sign-out', async () => {
    mockFetch.mockResolvedValue(answer(200, { success: true, panels: [] }));
    const { container } = render(<MonitorPage />);
    expect(screen.getByRole('heading', { level: 1, name: 'Apiome operations' })).toBeInTheDocument();
    expect(await screen.findByTestId('monitor-traffic')).toBeInTheDocument();
    expect(container.querySelectorAll('form, input, textarea, select')).toHaveLength(0);
    // Every request the page makes on its own is a read.
    expect(mockFetch.mock.calls.every(([, init]) => !init?.method)).toBe(true);

    await userEvent.click(screen.getByRole('button', { name: /sign out/i }));
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled());
    expect(mockFetch).toHaveBeenCalledWith('/api/monitor/auth', { method: 'DELETE' });
  });
});
