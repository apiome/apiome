/**
 * Types and fetch helper for the Contracts publish gate (SCT-7.1, #7412).
 *
 * apiome-rest decides which saved contracts a version would break and whether the workspace's policy
 * warns or blocks; the UI fetches that assessment and presents it. The name says *contract tests*
 * because `contracts-publish-gate` is still a deprecated alias of another gate (SCT-1.1).
 */

export type ContractTestsGateStatus =
  | 'disabled'
  | 'no-contracts'
  | 'ok'
  | 'warning'
  | 'blocked'
  | 'checking'
  | 'unavailable';

/** How one bound contract stands against the version. */
export type ContractTestsContractState = 'failed' | 'checking' | 'not-run' | 'unchecked' | 'passed';

/** One bound contract, with the run behind its state. */
export interface ContractTestsGateContract {
  slug: string;
  name: string;
  owner: { slug: string; name: string } | null;
  state: ContractTestsContractState;
  run: number | null;
  /** A failing contract's first finding. */
  finding: { case: string; code: string | null; message: string } | null;
  uncheckedCases: number;
  /** Why a `not-run` contract could not be run. */
  detail: string | null;
}

export interface ContractTestsPublishGate {
  policy: 'off' | 'warn' | 'block';
  status: ContractTestsGateStatus;
  triggered: boolean;
  /** Publish is refused unless force-published with a reason. */
  blocked: boolean;
  /** How many contracts include this version; `contracts` lists at most 50. */
  total: number;
  counts: Partial<Record<ContractTestsContractState, number>>;
  contracts: ContractTestsGateContract[];
  reason: string | null;
  message: string;
}

const STATUS_LABELS: Record<ContractTestsGateStatus, string> = {
  blocked: 'Blocked',
  warning: 'Warning',
  checking: 'Checking',
  ok: 'Passed',
  unavailable: 'Not checked',
  'no-contracts': 'No contracts',
  disabled: 'Off',
};

/** The badge label for a gate status. */
export function contractTestsGateStatusLabel(status: string): string {
  return STATUS_LABELS[status as ContractTestsGateStatus] ?? 'Not checked';
}

/**
 * Whether the dialog draws the card: not without a bound contract, with the policy off, or for a
 * reader who may not see contracts.
 */
export function contractTestsGateIsVisible(gate: ContractTestsPublishGate | null): gate is ContractTestsPublishGate {
  return !!gate && gate.status !== 'disabled' && gate.status !== 'no-contracts' && gate.reason !== 'contracts-forbidden';
}

/** Whether the gate stops Publish in the dialog — the server's rule: only a force publish passes a block. */
export function contractTestsGateBlocksPublish(gate: ContractTestsPublishGate | null, force: boolean): boolean {
  return !!gate && gate.blocked && !force;
}

/**
 * Fetch the gate assessment for a revision via the Next.js proxy. Asking queues a run of each bound
 * contract that has none for this draft.
 *
 * @param projectId The project.
 * @param versionId The version's record id.
 * @param options An abort signal.
 * @returns The assessment.
 * @throws Error with the server message when the request fails.
 */
export async function fetchContractTestsPublishGate(
  projectId: string,
  versionId: string,
  options?: { signal?: AbortSignal }
): Promise<ContractTestsPublishGate> {
  const response = await fetch(
    `/api/projects/${encodeURIComponent(projectId)}/versions/${encodeURIComponent(versionId)}/contract-tests-publish-gate`,
    { method: 'GET', signal: options?.signal }
  );
  const data = await response.json().catch(() => null);
  if (!response.ok || !data || data.success === false) {
    const message = data && (data.error || data.detail);
    throw new Error(typeof message === 'string' ? message : `Failed to load the Contracts gate (HTTP ${response.status})`);
  }
  return data as ContractTestsPublishGate;
}
