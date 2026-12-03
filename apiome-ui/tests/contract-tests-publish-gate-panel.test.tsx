/**
 * The Publish dialog's Contracts card (SCT-7.1, #7412).
 *
 * One card per policy and state; failing contracts with owner, first finding and run; a card that asks
 * again while runs are made; a visible failure with a retry; and no card when there is nothing to say.
 */

import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import {
  CONTRACT_TESTS_POLL_MS,
  ContractTestsPublishGatePanel,
} from '../src/app/components/ade/dashboard/ContractTestsPublishGatePanel';
import {
  contractTestsFindingText,
  contractTestsGateBlocksPublish,
  contractTestsGateIsVisible,
  contractTestsGateStatusLabel,
  type ContractTestsGateContract,
  type ContractTestsPublishGate,
} from '../src/app/utils/contract-tests-publish-gate';

const PROJECT_ID = 'e8d8179b-66f4-4ad4-b462-f7d1c782f8cf';
const VERSION_ID = '71ff5cc0-df6c-48e7-aeb8-32d98df416d1';
const TEST_ID = 'contract-tests-publish-gate';

function contract(extra: Partial<ContractTestsGateContract> = {}): ContractTestsGateContract {
  return {
    slug: 'ledger-sync',
    name: 'Ledger sync',
    owner: null,
    state: 'passed',
    run: 12,
    finding: null,
    uncheckedCases: 0,
    detail: null,
    ...extra,
  };
}

const FAILING = contract({
  slug: 'mobile-checkout',
  name: 'Mobile checkout',
  owner: { slug: 'mobile', name: 'Mobile team' },
  state: 'failed',
  run: 148,
  finding: { case: 'Create a card payment', code: 'response.body.schema', message: 'receiptUrl is not declared.' },
});

const PASSED: ContractTestsPublishGate = {
  policy: 'warn',
  status: 'ok',
  triggered: false,
  blocked: false,
  total: 1,
  counts: { passed: 1 },
  contracts: [contract()],
  reason: null,
  message: '1 bound contract passes on this version.',
};

const BLOCKED: ContractTestsPublishGate = {
  ...PASSED,
  policy: 'block',
  status: 'blocked',
  triggered: true,
  blocked: true,
  total: 2,
  counts: { failed: 1, passed: 1 },
  contracts: [FAILING, contract({ uncheckedCases: 3 })],
  message: '1 of 2 bound contracts fails on this version.',
};

const CHECKING: ContractTestsPublishGate = {
  ...PASSED,
  status: 'checking',
  counts: { checking: 1 },
  contracts: [contract({ state: 'checking', run: null })],
  message: 'Checking 1 of 1 bound contract against this version. Publishing does not wait for these runs.',
};

function answer(gate: ContractTestsPublishGate) {
  return { ok: true, status: 200, json: async () => ({ success: true, ...gate }) };
}

function mockFetch(...gates: ContractTestsPublishGate[]) {
  const queue = [...gates];
  global.fetch = jest.fn(async () => answer(queue.length > 1 ? queue.shift()! : queue[0])) as unknown as typeof fetch;
}

function renderPanel(props: Partial<React.ComponentProps<typeof ContractTestsPublishGatePanel>> = {}) {
  return render(<ContractTestsPublishGatePanel projectId={PROJECT_ID} versionId={VERSION_ID} {...props} />);
}

