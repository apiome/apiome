/**
 * Browser calls of the **Contracts** list (SCT-6.3, #7405). Each goes through an `/api/*` proxy as
 * the signed-in user; tenancy and permissions are apiome-rest's. None of them throws: every answer
 * is the value or a {@link CallFailure} the page shows where it belongs.
 */

import { isObject, type Json } from '@lib/contracts-check-payload';
import type { ContractPage } from '@lib/contracts-overview';
import { listApiQuery, refusedText, type CreatedContract, type ImportPlan, type ListQuery } from '@lib/contracts-list';
import { failureOf, send, type CallFailure } from '../contractsCheck/checkApi';

export { failed, fetchProjects, fetchVersions, type CallFailure, type ProjectChoice, type VersionChoice } from '../contractsCheck/checkApi';

/** A team the **Owner team** select offers. */
export interface TeamChoice {
  id: string;
  slug: string;
  name: string;
}

/** A consumer of the chosen project the **Consumer** select offers. */
export interface ConsumerChoice {
  id: string;
  name: string;
}

/**
 * One page of the list.
 *
 * @param state - The list's state.
 * @returns The page, or the failure.
 */
export async function fetchList(
  state: Pick<ListQuery, 'q' | 'project' | 'owner' | 'label' | 'filter' | 'view' | 'cursor'>,
): Promise<ContractPage | CallFailure> {
  const answer = await send(`/api/contracts?${listApiQuery(state)}`);
  if (!answer || answer.status >= 400 || !isObject(answer.body) || !Array.isArray(answer.body.items)) {
    return failureOf(answer, 'Could not load the contracts');
  }
  return answer.body as unknown as ContractPage;
}

/**
 * The workspace's teams, by name (the owner filter and the form's **Owner team**).
 *
 * @returns The teams, or the failure (a role without `teams:view` gets one).
 */
export async function fetchTeams(): Promise<TeamChoice[] | CallFailure> {
  const answer = await send('/api/teams');
  const body = answer && isObject(answer.body) ? answer.body : null;
  if (!answer || answer.status >= 400 || !body || !Array.isArray(body.teams)) return failureOf(answer, 'Could not read the teams');
  return body.teams
    .flatMap((raw): TeamChoice[] =>
      isObject(raw) && typeof raw.id === 'string' && typeof raw.slug === 'string'
        ? [{ id: raw.id, slug: raw.slug, name: typeof raw.name === 'string' && raw.name ? raw.name : raw.slug }]
        : [],
    )
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }));
}

/**
 * The consumers registered for a project (the form's optional **Consumer**).
 *
 * @param project - The project's handle.
 * @returns The consumers, by name, or the failure.
 */
export async function fetchConsumers(project: string): Promise<ConsumerChoice[] | CallFailure> {
  const answer = await send(`/api/consumers/${encodeURIComponent(project)}`);
  const body = answer && isObject(answer.body) ? answer.body : null;
  if (!answer || answer.status >= 400 || !body || !Array.isArray(body.consumers)) {
    return failureOf(answer, 'Could not read the consumers');
  }
  return body.consumers
    .flatMap((raw): ConsumerChoice[] => {
      const consumer = isObject(raw) && isObject(raw.consumer) ? raw.consumer : null;
      if (!consumer || typeof consumer.id !== 'string') return [];
      const name = [consumer.name, consumer.slug].find((value): value is string => typeof value === 'string' && value !== '');
      return [{ id: consumer.id, name: name ?? consumer.id }];
    })
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }));
}

/** Send JSON with a method. */
function json(method: string, body?: unknown): RequestInit {
  return {
    method,
    headers: { 'Content-Type': 'application/json' },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  };
}

/**
 * Create a contract.
 *
 * @param body - The `POST /contracts` body.
 * @returns The created contract with its cases and advice, or the failure.
 */
export async function createContract(body: Json): Promise<CreatedContract | CallFailure> {
  const answer = await send('/api/contracts', json('POST', body));
  if (!answer || answer.status >= 400 || !isObject(answer.body) || !isObject(answer.body.contract)) {
    return failureOf(answer, 'The contract could not be created');
  }
  return answer.body as unknown as CreatedContract;
}

