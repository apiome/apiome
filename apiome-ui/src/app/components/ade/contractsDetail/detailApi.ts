/**
 * Browser calls of one contract's page (SCT-6.4, #7406). Each goes through an `/api/*` proxy as the
 * signed-in user; tenancy and permissions are apiome-rest's. None of them throws: every answer is
 * the value or a {@link CallFailure} the page shows where it belongs.
 *
 * Every case write sends the revision hash the cases were read at, so a contract someone else saved
 * in between answers 412 ({@link isConflict}) and nothing is overwritten.
 */

import { isObject, type Json } from '@lib/contracts-check-payload';
import {
  CONFLICT_CODE,
  readRunCases,
  type CaseAdvice,
  type ContractCase,
  type ContractDetail,
  type ContractStatus,
  type Revision,
  type RevisionHead,
  type RevisionRow,
  type RunCases,
  type RunRow,
} from '@lib/contracts-detail';
import { readLiveTargets, type LiveOption, type LiveTarget } from '@lib/contracts-live';
import { failureOf, send, type CallFailure } from '../contractsCheck/checkApi';

export { failed, fetchSpecDocument, fetchVersions, type CallFailure, type VersionChoice } from '../contractsCheck/checkApi';
export { deleteContract, downloadUrl, fetchConsumers, fetchTeams, type ConsumerChoice, type TeamChoice } from '../contractsList/listApi';

/** A contract's cases with the revision they are of. */
export interface CasesRead {
  items: ContractCase[];
  revision: RevisionHead;
}

/** What a case write answers: the contract, the cases it touched and what they resolve to. */
export interface CaseWritten {
  contract: ContractDetail;
  cases: ContractCase[];
  advice: CaseAdvice[];
}

/**
 * Whether a failed write lost to someone else's save (REST's 412).
 *
 * @param failure - The failure.
 * @returns `true` when the cases changed since they were read.
 */
export function isConflict(failure: CallFailure): boolean {
  return failure.status === 412 || failure.code === CONFLICT_CODE;
}

/** The address of something of a contract. */
function api(slug: string, suffix = ''): string {
  return `/api/contracts/${encodeURIComponent(slug)}${suffix}`;
}

/** Send JSON with a method. */
function json(method: string, body: unknown): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
}

/** Read one answer whose body must be an object passing `check`. */
async function read<T>(url: string, fallback: string, check: (body: Json) => boolean, init?: RequestInit): Promise<T | CallFailure> {
  const answer = await send(url, init);
  if (!answer || answer.status >= 400 || !isObject(answer.body) || !check(answer.body)) return failureOf(answer, fallback);
  return answer.body as unknown as T;
}

/**
 * The contract.
 *
 * @param slug - The handle.
 * @returns The contract, or the failure (status 404 when there is none with that handle).
 */
export function fetchContract(slug: string): Promise<ContractDetail | CallFailure> {
  return read<ContractDetail>(api(slug), 'Could not load the contract', (body) => typeof body.slug === 'string' && isObject(body.revision));
}

/**
 * The contract's cases, in order, with their revision.
 *
 * @param slug - The handle.
 * @returns The cases, or the failure.
 */
export function fetchCases(slug: string): Promise<CasesRead | CallFailure> {
  return read<CasesRead>(api(slug, '/cases'), 'Could not load the cases', (body) => Array.isArray(body.items) && isObject(body.revision));
}

/**
 * The contract's latest verdict per version its policy covers.
 *
 * @param slug - The handle.
 * @returns The status, or the failure.
 */
export function fetchStatus(slug: string): Promise<ContractStatus | CallFailure> {
  return read<ContractStatus>(api(slug, '/status'), 'Could not load the verdicts', (body) => Array.isArray(body.targets));
}

/**
 * The contract's newest runs.
 *
 * @param slug - The handle.
 * @param limit - How many.
 * @returns The runs, newest first, or the failure.
 */
export async function fetchRuns(slug: string, limit = 10): Promise<RunRow[] | CallFailure> {
  const answer = await read<{ items: RunRow[] }>(api(slug, `/runs?limit=${limit}`), 'Could not load the runs', (body) => Array.isArray(body.items));
  return 'failure' in answer ? answer : answer.items;
}

/**
 * One run, and each checked case's entry once it has finished.
 *
 * @param slug - The handle.
 * @param number - The run number.
 * @returns The run (its `entries` are empty while it is still checking), or the failure.
 */
export async function fetchRun(slug: string, number: number): Promise<RunCases | CallFailure> {
  const answer = await send(api(slug, `/runs/${number}`));
  if (!answer || answer.status >= 400 || !isObject(answer.body) || !isObject(answer.body.run)) return failureOf(answer, 'Could not load the run');
  return readRunCases(answer.body) ?? { run: answer.body.run as unknown as RunRow, entries: new Map() };
}

/**
 * Start a run of the contract.
 *
 * @param slug - The handle.
 * @param version - The version to run against, or `''` for the one its policy names.
 * @param live - For **Run live…** (SCT-8.4): the verification target the cases' requests are sent to.
 * @returns The run — finished, or `running` for a large contract — or the failure.
 */
