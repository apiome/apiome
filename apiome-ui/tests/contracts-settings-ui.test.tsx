/**
 * The Contracts settings page — SCT-6.8 (#7410), built to `settings.html`:
 * * the settings as saved (defaults, run history, the ignore rule, the gate, the agents switch), the
 *   tab row with Settings active, and the page gates;
 * * **Save changes** disabled with its reason ("No changes to save.", "Every ignore rule needs a reason."),
 *   then enabled by an edit; a save sends every setting and shows what REST stored;
 * * adding a rule needs a reason; removing one; a refusal from REST is shown and nothing is marked saved;
 * * a caller without `contracts:delete`: every control read-only, the neutral note, no Save;
 * * loading draws skeletons; a failed read is one banner with **Try again**; axe.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixture `contracts-settings`.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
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

import { ContractsSettingsClient } from '../src/app/components/ade/contractsSettings';
import { NO_CHANGES, READ_ONLY_NOTE, RULE_NEEDS_REASON, DEFAULT_SETTINGS, type ContractsSettings } from '../lib/contracts-settings';
import { countHeaderActions, pageGateViolations } from './helpers/page-gates';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };

const SAVED: ContractsSettings = {
  ...DEFAULT_SETTINGS,
  default_profile: 'balanced',
  default_mode: 'provider',
  run_keep_count: 200,
  run_keep_days: 180,
  ignore: [{ code: 'request.header.undeclared', operation: 'GET /pets', reason: 'Added by the gateway.' }],
  agent_run_start: false,
  gate_policy: 'warn',
  configured: true,
  can_edit: true,
  updated_at: '2026-12-01T10:00:00Z',
};

type Call = { method: string; url: string; body: Record<string, unknown> | null };
let calls: Call[];
let read: () => { status: number; body: unknown };
let write: (body: Record<string, unknown>) => { status: number; body: unknown };

beforeEach(() => {
  calls = [];
  read = () => ({ status: 200, body: { success: true, ...SAVED } });
  write = (body) => ({ status: 200, body: { success: true, ...SAVED, ...body, can_edit: true } });
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const method = (init?.method ?? 'GET').toUpperCase();
    const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as Record<string, unknown>) : null;
    calls.push({ method, url: String(input), body });
    const answer = method === 'PUT' ? write(body ?? {}) : read();
    return { ok: answer.status < 400, status: answer.status, json: async () => answer.body } as Response;
  }) as unknown as typeof fetch;
});

async function open() {
  const view = render(<ContractsSettingsClient />);
  await screen.findByTestId('cts-defaults');
  return view;
}

const saveButton = () => screen.getByTestId('cts-save');

describe('the settings as saved', () => {
  it('draws every card with the saved values and the Settings tab active', async () => {
    const { container } = await open();
    expect(screen.getByRole('heading', { level: 1, name: 'Contracts settings' })).toBeInTheDocument();
    const tabs = screen.getByRole('navigation', { name: /contracts/i });
    expect(within(tabs).getByRole('link', { name: 'Settings' })).toHaveAttribute('aria-current', 'page');

    expect(within(screen.getByTestId('cts-profile')).getByRole('radio', { name: /Balanced/ })).toBeChecked();
    expect(within(screen.getByTestId('cts-mode')).getByRole('radio', { name: /Provider/ })).toBeChecked();
    expect(screen.getByTestId('cts-keep-count')).toHaveValue(200);
    expect(screen.getByTestId('cts-keep-days')).toHaveValue(180);
    expect(screen.getByTestId('cts-rule')).toHaveTextContent('request.header.undeclared on GET /pets — “Added by the gateway.” · no expiry');
    expect(within(screen.getByTestId('cts-gate-policy')).getByRole('radio', { name: /Warn/ })).toBeChecked();
    expect(screen.getByTestId('cts-agent-switch')).not.toBeChecked();
    expect(screen.queryByTestId('cts-read-only')).not.toBeInTheDocument();
    expect(calls).toEqual([{ method: 'GET', url: '/api/contracts/settings', body: null }]);

    expect(countHeaderActions(container)).toMatchObject({ primary: 1 });
    expect(pageGateViolations(container)).toEqual([]);
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
  });

  it('shows REST’s command, never an apiome one', async () => {
    await open();
    const block = screen.getByTestId('cts-commands');
    expect(block).toHaveTextContent('PUT /v1/tenants/{tenant}/contracts/settings');
    expect(block).toHaveTextContent('No apiome contract command writes workspace settings');
  });

  it('writes the docs fixture', async () => {
    const { container } = await open();
    writeA11yFixture('contracts-settings', liveMarkup(container.firstElementChild!));
  });
});

describe('Save changes', () => {
  it('is disabled with “No changes to save.” until something changes, then saves every setting', async () => {
    await open();
    expect(saveButton()).toBeDisabled();
    expect(screen.getByTestId('cts-save-note')).toHaveTextContent(NO_CHANGES);

    fireEvent.click(within(screen.getByTestId('cts-profile')).getByRole('radio', { name: /Strict/ }));
    fireEvent.click(within(screen.getByTestId('cts-mode')).getByRole('radio', { name: /Consumer/ }));
    fireEvent.change(screen.getByTestId('cts-keep-count'), { target: { value: '50' } });
    fireEvent.change(screen.getByTestId('cts-keep-days'), { target: { value: '30' } });
    fireEvent.click(within(screen.getByTestId('cts-gate-policy')).getByRole('radio', { name: /Block/ }));
    fireEvent.click(screen.getByTestId('cts-agent-switch'));
    expect(saveButton()).toBeEnabled();
    expect(screen.getByTestId('cts-save-note')).toBeEmptyDOMElement();

    fireEvent.click(saveButton());
    await waitFor(() => expect(screen.getByTestId('cts-message')).toHaveTextContent('Saved.'));
    const put = calls.find((call) => call.method === 'PUT');
    expect(put).toEqual({
      method: 'PUT',
      url: '/api/contracts/settings',
      body: {
        default_profile: 'strict',
        default_mode: 'consumer',
        run_keep_count: 50,
        run_keep_days: 30,
        ignore: [{ code: 'request.header.undeclared', operation: 'GET /pets', reason: 'Added by the gateway.' }],
        agent_run_start: true,
        gate_policy: 'block',
      },
    });
    expect(saveButton()).toBeDisabled();
    expect(screen.getByTestId('cts-keep-count')).toHaveValue(50);
  });

  it('is disabled for a retention REST would refuse, saying why', async () => {
    await open();
    fireEvent.change(screen.getByTestId('cts-keep-count'), { target: { value: '0' } });
    expect(saveButton()).toBeDisabled();
    expect(screen.getByTestId('cts-save-note')).toHaveTextContent('Keep between 1 and 10000 runs per contract.');
    fireEvent.change(screen.getByTestId('cts-keep-count'), { target: { value: '' } });
    expect(saveButton()).toBeDisabled();
  });

  it('shows a refusal and keeps the edits unsaved', async () => {
    write = () => ({ status: 422, body: { success: false, error: 'ignore[0].code "x" matches no rule code', code: 'contracts-settings-invalid' } });
    await open();
    fireEvent.click(screen.getByTestId('cts-agent-switch'));
    fireEvent.click(saveButton());
    await waitFor(() => expect(screen.getByTestId('cts-message')).toHaveTextContent('matches no rule code'));
    expect(screen.getByTestId('cts-message')).toHaveAttribute('role', 'alert');
    expect(saveButton()).toBeEnabled();
    expect(screen.getByTestId('cts-agent-switch')).toBeChecked();
  });
});

describe('ignore rules', () => {
  it('needs a reason before a rule can be added, then adds it unsaved', async () => {
    await open();
    fireEvent.click(screen.getByTestId('cts-add-rule'));
    expect(screen.getByTestId('cts-add-confirm')).toBeDisabled();
    expect(screen.getByTestId('cts-add-problem')).toHaveTextContent(RULE_NEEDS_REASON);

    fireEvent.change(screen.getByTestId('cts-add-code'), { target: { value: 'response.body.schema' } });
    fireEvent.change(screen.getByTestId('cts-add-reason'), { target: { value: 'Ids are strings in the gateway.' } });
    fireEvent.change(screen.getByTestId('cts-add-expires'), { target: { value: '2027-01-31' } });
    expect(screen.getByTestId('cts-add-confirm')).toBeEnabled();
    fireEvent.click(screen.getByTestId('cts-add-confirm'));

    expect(screen.getAllByTestId('cts-rule')).toHaveLength(2);
    expect(screen.getAllByTestId('cts-rule')[1]).toHaveTextContent('response.body.schema — “Ids are strings in the gateway.” · expires 2027-01-31');
    expect(screen.queryByTestId('cts-add-form')).not.toBeInTheDocument();
    expect(saveButton()).toBeEnabled();

    fireEvent.click(saveButton());
    await waitFor(() => expect(screen.getByTestId('cts-message')).toHaveTextContent('Saved.'));
    expect((calls.find((call) => call.method === 'PUT')?.body as { ignore: unknown[] }).ignore).toHaveLength(2);
  });

  it('refuses a bad expiry or a rule with no selector, naming it', async () => {
    await open();
    fireEvent.click(screen.getByTestId('cts-add-rule'));
    fireEvent.change(screen.getByTestId('cts-add-reason'), { target: { value: 'Why' } });
    expect(screen.getByTestId('cts-add-problem')).toHaveTextContent('Name a code, a pointer or an operation.');
    fireEvent.change(screen.getByTestId('cts-add-code'), { target: { value: 'x' } });
    fireEvent.change(screen.getByTestId('cts-add-expires'), { target: { value: 'next week' } });
    expect(screen.getByTestId('cts-add-problem')).toHaveTextContent('Write the expiry as YYYY-MM-DD.');
    expect(screen.getByTestId('cts-add-confirm')).toBeDisabled();
    fireEvent.click(screen.getByTestId('cts-add-cancel'));
    expect(screen.queryByTestId('cts-add-form')).not.toBeInTheDocument();
  });

  it('removes a rule, and says when none are left', async () => {
    await open();
    fireEvent.click(screen.getByTestId('cts-remove-rule'));
    expect(screen.getByTestId('cts-no-rules')).toBeInTheDocument();
    expect(saveButton()).toBeEnabled();
  });
});

describe('without contracts:delete', () => {
  it('is read-only under a neutral note, with no Save and no way to add a rule', async () => {
    read = () => ({ status: 200, body: { success: true, ...SAVED, can_edit: false } });
    const { container } = await open();
    expect(screen.getByTestId('cts-read-only')).toHaveTextContent(READ_ONLY_NOTE);
    expect(screen.queryByTestId('cts-save')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cts-add-rule')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cts-remove-rule')).not.toBeInTheDocument();
    for (const radio of screen.getAllByRole('radio')) expect(radio).toBeDisabled();
    expect(screen.getByTestId('cts-keep-count')).toBeDisabled();
    expect(screen.getByTestId('cts-agent-switch')).toBeDisabled();
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
  });
});

describe('loading and failing', () => {
  it('still loads under Strict Mode, which mounts every effect twice (as `next dev` does)', async () => {
    render(
      <React.StrictMode>
        <ContractsSettingsClient />
      </React.StrictMode>,
    );
    expect(await screen.findByTestId('cts-defaults')).toBeInTheDocument();
  });

  it('draws skeleton cards while reading', async () => {
    read = () => ({ status: 200, body: { success: true, ...SAVED } });
    render(<ContractsSettingsClient />);
    expect(screen.getByTestId('cts-loading')).toBeInTheDocument();
    expect(screen.queryByTestId('cts-save')).not.toBeInTheDocument();
    await screen.findByTestId('cts-defaults');
    expect(screen.queryByTestId('cts-loading')).not.toBeInTheDocument();
  });

  it('shows one banner with Try again when the read fails, and nothing editable', async () => {
    read = () => ({ status: 503, body: { success: false, error: 'Contracts are unavailable (apiome-rest not reachable). Try again shortly.' } });
    render(<ContractsSettingsClient />);
    const banner = await screen.findByTestId('cts-error');
    expect(banner).toHaveTextContent('Contracts are unavailable');
    expect(screen.queryByTestId('cts-defaults')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cts-save')).not.toBeInTheDocument();

    read = () => ({ status: 200, body: { success: true, ...SAVED } });
    fireEvent.click(within(banner).getByRole('button', { name: 'Try again' }));
    await screen.findByTestId('cts-defaults');
    expect(screen.queryByTestId('cts-error')).not.toBeInTheDocument();
  });
});