/** An import call's answer when it failed: the sentence, with the file's pointer in front. */
function importFailure(answer: { status: number; body: unknown } | null, fallback: string): CallFailure {
  const failure = failureOf(answer, fallback);
  return answer ? { ...failure, failure: refusedText(answer.body, failure.failure) } : failure;
}

/**
 * Ask what importing a file would do (nothing is saved).
 *
 * @param slug - The handle the file's name gives.
 * @param file - The file as dropped.
 * @returns REST's plan, or the refusal (with the pointer of the problem in the file).
 */
export async function planImport(slug: string, file: Blob): Promise<ImportPlan | CallFailure> {
  const answer = await send(`/api/contracts/${encodeURIComponent(slug)}/file?dry_run=1`, {
    method: 'PUT',
    headers: { 'Content-Type': file.type || 'application/yaml' },
    body: file,
  });
  if (!answer || answer.status >= 400 || !isObject(answer.body) || answer.body.dry_run !== true) {
    return importFailure(answer, 'The file could not be read');
  }
  return answer.body as unknown as ImportPlan;
}

/**
 * Import a file into a contract (create it first when the plan says so).
 *
 * @param slug - The handle.
 * @param file - The file as dropped.
 * @param plan - The dry run it was shown with.
 * @param message - The revision's message (`''` for REST's default).
 * @returns `true`, or the failure.
 */
export async function commitImport(slug: string, file: Blob, plan: ImportPlan, message: string): Promise<true | CallFailure> {
  if (plan.outcome === 'create' && plan.create) {
    const created = await createContract(plan.create);
    if ('failure' in created) return created;
  }
  const query = new URLSearchParams();
  if (message.trim()) query.set('message', message.trim());
  const head = plan.contract?.revision?.content_hash;
  if (plan.outcome === 'change' && head) query.set('ifMatch', head);
  const rendered = query.toString();
  const answer = await send(`/api/contracts/${encodeURIComponent(slug)}/file${rendered ? `?${rendered}` : ''}`, {
    method: 'PUT',
    headers: { 'Content-Type': file.type || 'application/yaml' },
    body: file,
  });
  if (!answer || answer.status >= 400) return importFailure(answer, 'The file could not be imported');
  return true;
}

/**
 * Start a run of a contract.
 *
 * @param slug - The handle.
 * @param version - The version to run against, or `''` for the one its policy names.
 * @returns `true`, or the failure.
 */
export async function runContract(slug: string, version: string): Promise<true | CallFailure> {
  const answer = await send(`/api/contracts/${encodeURIComponent(slug)}/runs`, json('POST', version.trim() ? { version: version.trim() } : {}));
  return answer && answer.status < 400 ? true : failureOf(answer, 'The run could not be started');
}

/**
 * Replace a contract's labels.
 *
 * @param slug - The handle.
 * @param labels - The whole new list.
 * @returns `true`, or the failure.
 */
export async function saveLabels(slug: string, labels: string[]): Promise<true | CallFailure> {
  const answer = await send(`/api/contracts/${encodeURIComponent(slug)}`, json('PATCH', { labels }));
  return answer && answer.status < 400 ? true : failureOf(answer, 'The labels could not be saved');
}

/**
 * Delete a contract (it moves to the Deleted view).
 *
 * @param slug - The handle.
 * @returns `true`, or the failure.
 */
export async function deleteContract(slug: string): Promise<true | CallFailure> {
  const answer = await send(`/api/contracts/${encodeURIComponent(slug)}`, { method: 'DELETE' });
  return answer && answer.status < 400 ? true : failureOf(answer, 'The contract could not be deleted');
}

/**
 * Restore a deleted contract.
 *
 * @param id - The deleted contract's id.
 * @returns `true`, or the failure.
 */
export async function restoreContract(id: string): Promise<true | CallFailure> {
  const answer = await send(`/api/contracts/${encodeURIComponent(id)}/restore`, { method: 'POST' });
  return answer && answer.status < 400 ? true : failureOf(answer, 'The contract could not be restored');
}

/**
 * Where a contract's file downloads from.
 *
 * @param slug - The handle.
 * @returns The proxy URL (`<slug>.contract.yaml`).
 */
export function downloadUrl(slug: string): string {
  return `/api/contracts/${encodeURIComponent(slug)}/file`;
}
