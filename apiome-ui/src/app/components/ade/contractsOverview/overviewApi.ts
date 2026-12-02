/**
 * Browser calls for the **Contracts** landing (SCT-6.1, #7403), through `/api/contracts`.
 *
 * Each throws REST's message on a failure, so the page can show it (a 403 reads "Permission
 * denied").
 */

import { listQuery, type ContractPage, type ContractsSummary, type OverviewQuery } from '@lib/contracts-overview';

/**
 * Parse a proxy answer, throwing its `error` (or the fallback) when it is not a success.
 *
 * @param response - The proxy's response.
 * @param fallback - What to say when the answer names no error.
 * @returns The parsed body.
 */
export async function readJson<T>(response: Response, fallback: string): Promise<T> {
  const body = (await response.json().catch(() => ({}))) as unknown;
  if (!response.ok) {
    const error = body && typeof body === 'object' ? (body as Record<string, unknown>).error : undefined;
    throw new Error(typeof error === 'string' && error ? error : fallback);
  }
  return body as T;
}

/**
 * Turn a caught failure into the sentence to show.
 *
 * @param error - Whatever was caught.
 * @param fallback - What to say when the failure carried no message.
 * @returns The sentence.
 */
export function describeFailure(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

/**
 * One page of the table.
 *
 * @param state - The search, filter chip and page cursor.
 * @returns The page.
 */
export async function fetchContracts(state: Pick<OverviewQuery, 'q' | 'filter' | 'cursor'>): Promise<ContractPage> {
  return readJson<ContractPage>(
    await fetch(`/api/contracts?${listQuery(state)}`, { cache: 'no-store' }),
    'Could not load the contracts',
  );
}

/**
 * The workspace summary: counts per verdict, cases, projects and the contracts the strip names.
 *
 * @returns The summary.
 */
export async function fetchSummary(): Promise<ContractsSummary> {
  return readJson<ContractsSummary>(
    await fetch('/api/contracts?summary=1', { cache: 'no-store' }),
    'Could not load the contracts',
  );
}
