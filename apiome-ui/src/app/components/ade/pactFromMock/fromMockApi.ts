/**
 * The calls of **Generate a pact from a mock** (PFX-9.3, #7321; past traffic and scenarios, PFX-9.5, #7323). Each goes through an `/api/*`
 * proxy as the signed-in user; tenant scoping and the `pacts` permissions are REST's. None of them
 * throws: the page shows every answer where it belongs.
 */

import {
  readGenerateAnswer,
  readMockVersions,
  readSessions,
  type CaptureSessionList,
  type GenerateAnswer,
  type GenerateBody,
  type LinkBody,
  type MockVersion,
} from '@lib/pact-from-mock';
import {
  readScenarioMatrix,
  readTrafficSummary,
  type ScenarioMatrix,
  type TrafficSummary,
} from '@lib/pact-from-mock-sources';
import type { CallFailure } from '../pactPublish/publishApi';

/** A refusal with REST's code, when it has one. */
export interface CodedFailure extends CallFailure {
  code: string | null;
}

/** What the page says when the network could not be reached. */
const UNREACHABLE = 'Apiome could not be reached. Try again shortly.';

/**
 * Send one request and read its JSON.
 *
 * @param url - The proxy URL.
 * @param init - Fetch options.
 * @returns The status and the parsed body (`null` when it was not JSON), or `null` offline.
 */
async function send(
  url: string,
  init?: RequestInit,
): Promise<{ status: number; body: unknown } | null> {
  try {
    const response = await fetch(url, init);
    return { status: response.status, body: await response.json().catch(() => null) };
  } catch {
    return null;
  }
}

/** The proxy's `error`, or a sentence with the status. */
function errorOf(body: unknown, status: number, fallback: string): string {
  const message = (body as { error?: unknown } | null)?.error;
  return typeof message === 'string' && message ? message : `${fallback} (${status}).`;
}

/** A JSON `POST` / `PUT`. */
function json(method: string, body: unknown): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
}

/**
 * A project's versions, each with its hosted mock's state.
 *
 * @param projectId - The project's id.
 * @returns The versions, or the failure.
 */
export async function fetchMockVersions(projectId: string): Promise<MockVersion[] | CallFailure> {
  const answer = await send(`/api/versions?${new URLSearchParams({ projectId }).toString()}`);
  if (!answer) return { error: UNREACHABLE, status: 503 };
  if (answer.status >= 400)
    return {
      error: errorOf(answer.body, answer.status, 'Could not read the versions'),
      status: answer.status,
    };
  return (
    readMockVersions(answer.body) ?? {
      error: 'The versions came back in a shape this page cannot read.',
      status: 502,
    }
  );
}

/**
 * Switch a version's hosted mock on.
 *
 * @param versionId - The version record's id.
 * @param projectId - Its project's id.
 * @returns The version as it is now, or the refusal (only its creator or an admin may switch it).
 */
export async function turnMockOn(
  versionId: string,
  projectId: string,
): Promise<MockVersion | CallFailure> {
  const answer = await send(
    `/api/versions/${encodeURIComponent(versionId)}/mock`,
    json('PUT', { projectId, enabled: true }),
  );
  if (!answer) return { error: UNREACHABLE, status: 503 };
  if (answer.status >= 400)
    return {
      error: errorOf(answer.body, answer.status, 'Could not turn the mock on'),
      status: answer.status,
    };
  const version = readMockVersions({
    versions: [(answer.body as { version?: unknown } | null)?.version],
  })?.[0];
  return (
    version ?? {
      error: 'The mock was switched, but its answer could not be read. Reload the page.',
      status: 502,
    }
  );
}

/**
 * The capture sessions of one mock version and consumer.
 *
 * @param project - The project's slug.
 * @param version - The version label.
 * @param consumer - The consumer's name.
 * @returns The sessions and the retention, or the failure.
 */
export async function fetchSessions(
  project: string,
  version: string,
  consumer: string,
): Promise<CaptureSessionList | CallFailure> {
  const answer = await send(
    `/api/pact/from-mock/sessions?${new URLSearchParams({ project, version, consumer }).toString()}`,
  );
  if (!answer) return { error: UNREACHABLE, status: 503 };
  if (answer.status >= 400)
    return {
      error: errorOf(answer.body, answer.status, 'Could not read the captured calls'),
      status: answer.status,
    };
  return (
    readSessions(answer.body) ?? {
      error: 'The capture sessions came back in a shape this page cannot read.',
      status: 502,
    }
  );
}

/**
 * What a past-traffic filter holds, and the window's callers.
 *
 * @param query - `project`, `version`, `consumer`, and `since` / `caller` when set.
 * @returns The summary, or the failure.
 */
