'use client';

/**
 * The Contracts card in the publish dialog — SCT-7.1 (#7412).
 *
 * Lists the saved contracts this version would break, each with its owner, first finding and a link
 * to the run. REST judges and REST refuses (422 `contractTestsPublishGate`); the card reports the
 * verdict and hands it to the screen, which holds the Publish button under a block.
 *
 * While runs are being made the card reads *Checking* and asks again every few seconds. There is no
 * card without a bound contract, with the policy off, or for a reader who may not see contracts.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { ChevronDown, ChevronRight, ClipboardCheck } from 'lucide-react';
import { Alert } from '../../ui/Alert';
import { Button } from '../../ui/Button';
import type { StatusTone } from '../../ui/statusVocabulary';
import {
  contractTestsFindingText,
  contractTestsGateIsVisible,
  contractTestsGateStatusLabel,
  fetchContractTestsPublishGate,
  type ContractTestsGateContract,
  type ContractTestsPublishGate,
} from '@/app/utils/contract-tests-publish-gate';
import { runRoute } from '@lib/contracts-runs';
import { PublishGateCard } from './PublishGateCard';

/** How often the card asks again while runs are being made. */
export const CONTRACT_TESTS_POLL_MS = 5000;

const GATE_STATUS_TONE: Readonly<Record<string, StatusTone>> = {
  blocked: 'danger',
  warning: 'warn',
  checking: 'accent',
  ok: 'ok',
  unavailable: 'outline',
};

const FRAME = { title: 'Contracts', icon: ClipboardCheck, testId: 'contract-tests-publish-gate' } as const;

export interface ContractTestsPublishGatePanelProps {
  projectId: string;
  versionId: string;
  /** Only fetch while the dialog is open. */
  enabled?: boolean;
  /** Reports every answer, and `null` when a read fails. */
  onGateChange?: (gate: ContractTestsPublishGate | null) => void;
}

/**
 * Render the Contracts verdict for publish. See {@link ContractTestsPublishGatePanelProps}.
 *
 * @returns The card, or nothing when there is nothing to say.
 */
