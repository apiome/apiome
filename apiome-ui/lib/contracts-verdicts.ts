/**
 * A project's contract count and latest verdicts — SCT-6.7 (#7409).
 *
 * The shape of `GET …/contracts/runs/by-version` and what its BFF route checks. Shown as links beside a
 * project, its versions and a Catalog item. Pure apart from the injected {@link RestCall}.
 */

import type { ContractVerdict } from '@lib/contracts-overview';
import { isObject } from '@lib/contracts-check-payload';
import { CONTRACTS_UNAVAILABLE, refusal, type ProxyAnswer, type RestCall } from '@lib/contracts-proxy';
import type { Picked } from '@lib/contracts-list';

/** How the contracts stand against one version. */
export interface VersionContracts {
  version_id: string;
  version_label: string;
  /** Live contracts with a finished run against this version. */
  contracts: number;
  verdict: ContractVerdict;
}

/** How a project's contracts stand. */
export interface ProjectContracts {
  contracts: number;
  verdict: ContractVerdict;
  versions: VersionContracts[];
}

/**
 * Check the query of `GET /api/contracts/runs/by-version`.
 *
 * @param search - The browser's query.
 * @returns REST's query, or why it is refused.
 */
export function pickVerdictsQuery(search: URLSearchParams): Picked<string> {
  const extra = [...search.keys()].find((key) => key !== 'project');
  if (extra) return { ok: false, error: `${extra} is not a parameter of this request.` };
  if (search.getAll('project').length > 1) return { ok: false, error: 'The project parameter is given more than once.' };
  const project = (search.get('project') ?? '').trim();
  if (!project) return { ok: false, error: 'Give the project parameter.' };
  if (project.length > 200) return { ok: false, error: 'project is longer than 200 characters.' };
  return { ok: true, value: new URLSearchParams({ project }).toString() };
}

/**
 * Read a project's verdicts from REST.
 *
 * @param call - The REST call as the signed-in user.
 * @param query - The checked query.
 * @returns REST's answer with `success: true`, or its refusal.
 */
export async function readVerdicts(call: RestCall, query: string): Promise<ProxyAnswer> {
  const answer = await call('GET', `contracts/runs/by-version?${query}`);
  if (!answer) return { status: 503, body: { success: false, error: CONTRACTS_UNAVAILABLE } };
  if (answer.status >= 400) return refusal(answer.status, answer.body);
  return { status: 200, body: { success: true, ...(isObject(answer.body) ? answer.body : {}) } };
}

/**
 * The verdicts in an answer of the BFF route.
 *
 * @param body - The parsed answer.
 * @returns The verdicts, or `null` when the answer has another shape.
 */
export function projectContractsOf(body: unknown): ProjectContracts | null {
  if (!isObject(body) || typeof body.contracts !== 'number' || typeof body.verdict !== 'string' || !Array.isArray(body.versions)) {
    return null;
  }
  return body as unknown as ProjectContracts;
}