export async function fetchTrafficSummary(
  query: Record<string, string>,
): Promise<TrafficSummary | CallFailure> {
  const answer = await send(`/api/pact/from-mock/traffic?${new URLSearchParams(query).toString()}`);
  if (!answer) return { error: UNREACHABLE, status: 503 };
  if (answer.status >= 400)
    return {
      error: errorOf(answer.body, answer.status, 'Could not read the capture history'),
      status: answer.status,
    };
  return (
    readTrafficSummary(answer.body) ?? {
      error: 'The capture history came back in a shape this page cannot read.',
      status: 502,
    }
  );
}

/**
 * Operations × the mocked version's scenarios.
 *
 * @param project - The project's slug.
 * @param version - The version label.
 * @returns The matrix, or the failure.
 */
export async function fetchScenarioMatrix(
  project: string,
  version: string,
): Promise<ScenarioMatrix | CallFailure> {
  const answer = await send(
    `/api/pact/from-mock/scenarios?${new URLSearchParams({ project, version }).toString()}`,
  );
  if (!answer) return { error: UNREACHABLE, status: 503 };
  if (answer.status >= 400)
    return {
      error: errorOf(answer.body, answer.status, 'Could not read the mock’s scenarios'),
      status: answer.status,
    };
  return (
    readScenarioMatrix(answer.body) ?? {
      error: 'The scenarios came back in a shape this page cannot read.',
      status: 502,
    }
  );
}

/**
 * Delete a session and its calls (**Start clean**).
 *
 * @param id - The session.
 * @returns `null` when it is gone, or the refusal.
 */
export async function deleteSession(id: string): Promise<null | CallFailure> {
  const answer = await send(`/api/pact/from-mock/sessions/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  });
  if (!answer) return { error: UNREACHABLE, status: 503 };
  if (answer.status >= 400 && answer.status !== 404) {
    return {
      error: errorOf(answer.body, answer.status, 'Could not delete the captured calls'),
      status: answer.status,
    };
  }
  return null;
}

/**
 * Generate the pact from a session, past traffic or scenarios. Writes nothing.
 *
 * @param body - The source and the choices.
 * @returns The pact and report, or the refusal with REST's code.
 */
export async function generatePact(body: GenerateBody): Promise<GenerateAnswer | CodedFailure> {
  const answer = await send('/api/pact/from-mock/generate', json('POST', body));
  if (!answer) return { error: UNREACHABLE, status: 503, code: null };
  if (answer.status >= 400) {
    const code = (answer.body as { code?: unknown } | null)?.code;
    return {
      error: errorOf(answer.body, answer.status, 'The pact could not be generated'),
      status: answer.status,
      code: typeof code === 'string' ? code : null,
    };
  }
  return (
    readGenerateAnswer(answer.body) ?? {
      error: 'The generation came back in a shape this page cannot read.',
      status: 502,
      code: null,
    }
  );
}

/** A capture URL just created: shown this once. */
export interface CaptureLink {
  url: string;
  expiresAt: string | null;
}

/**
 * Create a private capture URL for a consumer that cannot add a header.
 *
 * @param body - The mock version and the consumer.
 * @returns The URL (with its token, shown once), or the refusal.
 */
export async function createCaptureLink(body: LinkBody): Promise<CaptureLink | CallFailure> {
  const answer = await send('/api/pact/from-mock/links', json('POST', body));
  if (!answer) return { error: UNREACHABLE, status: 503 };
  if (answer.status >= 400)
    return {
      error: errorOf(answer.body, answer.status, 'Could not create the capture URL'),
      status: answer.status,
    };
  const link = (answer.body ?? {}) as { url?: unknown; expires_at?: unknown };
  if (typeof link.url !== 'string' || !link.url)
    return { error: 'The capture URL was created, but its answer could not be read.', status: 502 };
  return { url: link.url, expiresAt: typeof link.expires_at === 'string' ? link.expires_at : null };
}

/**
 * The names of the workspace's pacticipants (the first page), to suggest as the consumer and the
 * provider. A failure suggests nothing: both fields take any name.
 *
 * @returns The names.
 */
export async function fetchPacticipantNames(): Promise<string[]> {
  const answer = await send('/api/pact/pacticipants');
  const list = (answer?.body as { pacticipants?: unknown } | null)?.pacticipants;
  if (!answer || answer.status >= 400 || !Array.isArray(list)) return [];
  return list.flatMap((raw) =>
    typeof (raw as { name?: unknown })?.name === 'string' ? [(raw as { name: string }).name] : [],
  );
}