describe('ContractTestsPublishGatePanel', () => {
  it('says what it is checking while the read is pending', () => {
    global.fetch = jest.fn(() => new Promise(() => {})) as unknown as typeof fetch;
    renderPanel();
    expect(screen.getByTestId(`${TEST_ID}-loading`)).toHaveTextContent('Checking contracts…');
  });

  it('lists a failing contract with its owner, first finding and run, and says it blocks', async () => {
    const onGateChange = jest.fn();
    mockFetch(BLOCKED);
    renderPanel({ onGateChange });
    expect(await screen.findByTestId(`${TEST_ID}-status`)).toHaveTextContent('Blocked');
    const [row] = screen.getAllByTestId(`${TEST_ID}-contract`);
    expect(row).toHaveTextContent('Mobile team');
    expect(row).toHaveTextContent('Create a card payment — receiptUrl is not declared.');
    expect(within(row).getByRole('link', { name: 'Mobile checkout' })).toHaveAttribute(
      'href',
      '/ade/dashboard/contracts/contracts/mobile-checkout'
    );
    expect(within(row).getByRole('link', { name: 'Run #148' })).toHaveAttribute(
      'href',
      '/ade/dashboard/contracts/runs/mobile-checkout/148'
    );
    expect(screen.getByText(/use force publish with a reason/)).toBeInTheDocument();
    expect(onGateChange).toHaveBeenLastCalledWith(expect.objectContaining({ blocked: true }));

    fireEvent.click(screen.getByRole('button', { name: 'Other contracts (1)' }));
    expect(screen.getByText('Passed · 3 cases unchecked')).toBeInTheDocument();
  });

  it('warns without claiming a block under the warn policy', async () => {
    mockFetch({ ...BLOCKED, policy: 'warn', status: 'warning', blocked: false });
    renderPanel();
    expect(await screen.findByTestId(`${TEST_ID}-status`)).toHaveTextContent('Warning');
    expect(screen.getByText(/Publishing is allowed/)).toBeInTheDocument();
    expect(screen.queryByText(/force publish/)).toBeNull();
  });

  it('shows a card when every contract passes', async () => {
    mockFetch(PASSED);
    renderPanel();
    expect(await screen.findByTestId(`${TEST_ID}-status`)).toHaveTextContent('Passed');
  });

  it('reads Checking, then asks again and shows the answer', async () => {
    jest.useFakeTimers();
    try {
      mockFetch(CHECKING, BLOCKED);
      renderPanel();
      await act(async () => {});
      expect(screen.getByTestId(`${TEST_ID}-status`)).toHaveTextContent('Checking');
      await act(async () => {
        await jest.advanceTimersByTimeAsync(CONTRACT_TESTS_POLL_MS);
      });
      expect(screen.getByTestId(`${TEST_ID}-status`)).toHaveTextContent('Blocked');
      await act(async () => {
        await jest.advanceTimersByTimeAsync(CONTRACT_TESTS_POLL_MS * 3);
      });
      expect(global.fetch).toHaveBeenCalledTimes(2);
    } finally {
      jest.useRealTimers();
    }
  });

  it.each([
    ['no contract is bound', { status: 'no-contracts', total: 0, counts: {}, contracts: [] }],
    ['the policy is off', { status: 'disabled', policy: 'off', total: 0, counts: {}, contracts: [] }],
    ['the reader may not see contracts', { status: 'unavailable', reason: 'contracts-forbidden', contracts: [] }],
  ] as const)('draws no card when %s', async (_why, extra) => {
    mockFetch({ ...PASSED, ...extra, contracts: [] });
    const { container } = renderPanel();
    await waitFor(() => expect(screen.queryByTestId(`${TEST_ID}-loading`)).toBeNull());
    expect(container).toBeEmptyDOMElement();
  });

  it('says why a contract could not be run, with a retry', async () => {
    mockFetch(
      {
        ...PASSED,
        status: 'unavailable',
        reason: 'contracts-unreadable',
        counts: { 'not-run': 1 },
        contracts: [contract({ state: 'not-run', run: null, detail: 'Unreadable.' })],
        message: 'Could not be run.',
      },
      PASSED
    );
    renderPanel();
    expect(await screen.findByTestId(`${TEST_ID}-status`)).toHaveTextContent('Not checked');
    fireEvent.click(screen.getByRole('button', { name: 'Contracts (1)' }));
    expect(screen.getByText('Unreadable.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.getByTestId(`${TEST_ID}-status`)).toHaveTextContent('Passed'));
  });

  it('says the check failed, with a retry that runs it again', async () => {
    global.fetch = jest.fn(async () => ({
      ok: false,
      status: 500,
      json: async () => ({ success: false, error: 'REST API unreachable.' }),
    })) as unknown as typeof fetch;
    const onGateChange = jest.fn();
    renderPanel({ onGateChange });
    const banner = await screen.findByTestId(`${TEST_ID}-error`);
    expect(banner).toHaveTextContent('REST API unreachable. Publishing is not blocked by this card.');
    expect(onGateChange).toHaveBeenLastCalledWith(null);
    mockFetch(BLOCKED);
    fireEvent.click(screen.getByRole('button', { name: /retry|try again/i }));
    expect(await screen.findByTestId(`${TEST_ID}-panel`)).toBeInTheDocument();
  });

  it('asks the version-scoped proxy route, and only while the dialog is open', async () => {
    mockFetch(PASSED);
    const { unmount } = renderPanel({ enabled: false });
    expect(global.fetch).not.toHaveBeenCalled();
    unmount();
    renderPanel();
    await screen.findByTestId(`${TEST_ID}-panel`);
    expect(global.fetch).toHaveBeenCalledWith(
      `/api/projects/${PROJECT_ID}/versions/${VERSION_ID}/contract-tests-publish-gate`,
      expect.objectContaining({ method: 'GET' })
    );
  });
});

describe('contract tests gate helpers', () => {
  it('blocks only a blocked verdict without force', () => {
    expect(contractTestsGateBlocksPublish(BLOCKED, false)).toBe(true);
    expect(contractTestsGateBlocksPublish(BLOCKED, true)).toBe(false);
    expect(contractTestsGateBlocksPublish(CHECKING, false)).toBe(false);
    expect(contractTestsGateBlocksPublish(null, false)).toBe(false);
  });

  it('labels an unknown status and hides a missing answer', () => {
    expect(contractTestsGateStatusLabel('mystery')).toBe('Not checked');
    expect(contractTestsGateIsVisible(null)).toBe(false);
  });
});

describe('a failing schema case', () => {
  const finding = { case: 'One order', code: 'payload.schema', message: 'id is missing.' };

  it('names its schema, or its pointer when it has no name', () => {
    const named = { ...finding, schema: { name: 'Order', pointer: '/components/schemas/Order' } };
    expect(contractTestsFindingText(named)).toBe('One order (schema Order) — id is missing.');
    const inline = { ...finding, schema: { name: null, pointer: '/paths/~1orders/post' } };
    expect(contractTestsFindingText(inline)).toBe('One order (schema /paths/~1orders/post) — id is missing.');
    expect(contractTestsFindingText({ ...finding, schema: null })).toBe('One order — id is missing.');
  });

  it('is listed on the card with its schema', async () => {
    const schema = { name: 'Order', pointer: '/components/schemas/Order' };
    mockFetch({ ...BLOCKED, contracts: [{ ...FAILING, finding: { ...finding, schema } }] });
    render(<ContractTestsPublishGatePanel projectId={PROJECT_ID} versionId={VERSION_ID} />);
    expect(await screen.findByText('One order (schema Order) — id is missing.')).toBeInTheDocument();
  });
});
