/**
 * Browser calls of **Check a payload** (SCT-6.2, #7404). Each goes through an `/api/*` proxy as the
 * signed-in user; tenancy and permissions are apiome-rest's. None of them throws: every answer is
 * the value or a {@link CallFailure} the page shows where it belongs.
 */

import { readReport, type CheckReport } from '@lib/contracts-check';
import { isObject, type Json } from '@lib/contracts-check-payload';
import type { ContractRow } from '@lib/contracts-overview';
import { loadRevisionDocument } from '@/app/utils/revision-document';

/** A call that did not succeed: what to say, REST's status and its code when it has one. */
export interface CallFailure {
  failure: string;
  status: number;
  code: string | null;
}

/** A project the **Against** card offers. */
export interface ProjectChoice {
  id: string;
  slug: string;
  name: string;
  /** It is a Catalog item (read only when Catalog items are asked for). */
  catalog?: boolean;
}

/** A version of the chosen project. */
export interface VersionChoice {
  /** The revision's id (the document's address). */
  id: string;
  /** The version label, e.g. `3.1.0` — what the spec reference carries. */
  label: string;
  /** `false` for a draft. */
  published: boolean;
}

/** What the page says when the network could not be reached. */
const UNREACHABLE = 'Apiome could not be reached. Try again shortly.';

/**
 * Whether an answer is a failure.
 *
 * @param answer - Any answer of this module.
 * @returns `true` for a {@link CallFailure}.
 */
export function failed(answer: unknown): answer is CallFailure {
  return isObject(answer) && typeof answer.failure === 'string';
}

/** Send one request and read its JSON; `null` when the network could not be reached. */
export async function send(url: string, init?: RequestInit): Promise<{ status: number; body: unknown } | null> {
  try {
    const response = await fetch(url, { cache: 'no-store', ...init });
    return { status: response.status, body: await response.json().catch(() => null) };
  } catch {
    return null;
  }
}

/** A proxy's refusal as a failure: its `error` (never raw JSON), else a sentence with the status. */
export function failureOf(answer: { status: number; body: unknown } | null, fallback: string): CallFailure {
  if (!answer) return { failure: UNREACHABLE, status: 503, code: null };
  const body = isObject(answer.body) ? answer.body : {};
  return {
    failure: typeof body.error === 'string' && body.error ? body.error : `${fallback} (${answer.status}).`,
    status: answer.status,
    code: typeof body.code === 'string' ? body.code : null,
  };
}

/**
 * The workspace's projects, by name.
 *
 * @param withCatalog - Read the Catalog items too (each marked `catalog`).
 * @returns The projects, or the failure.
 */
export async function fetchProjects(withCatalog = false): Promise<ProjectChoice[] | CallFailure> {
  const answer = await send(withCatalog ? '/api/projects?include_catalog=true' : '/api/projects');
  const body = answer && isObject(answer.body) ? answer.body : null;
  if (!answer || answer.status >= 400 || !body || !Array.isArray(body.projects)) {
    return failureOf(answer, 'Could not read the projects');
  }
  return body.projects
    .flatMap((raw): ProjectChoice[] => {
      if (!isObject(raw) || typeof raw.id !== 'string' || !raw.id) return [];
      const name = typeof raw.name === 'string' && raw.name.trim() ? raw.name.trim() : 'Untitled';
      return [{ id: raw.id, name, slug: typeof raw.slug === 'string' && raw.slug ? raw.slug : raw.id, ...(raw.publishable === false ? { catalog: true } : {}) }];
    })
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }));
}

/**
 * A project's versions, drafts included, in the order the versions page lists them.
 *
 * @param projectId - The project's id.
 * @returns The versions, or the failure.
 */
export async function fetchVersions(projectId: string): Promise<VersionChoice[] | CallFailure> {
  const answer = await send(`/api/versions?${new URLSearchParams({ projectId }).toString()}`);
  const body = answer && isObject(answer.body) ? answer.body : null;
  if (!answer || answer.status >= 400 || !body || !Array.isArray(body.versions)) {
    return failureOf(answer, 'Could not read the versions');
  }
  return body.versions.flatMap((raw): VersionChoice[] => {
    if (!isObject(raw) || typeof raw.id !== 'string') return [];
    const label = [raw.versionId, raw.version_id].find((value): value is string => typeof value === 'string' && value !== '');
    return label ? [{ id: raw.id, label, published: raw.published === true }] : [];
  });
}

/**
 * A version's OpenAPI document, parsed: the operations picker and each finding's spec fragment read it.
 *
 * @param projectId - The project's id.
 * @param versionId - The revision's id.
 * @param signal - Aborts the read.
 * @returns The document, or the failure (the check itself does not need it).
 */
export async function fetchSpecDocument(projectId: string, versionId: string, signal?: AbortSignal): Promise<Json | CallFailure> {
  try {
    const parsed = JSON.parse((await loadRevisionDocument(projectId, versionId, signal)).text) as unknown;
    return isObject(parsed) ? parsed : { failure: 'The version’s document could not be read.', status: 502, code: null };
  } catch (caught) {
    if (caught instanceof DOMException && caught.name === 'AbortError') throw caught;
    return {
      failure: caught instanceof Error && caught.message ? caught.message : 'The version’s document could not be read.',
      status: 502,
      code: null,
    };
  }
}

/**
 * Run the check. The payload goes to this one call and nowhere else.
 *
 * @param body - The request body (`checkBody`).
 * @param signal - Aborts the check.
 * @returns The report, or apiome-rest's refusal as text.
 */
export async function runCheck(body: Json, signal?: AbortSignal): Promise<CheckReport | CallFailure> {
  const answer = await send('/api/contracts/check', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  });
  if (!answer || answer.status >= 400) return failureOf(answer, 'The check could not run');
  return readReport(answer.body) ?? { failure: 'The check answered in a shape this page cannot read.', status: 502, code: null };
}

/**
 * The saved contracts bound to a project (at most 100), for the **Save as a contract case** picker.
 *
 * @param project - The project's handle.
 * @returns The contracts, or the failure.
 */
export async function fetchProjectContracts(project: string): Promise<ContractRow[] | CallFailure> {
  const answer = await send(`/api/contracts?${new URLSearchParams({ project, limit: '100' }).toString()}`);
  const body = answer && isObject(answer.body) ? answer.body : null;
  if (!answer || answer.status >= 400 || !body || !Array.isArray(body.items)) {
    return failureOf(answer, 'Could not read the contracts');
  }
  return body.items as ContractRow[];
}

/**
 * Add one case to a contract.
 *
 * @param slug - The contract's handle.
 * @param contractCase - The case (`caseOf`, or a trace case).
 * @param message - The revision's message.
 * @returns `true`, or apiome-rest's refusal.
 */
export async function saveCase(slug: string, contractCase: Json, message: string): Promise<true | CallFailure> {
  const answer = await send(`/api/contracts/${encodeURIComponent(slug)}/cases`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ cases: [contractCase], message }),
  });
  if (!answer || answer.status >= 400) return failureOf(answer, 'The case could not be saved');
  return true;
}
