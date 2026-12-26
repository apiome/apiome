/**
 * **Pacts settings → Mock capture** — RMK-6 (#7730): the model, the proxy and the tab.
 *
 * * nobody may record without an API key until an address is listed; axe passes;
 * * saving sends the whole list and the days; a bad number of days is refused before anything is sent;
 * * a list that covers every address is saved only after a confirmation, also when only REST notices;
 * * REST's reason for refusing an entry is shown;
 * * without the Pacts admin permission the tab is read-only and says so once;
 * * the proxy forwards only the fields REST knows.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixture `pact-settings-capture`.
 */

import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import 'jest-axe/extend-expect';

jest.mock('next/navigation', () => ({ useRouter: () => ({ replace: jest.fn(), push: jest.fn() }) }));
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...props }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

import PactsSettingsClient from '../src/app/components/ade/pactSettings/PactsSettingsClient';
import {
  addressList,
  captureBodyOf,
  captureCommandAction,
  checkCaptureSettingsBody,
  coversEveryAddress,
  type CaptureSettings,
} from '../lib/pact-capture-settings';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const URL = '/api/pact/capture-settings';
const LIMITS = { max_allowed_cidrs: 100, min_retention_days: 1, max_retention_days: 30 };
const SAVED: CaptureSettings = {
  retention_days: 7,
  allowed_cidrs: [],
  configured: false,
  refused_calls: 0,
  can_edit: true,
  limits: LIMITS,
};

let saved: CaptureSettings;
let refuse: string | null;
let puts: unknown[];

beforeEach(() => {
  saved = SAVED;
  refuse = null;
  puts = [];
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    expect(String(input)).toBe(URL);
    const answer = (status: number, body: unknown) =>
      ({ ok: status < 400, status, json: async () => body }) as Response;
    if (init?.method !== 'PUT') return answer(200, saved);
    const body = JSON.parse(String(init.body));
    puts.push(body);
    if (refuse && !body.confirm_any_address) return answer(422, { success: false, error: refuse });
    saved = { ...saved, retention_days: body.retention_days, allowed_cidrs: body.allowed_cidrs };
    return answer(200, saved);
  }) as unknown as typeof fetch;
});

const open = async () => {
  const view = render(<PactsSettingsClient tab="capture" />);
  await screen.findByLabelText('Addresses that may record without an API key');
  return view;
};
const type = (value: string) =>
  fireEvent.change(screen.getByLabelText('Addresses that may record without an API key'), { target: { value } });