export function ContractTestsPublishGatePanel({
  projectId,
  versionId,
  enabled = true,
  onGateChange,
}: ContractTestsPublishGatePanelProps) {
  const [gate, setGate] = useState<ContractTestsPublishGate | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [othersOpen, setOthersOpen] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const onGateChangeRef = useRef(onGateChange);
  useEffect(() => {
    onGateChangeRef.current = onGateChange;
  }, [onGateChange]);

  /** Read the assessment; a poll keeps the card it has on screen. */
  const load = useCallback(
    async (quiet = false) => {
      if (!enabled) return;
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      if (!quiet) setLoading(true);
      setError(null);
      let next: ContractTestsPublishGate | null = null;
      let failure: string | null = null;
      try {
        next = await fetchContractTestsPublishGate(projectId, versionId, { signal: controller.signal });
      } catch (e: unknown) {
        failure = e instanceof Error ? e.message : 'Failed to load the Contracts gate';
      }
      if (controller.signal.aborted) return;
      setGate(next);
      setError(failure);
      setLoading(false);
      onGateChangeRef.current?.(next);
    },
    [enabled, projectId, versionId]
  );

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- load-on-open fetch, aborted on close
    void load();
    return () => abortRef.current?.abort();
  }, [load]);

  // A run still open is asked about again, also when another contract already fails.
  const checking = (gate?.counts.checking ?? 0) > 0;
  useEffect(() => {
    if (!enabled || !checking) return;
    const timer = window.setTimeout(() => void load(true), CONTRACT_TESTS_POLL_MS);
    return () => window.clearTimeout(timer);
    // `gate` re-arms the timer after every answer.
  }, [enabled, checking, gate, load]);

  if (!enabled) return null;
  if (loading) return <PublishGateCard {...FRAME} loading="Checking contracts…" />;
  if (error) {
    return (
      <PublishGateCard
        {...FRAME}
        error={{
          title: "Couldn't check contracts",
          description: `${error} Publishing is not blocked by this card.`,
          onRetry: () => void load(),
        }}
      />
    );
  }
  if (!contractTestsGateIsVisible(gate)) return null;

  const failing = gate.contracts.filter((contract) => contract.state === 'failed');
  const others = gate.contracts.filter((contract) => contract.state !== 'failed');
  const unlisted = gate.total - gate.contracts.length;

  return (
    <PublishGateCard
      {...FRAME}
      status={{ label: contractTestsGateStatusLabel(gate.status), tone: GATE_STATUS_TONE[gate.status] ?? 'outline' }}
      warn={gate.triggered}
    >
      <p className="ver-gate__sub">{`Policy: ${gate.policy}`}</p>
      {gate.triggered ? (
        <Alert variant={gate.blocked ? 'error' : 'warning'} className="ver-gate__banner">
          {gate.message}
          {gate.blocked ? ' Fix the spec, or use force publish with a reason.' : ' Publishing is allowed.'}
        </Alert>
      ) : (
        <p className="ver-gate__note">{gate.message}</p>
      )}
      {failing.length > 0 ? (
        <ul className="ver-gate__findings">
          {failing.map((contract) => (
            <ContractRow key={contract.slug} contract={contract} />
          ))}
        </ul>
      ) : null}
      {others.length > 0 ? (
        <div className="ver-gate__disclosure">
          <button
            type="button"
            className="ver-gate__toggle"
            aria-expanded={othersOpen}
            onClick={() => setOthersOpen((open) => !open)}
          >
            {othersOpen ? <ChevronDown aria-hidden /> : <ChevronRight aria-hidden />}
            {`${failing.length > 0 ? 'Other contracts' : 'Contracts'} (${gate.total - (gate.counts.failed ?? 0)})`}
          </button>
          {othersOpen ? (
            <ul className="ver-gate__findings">
              {others.map((contract) => (
                <ContractRow key={contract.slug} contract={contract} />
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
      {unlisted > 0 ? <p className="ver-gate__truncated">{`${unlisted} more not listed.`}</p> : null}
      {gate.status === 'unavailable' ? (
        <Button variant="outline" size="sm" onClick={() => void load()}>
          Retry
        </Button>
      ) : null}
    </PublishGateCard>
  );
}

/** What a contract that does not fail has to say. */
function stateText(contract: ContractTestsGateContract): string {
  if (contract.state === 'checking') return 'Checking…';
  if (contract.state === 'not-run') return contract.detail ?? 'Could not be run.';
  if (contract.state === 'unchecked') return 'No case could be checked.';
  return contract.uncheckedCases > 0 ? `Passed · ${contract.uncheckedCases} cases unchecked` : 'Passed';
}

/**
 * One contract: its name, owner and run, then its first finding or its state. The links open a new
 * tab, so a half-filled publish form is kept.
 */
function ContractRow({ contract }: { contract: ContractTestsGateContract }) {
  return (
    <li className="ver-gate__finding" data-testid="contract-tests-publish-gate-contract">
      <Link
        href={`/ade/dashboard/contracts/contracts/${encodeURIComponent(contract.slug)}`}
        target="_blank"
        rel="noopener noreferrer"
        className="rvs-link"
      >
        {contract.name}
      </Link>
      <span className="ver-gate__path">{contract.owner?.name ?? 'No owner'}</span>
      {contract.run !== null ? (
        <Link
          href={runRoute(contract.slug, contract.run)}
          target="_blank"
          rel="noopener noreferrer"
          className="rvs-link"
        >
          {`Run #${contract.run}`}
        </Link>
      ) : null}
      <span className="ver-gate__message">
        {contract.finding ? contractTestsFindingText(contract.finding) : stateText(contract)}
      </span>
    </li>
  );
}
