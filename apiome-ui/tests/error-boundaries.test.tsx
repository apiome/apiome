/**
 * What the reader sees when a screen or a panel fails, loads or does not exist — RCU-16 (#7820).
 * That Next finds the pages is `tests/route-boundaries.test.ts`; the log is
 * `tests/api/client-errors-route.test.ts`.
 */

import React from 'react';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';

jest.mock('@/app/fonts', () => ({
  interSans: { variable: 'inter' },
  jetbrainsMono: { variable: 'mono' },
  manropeDisplay: { variable: 'display' },
}));

import RootError from '@/app/error';
import GlobalError from '@/app/global-error';
import RootNotFound from '@/app/not-found';
import DashboardError from '@/app/ade/dashboard/error';
import DashboardLoading from '@/app/ade/dashboard/loading';
import DashboardNotFound from '@/app/ade/dashboard/not-found';
import MissingDashboardPage from '@/app/ade/dashboard/[...missing]/page';
import AdminDashboardError from '@/app/admin/dashboard/error';
import AdminDashboardNotFound from '@/app/admin/dashboard/not-found';
import MissingAdminPage from '@/app/admin/dashboard/[...missing]/page';
import { PanelErrorBoundary } from '@/app/components/errors/PanelErrorBoundary';

/** The reports sent to `/api/client-errors`. */
let reports: Array<Record<string, string>>;
let answer: () => Promise<unknown>;
const realFetch = global.fetch;

beforeEach(() => {
  reports = [];
  answer = async () => ({ ok: true, json: async () => ({ id: 'logged-id' }) });
  global.fetch = jest.fn(async (url: unknown, init?: RequestInit) => {
    expect(url).toBe('/api/client-errors');
    reports.push(JSON.parse(String(init?.body)));
    return answer();
  }) as unknown as typeof fetch;
  // React logs every error a boundary catches.
  jest.spyOn(console, 'error').mockImplementation(() => undefined);
});
afterEach(() => {
  global.fetch = realFetch;
  jest.restoreAllMocks();
});

describe('a failed page', () => {
  it('offers a retry and shows the id the error was logged under, never its message', async () => {
    const retry = jest.fn();
    render(<DashboardError error={new TypeError('secret detail')} reset={jest.fn()} retry={retry} />);

    expect(screen.getByRole('alert')).toHaveTextContent('This page failed to load');
    expect(await screen.findByTestId('error-id')).toHaveTextContent('logged-id');
    expect(screen.queryByText(/secret detail/)).toBeNull();
    expect(reports).toHaveLength(1);
    expect(reports[0]).toMatchObject({ boundary: 'ade/dashboard', name: 'TypeError', message: 'secret detail' });

    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(retry).toHaveBeenCalledTimes(1);
  });

  it('shows the digest of an error the server has already logged, and does not log it twice', () => {
    const error = Object.assign(new Error('hidden'), { digest: '123456' });
    render(<AdminDashboardError error={error} reset={jest.fn()} retry={jest.fn()} />);
    expect(screen.getByTestId('error-id')).toHaveTextContent('123456');
    expect(reports).toEqual([]);
  });

  it.each([
    ['refused', async () => ({ ok: false, json: async () => ({}) })],
    ['unreachable', async () => Promise.reject(new Error('offline'))],
  ])('shows no id when the log is %s', async (_label, reply) => {
    answer = reply;
    render(<RootError error={new Error('x')} reset={jest.fn()} retry={jest.fn()} />);
    await waitFor(() => expect(reports).toHaveLength(1));
    await act(async () => undefined);
    expect(screen.queryByTestId('error-id')).toBeNull();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Go to Apiome home' })).toHaveAttribute('href', '/ade');
  });

  it('reports something thrown that is not an Error', async () => {
    render(<DashboardError error={'just text' as unknown as Error} reset={jest.fn()} retry={jest.fn()} />);
    await screen.findByTestId('error-id');
    expect(reports[0]).toMatchObject({ name: 'string', message: 'just text' });
  });

  it('draws its own document, in the reader’s theme, when the root layout failed', async () => {
    window.matchMedia = jest.fn(() => ({ matches: false })) as unknown as typeof window.matchMedia;
    window.localStorage.setItem('hive.theme', 'dark');
    render(<GlobalError error={new Error('x')} reset={jest.fn()} retry={jest.fn()} />, {
      container: document,
    });
    expect(await screen.findByTestId('error-id')).toHaveTextContent('logged-id');
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark');
    expect(document.documentElement).toHaveAttribute('data-font-scale');
    window.localStorage.clear();
  });
});

describe('a failed panel', () => {
  let broken: boolean;
  /** A canvas that fails while `broken`. */
  function Canvas() {
    if (broken) throw new Error('canvas broke');
    return <p>canvas</p>;
  }

  it('leaves the rest of the page, unsaved text included, and draws again on retry', async () => {
    broken = false;
    /** A new element each time, so that React draws the panel again. */
    const page = () => (
      <>
        <input aria-label="Name" />
        <PanelErrorBoundary what="the relationship graph">
          <Canvas />
        </PanelErrorBoundary>
      </>
    );
    const { rerender } = render(page());
    await userEvent.type(screen.getByLabelText('Name'), 'unsaved');

    broken = true;
    rerender(page());
    expect(await screen.findByTestId('panel-error')).toHaveTextContent("Couldn't show the relationship graph");
    expect(screen.getByLabelText('Name')).toHaveValue('unsaved');
    expect(await screen.findByTestId('error-id')).toHaveTextContent('logged-id');
    expect(reports[0].boundary).toBe('panel: the relationship graph');

    broken = false;
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(screen.getByText('canvas')).toBeInTheDocument();
    expect(screen.queryByTestId('panel-error')).toBeNull();
    expect(screen.getByLabelText('Name')).toHaveValue('unsaved');
  });
});

describe('a page on its way', () => {
  it('says so to a screen reader', () => {
    render(<DashboardLoading />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading this page…');
  });
});

describe('an unknown address', () => {
  it.each([
    ['the dashboard', DashboardNotFound, 'Go to Home', '/ade/dashboard'],
    ['the admin console', AdminDashboardNotFound, 'Go to Overview', '/admin/dashboard'],
    ['anywhere else', RootNotFound, 'Go to Apiome home', '/ade'],
  ])('in %s names a way back', (_where, NotFound, label, href) => {
    render(<NotFound />);
    expect(screen.getByRole('heading', { name: 'Page not found' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: label })).toHaveAttribute('href', href);
  });

  it.each([MissingDashboardPage, MissingAdminPage])('the catch-all pages answer 404', (MissingPage) => {
    expect(() => MissingPage()).toThrow(/NEXT_HTTP_ERROR_FALLBACK;404/);
  });
});
