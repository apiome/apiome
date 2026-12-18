/**
 * The mock scenario and correlation editors never save over settings they could not read, and do
 * not close over unsaved work without asking (RCU-70, #7874).
 *
 * The reported path: the GET fails (500, 403, network, expired session), a toast appears, and the
 * dialog draws the **empty** editor with Save enabled. Save then sends `PUT {scenarios: {}}` (chaos
 * omitted, which REST treats as clearing it) or `{correlation: null}`, wiping the stored settings.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';

import { MockCorrelationEditor } from '../src/app/components/ade/dashboard/MockCorrelationEditor';
import { MockScenarioEditor } from '../src/app/components/ade/dashboard/MockScenarioEditor';

jest.mock('sonner', () => ({
  toast: { success: jest.fn(), error: jest.fn() },
}));

const baseProps = {
  versionRecordId: 'rev-1',
  projectId: 'proj-1',
  versionLabel: '1.0.0',
  open: true,
};

type Reply = { ok: boolean; json: unknown } | Error;

/**
 * Answer the editor's main GET with `replies` in order (the last one repeats); the operations
 * catalogue and any write answer with success.
 */
function mockLoads(resource: 'scenarios' | 'correlation', replies: Reply[]) {
  let call = 0;
  (global.fetch as jest.Mock).mockImplementation(async (url: string, init?: RequestInit) => {
    if (init?.method) return { ok: true, json: async () => ({ success: true }) };
    if (String(url).includes('/mock/operations')) {
      return { ok: true, json: async () => ({ success: true, operations: [], fixtures: [] }) };
    }
    if (!String(url).includes(`/mock/${resource}`)) throw new Error(`Unexpected fetch: ${url}`);
    const reply = replies[Math.min(call, replies.length - 1)];
    call += 1;
    if (reply instanceof Error) throw reply;
    return { ok: reply.ok, json: async () => reply.json };
  });
}

const writes = () => (global.fetch as jest.Mock).mock.calls.filter(([, init]) => init?.method);
const escape = () => fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });

let consoleErrorSpy: jest.SpyInstance;

beforeEach(() => {
  jest.clearAllMocks();
  (global as { fetch: unknown }).fetch = jest.fn();
  consoleErrorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
});

afterEach(() => {
  consoleErrorSpy.mockRestore();
});

describe('MockScenarioEditor — a failed load', () => {
  const STORED = {
    success: true,
    scenarios: { 'quota-exceeded': { operations: { 'GET /pets': { responses: [{ status: 429 }] } } } },
    chaos: null,
  };

  it.each([
    ['a refused request', { ok: false, json: { success: false, error: 'Forbidden' } }, 'Forbidden'],
    ['a server error with no body', { ok: false, json: null }, 'Failed to load scenarios for v1.0.0.'],
    ['a network failure', new Error('offline'), 'Failed to load scenarios for v1.0.0.'],
  ])('shows an error state instead of the empty editor after %s', async (_label, reply, message) => {
    mockLoads('scenarios', [reply as Reply]);
    render(<MockScenarioEditor {...baseProps} onOpenChange={jest.fn()} />);

    const error = await screen.findByTestId('mock-scenario-load-error');
    expect(error).toHaveTextContent('Scenarios could not be loaded');
    expect(error).toHaveTextContent(message);
    // Nothing to save, and nothing that looks like "no scenarios defined".
    expect(screen.queryByTestId('mock-scenario-save')).not.toBeInTheDocument();
    expect(screen.queryByText(/No scenarios defined yet/)).not.toBeInTheDocument();
    expect(writes()).toHaveLength(0);
  });

  it('loads the stored scenarios on Retry', async () => {
    mockLoads('scenarios', [{ ok: false, json: { success: false, error: 'Session expired' } }, { ok: true, json: STORED }]);
    render(<MockScenarioEditor {...baseProps} onOpenChange={jest.fn()} />);

    fireEvent.click(await screen.findByRole('button', { name: 'Try again' }));

    await waitFor(() => expect(screen.getByLabelText('Scenario 1 name')).toHaveValue('quota-exceeded'));
    expect(screen.queryByTestId('mock-scenario-load-error')).not.toBeInTheDocument();
    expect(screen.getByTestId('mock-scenario-save')).toBeEnabled();
  });

  it('closes at once from the error state', async () => {
    mockLoads('scenarios', [{ ok: false, json: null }]);
    const onOpenChange = jest.fn();
    render(<MockScenarioEditor {...baseProps} onOpenChange={onOpenChange} />);

    await screen.findByTestId('mock-scenario-load-error');
    escape();
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });
});