export function startRun(slug: string, version = '', live: LiveOption | null = null): Promise<RunRow | CallFailure> {
  const body = { ...(version.trim() ? { version: version.trim() } : {}), ...(live ? { live } : {}) };
  return read<RunRow>(api(slug, '/runs'), 'The run could not be started', (answer) => typeof answer.number === 'number', json('POST', body));
}

/**
 * The workspace's verification targets, for **Run live…**.
 *
 * @returns The targets (the ones a live run can use first), or the failure.
 */
export async function fetchLiveTargets(): Promise<LiveTarget[] | CallFailure> {
  const answer = await send('/api/verification-targets');
  if (!answer || answer.status >= 400) return failureOf(answer, 'Could not read the verification targets');
  return readLiveTargets(answer.body);
}

/**
 * The contract's revisions, newest first.
 *
 * @param slug - The handle.
 * @param limit - How many.
 * @returns The revisions and whether older ones exist, or the failure.
 */
export function fetchRevisions(slug: string, limit = 50): Promise<{ items: RevisionRow[]; next_before: number | null } | CallFailure> {
  return read(api(slug, `/revisions?limit=${limit}`), 'Could not load the revisions', (body) => Array.isArray(body.items));
}

/**
 * One revision with its cases as they were saved.
 *
 * @param slug - The handle.
 * @param number - The revision number.
 * @returns The revision, or the failure.
 */
export function fetchRevision(slug: string, number: number): Promise<Revision | CallFailure> {
  return read<Revision>(api(slug, `/revisions/${number}`), 'Could not load the revision', (body) => Array.isArray(body.cases));
}

/** A case write's answer, read. */
async function written(url: string, init: RequestInit, fallback: string): Promise<CaseWritten | CallFailure> {
  const answer = await send(url, init);
  if (!answer || answer.status >= 400 || !isObject(answer.body) || !isObject(answer.body.contract)) return failureOf(answer, fallback);
  const advice = isObject(answer.body.advice) && Array.isArray(answer.body.advice.cases) ? answer.body.advice.cases : [];
  return {
    contract: answer.body.contract as unknown as ContractDetail,
    cases: (Array.isArray(answer.body.cases) ? answer.body.cases : []) as ContractCase[],
    advice: advice as CaseAdvice[],
  };
}

/**
 * Edit, enable or disable one case.
 *
 * @param slug - The handle.
 * @param caseId - The case.
 * @param changes - The changed fields.
 * @param ifMatch - The revision hash the cases were read at.
 * @param message - The revision's message.
 * @returns The contract and the edited case, or the failure (see {@link isConflict}).
 */
export function saveCase(slug: string, caseId: string, changes: Json, ifMatch: string | null, message: string): Promise<CaseWritten | CallFailure> {
  return written(api(slug, `/cases/${caseId}`), json('PATCH', { ...changes, message, ...(ifMatch ? { ifMatch } : {}) }), 'The case could not be saved');
}

/**
 * Add one case at the end.
 *
 * @param slug - The handle.
 * @param contractCase - The case.
 * @param ifMatch - The revision hash the cases were read at.
 * @param message - The revision's message.
 * @returns The contract and the new case, or the failure.
 */
export function addCase(slug: string, contractCase: Json, ifMatch: string | null, message: string): Promise<CaseWritten | CallFailure> {
  return written(api(slug, '/cases'), json('POST', { cases: [contractCase], message, ...(ifMatch ? { ifMatch } : {}) }), 'The case could not be added');
}

/**
 * Delete one case.
 *
 * @param slug - The handle.
 * @param caseId - The case.
 * @param ifMatch - The revision hash the cases were read at.
 * @param message - The revision's message.
 * @returns The contract and the remaining cases, or the failure.
 */
export function removeCase(slug: string, caseId: string, ifMatch: string | null, message: string): Promise<CaseWritten | CallFailure> {
  const query = new URLSearchParams({ message, ...(ifMatch ? { ifMatch } : {}) });
  return written(api(slug, `/cases/${caseId}?${query.toString()}`), { method: 'DELETE' }, 'The case could not be deleted');
}

/**
 * Put the cases in a new order.
 *
 * @param slug - The handle.
 * @param order - Every case id, in the new order.
 * @param ifMatch - The revision hash the cases were read at.
 * @param message - The revision's message.
 * @returns The contract and every case in its new place, or the failure.
 */
export function reorder(slug: string, order: string[], ifMatch: string | null, message: string): Promise<CaseWritten | CallFailure> {
  return written(api(slug, '/cases/reorder'), json('POST', { order, message, ...(ifMatch ? { ifMatch } : {}) }), 'The cases could not be reordered');
}

/**
 * Change the contract's settings.
 *
 * @param slug - The handle.
 * @param changes - The changed settings.
 * @returns The contract as saved, or the failure (a 422 names the setting).
 */
export async function saveSettings(slug: string, changes: Json): Promise<ContractDetail | CallFailure> {
  const answer = await written(api(slug), json('PATCH', changes), 'The settings could not be saved');
  return 'failure' in answer ? answer : answer.contract;
}
