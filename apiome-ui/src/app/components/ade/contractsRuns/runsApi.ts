/**
 * Browser calls of the run pages (SCT-6.5, #7407). Each goes through an `/api/*` proxy as the signed-in
 * user; tenancy and permissions are apiome-rest's. None of them throws: every answer is the value or a
 * {@link CallFailure} the page shows where it belongs.
 */

import { isObject } from '@lib/contracts-check-payload';
import type { RunRow } from '@lib/contracts-detail';
import { readRunDetail, type RunAgainProfile, type RunDetail, type RunDownloadFormat, type WorkspaceRunPage } from '@lib/contracts-runs';
import { failureOf, send, type CallFailure } from '../contractsCheck/checkApi';

export { failed, fetchProjects, fetchSpecDocument, fetchVersions, type CallFailure, type ProjectChoice, type VersionChoice } from '../contractsCheck/checkApi';
export { fetchContract } from '../contractsDetail/detailApi';

/** The address of something of a contract. */
function api(slug: string, suffix = ''): string {
  return `/api/contracts/${encodeURIComponent(slug)}${suffix}`;
}

/**
 * One page of the workspace's runs.
 *
 * @param query - The checked query ({@link import('@lib/contracts-runs').workspaceRunsQuery}).
 * @returns The page, newest first, or the failure.
 */
export async function fetchWorkspaceRuns(query: string): Promise<WorkspaceRunPage | CallFailure> {
  const answer = await send(`/api/contracts/runs?${query}`);
  if (!answer || answer.status >= 400 || !isObject(answer.body) || !Array.isArray(answer.body.items)) {
    return failureOf(answer, 'Could not load the runs');
  }
  return {
    items: answer.body.items as unknown as WorkspaceRunPage['items'],
    next_cursor: typeof answer.body.next_cursor === 'string' ? answer.body.next_cursor : null,
  };
}

/** A contract offered by the Runs page's contract filter. */
export interface ContractChoice {
  slug: string;
  name: string;
}

/**
 * The workspace's contracts, for the contract filter (the first 100, by handle).
 *
 * @returns The contracts, or the failure.
 */
export async function fetchContractChoices(): Promise<ContractChoice[] | CallFailure> {
  const answer = await send('/api/contracts?limit=100');
  if (!answer || answer.status >= 400 || !isObject(answer.body) || !Array.isArray(answer.body.items)) {
    return failureOf(answer, 'Could not load the contracts');
  }
  return answer.body.items.flatMap((raw) =>
    isObject(raw) && typeof raw.slug === 'string' ? [{ slug: raw.slug, name: typeof raw.name === 'string' ? raw.name : raw.slug }] : [],
  );
}

/**
 * One run, and its report once it has finished.
 *
 * @param slug - The contract's handle.
 * @param number - The run number.
 * @returns The run, or the failure (404 `contracts-run-pruned` for a run retention removed).
 */
export async function fetchRunDetail(slug: string, number: number): Promise<RunDetail | CallFailure> {
  const answer = await send(api(slug, `/runs/${number}`));
  const detail = answer && answer.status < 400 ? readRunDetail(answer.body) : null;
  return detail ?? failureOf(answer, 'Could not load the run');
}

/** How many earlier runs are read to find the one before a run (live runs among them are passed over). */
export const PREVIOUS_LOOKBACK = 10;

/**
 * The run of the same contract just before this one.
 *
 * @param slug - The contract's handle.
 * @param number - The run number.
 * @returns The run before it, `null` when this is the first, or the failure. Live runs (SCT-8.4) are
 *   passed over: they checked what a target answered, not the stored cases, so they are no "before".
 */
export async function fetchPreviousRun(slug: string, number: number): Promise<RunRow | null | CallFailure> {
  if (number <= 1) return null;
  const answer = await send(api(slug, `/runs?before=${number}&limit=${PREVIOUS_LOOKBACK}`));
  if (!answer || answer.status >= 400 || !isObject(answer.body) || !Array.isArray(answer.body.items)) {
    return failureOf(answer, 'Could not load the run before this one');
  }
  const rows = answer.body.items as unknown as RunRow[];
  return rows.find((row) => !row.live) ?? null;
}

/**
 * **Run again**: the contract's current revision against a version, with an optional strictness.
 *
 * @param slug - The contract's handle.
 * @param version - The version label, or `''` for the one the policy names.
 * @param profile - The strictness override, or `''` for the contract's own.
 * @returns The new run (finished, or `running` for a large contract), or the failure.
 */
export async function startRunAgain(slug: string, version: string, profile: RunAgainProfile): Promise<RunRow | CallFailure> {
  const body = { ...(version.trim() ? { version: version.trim() } : {}), ...(profile ? { profile } : {}) };
  const answer = await send(api(slug, '/runs'), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (!answer || answer.status >= 400 || !isObject(answer.body) || typeof answer.body.number !== 'number') {
    return failureOf(answer, 'The run could not be started');
  }
  return answer.body as unknown as RunRow;
}

/**
 * Where **Download** saves a run's report from.
 *
 * @param slug - The contract's handle.
 * @param number - The run number.
 * @param format - `junit`, `json` or `markdown`.
 * @returns The BFF address.
 */
export function runDownloadUrl(slug: string, number: number, format: RunDownloadFormat): string {
  return `${api(slug, `/runs/${number}/download`)}?format=${format}`;
}