describe('MockScenarioEditor — dismissal', () => {
  const EMPTY = { ok: true, json: { success: true, scenarios: {}, chaos: null } };

  it('closes at once when nothing was changed', async () => {
    mockLoads('scenarios', [EMPTY]);
    const onOpenChange = jest.fn();
    render(<MockScenarioEditor {...baseProps} onOpenChange={onOpenChange} />);

    await screen.findByTestId('mock-scenario-save');
    escape();
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(screen.queryByTestId('dialog-dismiss-confirm')).not.toBeInTheDocument();
  });

  it('asks before discarding unsaved changes, and keeps them on Keep editing', async () => {
    mockLoads('scenarios', [EMPTY]);
    const onOpenChange = jest.fn();
    render(<MockScenarioEditor {...baseProps} onOpenChange={onOpenChange} />);

    await screen.findByTestId('mock-scenario-save');
    fireEvent.click(screen.getByRole('button', { name: /add scenario/i }));
    fireEvent.change(screen.getByLabelText('Scenario 1 name'), { target: { value: 'slow' } });

    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(await screen.findByTestId('dialog-dismiss-confirm')).toHaveTextContent('Discard your scenario changes?');
    expect(onOpenChange).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('dialog-dismiss-keep'));
    await waitFor(() => expect(screen.queryByTestId('dialog-dismiss-confirm')).not.toBeInTheDocument());
    expect(onOpenChange).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Scenario 1 name')).toHaveValue('slow');
  });

  it('closes on Discard', async () => {
    mockLoads('scenarios', [EMPTY]);
    const onOpenChange = jest.fn();
    render(<MockScenarioEditor {...baseProps} onOpenChange={onOpenChange} />);

    await screen.findByTestId('mock-scenario-save');
    fireEvent.click(screen.getByRole('button', { name: /add scenario/i }));
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    fireEvent.click(await screen.findByTestId('dialog-dismiss-discard'));

    expect(onOpenChange).toHaveBeenCalledWith(false);
  });
});

describe('MockCorrelationEditor — a failed load', () => {
  it.each([
    ['a refused request', { ok: false, json: { success: false, error: 'Forbidden' } }, 'Forbidden'],
    ['a server error with no body', { ok: false, json: null }, 'Failed to load correlation for v1.0.0.'],
    ['a network failure', new Error('offline'), 'Failed to load correlation for v1.0.0.'],
  ])('shows an error state instead of the Off editor after %s', async (_label, reply, message) => {
    mockLoads('correlation', [reply as Reply]);
    render(<MockCorrelationEditor {...baseProps} onOpenChange={jest.fn()} />);

    const error = await screen.findByTestId('mock-correlation-load-error');
    expect(error).toHaveTextContent('Correlation could not be loaded');
    expect(error).toHaveTextContent(message);
    expect(screen.queryByTestId('mock-correlation-save')).not.toBeInTheDocument();
    expect(screen.queryByTestId('mock-correlation-modes')).not.toBeInTheDocument();
    expect(writes()).toHaveLength(0);
  });

  it('loads the stored block on Retry', async () => {
    mockLoads('correlation', [
      { ok: false, json: null },
      { ok: true, json: { success: true, correlation: { mode: 'path-params' } } },
    ]);
    render(<MockCorrelationEditor {...baseProps} onOpenChange={jest.fn()} />);

    fireEvent.click(await screen.findByRole('button', { name: 'Try again' }));

    await waitFor(() => expect(screen.getByLabelText('Match path parameters')).toBeChecked());
    expect(screen.getByTestId('mock-correlation-save')).toBeEnabled();
  });
});

describe('MockCorrelationEditor — dismissal', () => {
  const OFF = { ok: true, json: { success: true, correlation: null } };

  it('closes at once when nothing was changed', async () => {
    mockLoads('correlation', [OFF]);
    const onOpenChange = jest.fn();
    render(<MockCorrelationEditor {...baseProps} onOpenChange={onOpenChange} />);

    await screen.findByTestId('mock-correlation-save');
    escape();
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it('asks before discarding a changed mode', async () => {
    mockLoads('correlation', [OFF]);
    const onOpenChange = jest.fn();
    render(<MockCorrelationEditor {...baseProps} onOpenChange={onOpenChange} />);

    await screen.findByTestId('mock-correlation-save');
    fireEvent.click(screen.getByLabelText('Match path parameters'));
    escape();

    expect(await screen.findByTestId('dialog-dismiss-confirm')).toHaveTextContent(
      'Discard your correlation changes?',
    );
    expect(onOpenChange).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('dialog-dismiss-discard'));
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it('ignores Escape while a save is in flight', async () => {
    let finish: (value: unknown) => void = () => {};
    (global.fetch as jest.Mock).mockImplementation(async (url: string, init?: RequestInit) => {
      if (init?.method === 'PUT') return new Promise((resolve) => { finish = resolve; });
      if (String(url).includes('/mock/operations')) {
        return { ok: true, json: async () => ({ success: true, operations: [], fixtures: [] }) };
      }
      return { ok: true, json: async () => ({ success: true, correlation: null }) };
    });
    const onOpenChange = jest.fn();
    render(<MockCorrelationEditor {...baseProps} onOpenChange={onOpenChange} />);

    fireEvent.click(await screen.findByTestId('mock-correlation-save'));
    await screen.findByRole('button', { name: 'Saving…' });
    escape();
    expect(onOpenChange).not.toHaveBeenCalled();
    expect(screen.queryByTestId('dialog-dismiss-confirm')).not.toBeInTheDocument();

    finish({ ok: true, json: async () => ({ success: true, correlation: null }) });
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
  });
});