describe('the tab', () => {
  it('keeps what was typed when an earlier, slower read answers', async () => {
    const reads: Array<() => void> = [];
    global.fetch = jest.fn(
      () => new Promise<Response>((resolve) => {
        reads.push(() => resolve({ ok: true, status: 200, json: async () => SAVED } as Response));
      }),
    ) as unknown as typeof fetch;
    // Strict Mode runs the first read twice, as the development server does.
    render(<PactsSettingsClient tab="capture" />, { wrapper: React.StrictMode });
    await waitFor(() => expect(reads).toHaveLength(2));
    await act(async () => reads[1]());
    type('203.0.113.0/24');
    await act(async () => reads[0]());
    expect(screen.getByLabelText('Addresses that may record without an API key')).toHaveValue('203.0.113.0/24');
  });

  it('lists the addresses, shows the command, and passes axe', async () => {
    saved = { ...SAVED, allowed_cidrs: ['203.0.113.0/24', '198.51.100.7/32'] };
    const { container } = await open();
    expect(screen.getByTestId('pcx-tab-capture')).toHaveAttribute('aria-current', 'page');
    expect(screen.getByLabelText('Addresses that may record without an API key')).toHaveValue(
      '203.0.113.0/24\n198.51.100.7/32',
    );
    expect(screen.getByTestId('pcs-save')).toBeDisabled();
    expect(screen.getByTestId('pcs-command-block')).toHaveTextContent('apiome pact capture-settings set');
    expect(screen.getByTestId('pcs-command-block')).toHaveTextContent('--allow 203.0.113.0/24');
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('pact-settings-capture', liveMarkup(container.firstElementChild!));
  });

  it('starts with nobody listed and saves the list and the days', async () => {
    await open();
    expect(screen.getByLabelText('Addresses that may record without an API key')).toHaveValue('');
    type('203.0.113.0/24\n198.51.100.7, 203.0.113.0/24');
    fireEvent.change(screen.getByLabelText('Days to keep captured calls'), { target: { value: '14' } });
    fireEvent.click(screen.getByTestId('pcs-save'));
    expect(await screen.findByTestId('pcs-message')).toHaveTextContent('Mock capture settings saved.');
    expect(puts).toEqual([{ retention_days: 14, allowed_cidrs: ['203.0.113.0/24', '198.51.100.7'] }]);
    expect(screen.getByTestId('pcs-save')).toBeDisabled();
  });

  it('refuses a number of days out of bounds before anything is sent', async () => {
    await open();
    fireEvent.change(screen.getByLabelText('Days to keep captured calls'), { target: { value: '31' } });
    expect(screen.getByTestId('pcs-form-error')).toHaveTextContent('between 1 and 30 days');
    expect(screen.getByTestId('pcs-save')).toBeDisabled();
    expect(puts).toEqual([]);
  });

  it.each(['0.0.0.0/0', '10.0.0.0/8\n::/0'])('saves %j only after a confirmation', async (addresses) => {
    await open();
    type(addresses);
    expect(screen.getByTestId('pcs-everyone')).toHaveTextContent('This list covers every address.');
    expect(screen.getByTestId('pcs-save')).toBeDisabled();
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.click(screen.getByTestId('pcs-save'));
    await screen.findByTestId('pcs-message');
    expect(puts).toEqual([expect.objectContaining({ confirm_any_address: true })]);
  });

  it('asks when only REST notices that the list adds up to every address, and again after an edit', async () => {
    refuse = 'This list lets every address record without an API key. Send confirm_any_address: true to save it.';
    await open();
    type('0.0.0.0/1\n128.0.0.0/1');
    fireEvent.click(screen.getByTestId('pcs-save'));
    await screen.findByTestId('pcs-everyone');
    expect(screen.queryByTestId('pcs-message')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('checkbox'));
    type('0.0.0.0/1\n128.0.0.0/1\n10.0.0.0/8');
    expect(screen.queryByTestId('pcs-everyone')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('pcs-save'));
    fireEvent.click(await screen.findByRole('checkbox'));
    fireEvent.click(screen.getByTestId('pcs-save'));
    await screen.findByTestId('pcs-message');
    expect(puts).toHaveLength(3);
    expect(puts[2]).toMatchObject({ confirm_any_address: true });
  });

  it('shows why REST refused an entry and keeps the form', async () => {
    refuse = '10.0.0.1/24 has host bits set';
    await open();
    type('10.0.0.1/24');
    fireEvent.click(screen.getByTestId('pcs-save'));
    expect(await screen.findByTestId('pcs-message')).toHaveTextContent('has host bits set');
    expect(screen.getByLabelText('Addresses that may record without an API key')).toHaveValue('10.0.0.1/24');
  });

  it('is read-only without the Pacts admin permission', async () => {
    saved = { ...SAVED, can_edit: false };
    await open();
    expect(screen.getByTestId('pcx-read-only')).toHaveTextContent('who may record mock calls');
    expect(screen.getByLabelText('Addresses that may record without an API key')).toBeDisabled();
    expect(screen.queryByTestId('pcs-save')).not.toBeInTheDocument();
  });

  it('offers Try again when the settings cannot be read', async () => {
    const working = global.fetch;
    global.fetch = jest.fn(async () => ({ ok: false, status: 503, json: async () => ({ error: 'down' }) })) as never;
    render(<PactsSettingsClient tab="capture" />);
    expect(await screen.findByText('The settings could not be read')).toBeInTheDocument();
    global.fetch = working;
    fireEvent.click(screen.getByRole('button', { name: /try again/i }));
    await waitFor(() => expect(screen.getByTestId('pcs-save')).toBeInTheDocument());
  });
});

describe('the model', () => {
  it('reads one entry per line, comma or space, each once', () => {
    expect(addressList(' 10.0.0.0/8\n\n10.0.0.0/8, ::1 ')).toEqual(['10.0.0.0/8', '::1']);
    expect(coversEveryAddress(['10.0.0.0/8'])).toBe(false);
    expect(coversEveryAddress(['10.0.0.0/00'])).toBe(true);
  });

  it('holds the list to its limit', () => {
    const addresses = Array.from({ length: 101 }, (_, n) => `10.0.${n}.0/24`).join('\n');
    expect(captureBodyOf({ addresses, days: '7' }, LIMITS)).toEqual({
      ok: false,
      error: 'List at most 100 addresses or networks.',
    });
  });

  it('writes an empty list as --no-allowed', () => {
    const action = captureCommandAction({ retention_days: 7, allowed_cidrs: [] });
    expect(action.options).toContainEqual({ flag: '--no-allowed', value: true });
    expect(action.rest.path).toBe('/v1/tenants/{tenant}/pact-captures/settings');
  });

  it('forwards only the fields REST knows', () => {
    const body = { retention_days: 7, allowed_cidrs: ['10.0.0.0/8'], confirm_any_address: false };
    expect(checkCaptureSettingsBody(body)).toEqual({ ok: true, body });
    expect(checkCaptureSettingsBody({ allowed: [] })).toEqual({ ok: false, error: 'Unsupported field allowed.' });
    expect(checkCaptureSettingsBody({ allowed_cidrs: '10.0.0.0/8' })).toMatchObject({ ok: false });
    expect(checkCaptureSettingsBody({ allowed_cidrs: [1] })).toMatchObject({ ok: false });
    expect(checkCaptureSettingsBody({ retention_days: 1.5 })).toMatchObject({ ok: false });
    expect(checkCaptureSettingsBody({ confirm_any_address: 'yes' })).toMatchObject({ ok: false });
    expect(checkCaptureSettingsBody(null)).toMatchObject({ ok: false });
  });
});
