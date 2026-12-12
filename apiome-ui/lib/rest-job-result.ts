/**
 * Follow a REST `202` to the job's answer, on the server, for a BFF proxy route (JOB-1.16, #7999).
 *
 * Conversion (`POST /v1/catalog/{tenant}/{item}/convert`) and round-trip
 * (`POST /v1/export/{tenant}/roundtrip`) run in a worker. REST waits a moment and answers `200` with
 * the result when the job finishes in time; otherwise `202` with the job id and its result path. A
 * proxy route passes that reply here: a `200` (or an error) comes back untouched; a `202` is
 * followed by reading `GET /v1/jobs/{id}/result` until it is no longer `202` — the answer the request
 * would have given, with its own status — or until `timeoutMs`, when the last `202` comes back and
 * the caller can poll the job itself (`/api/jobs/{id}`).
 *
 * The browser code that calls these routes is unchanged: it still receives the result.
 */

/** What the proxy helpers (`proxyRestPost`, `proxyRestGet`) return. */
export interface RestReply {
  data: unknown;
  error: string | null;
  status: number;
  detail?: unknown;
}

/** Options of {@link followJobResult}. */
export interface FollowJobResultOptions {
  /** Pause between reads, in milliseconds (default 1000). */
  intervalMs?: number;
  /** The longest wait, in milliseconds (default 120000). */
  timeoutMs?: number;
  /** Pause (tests pass a fake). */
  sleep?: (ms: number) => Promise<void>;
  /** Clock in milliseconds (tests pass a fake). */
  now?: () => number;
}

const DEFAULT_INTERVAL_MS = 1000;
const DEFAULT_TIMEOUT_MS = 120_000;

/** The job id of a `202` body (`JobAccepted`), or `null`. */
export function acceptedJobId(data: unknown): string | null {
  if (data && typeof data === 'object' && 'job_id' in data) {
    const id = (data as { job_id?: unknown }).job_id;
    return typeof id === 'string' && id ? id : null;
  }
  return null;
}

/** The REST path (under the `/v1` base) of a job's answer. */
export function jobResultPath(jobId: string): string {
  return `/jobs/${encodeURIComponent(jobId)}/result`;
}

/**
 * Follow `reply` to the job's answer when it is a `202`.
 *
 * @param reply The REST reply of the job-creating request.
 * @param read Reads one REST path (usually `(path) => proxyRestGet(user, path)`).
 * @param options Interval, timeout and test seams.
 * @returns The job's answer, or `reply` itself when it is not a `202` with a job id, or the last
 *   `202` when the job outlasted `timeoutMs`.
 */
export async function followJobResult(
  reply: RestReply,
  read: (path: string) => Promise<RestReply>,
  options: FollowJobResultOptions = {},
): Promise<RestReply> {
  const jobId = reply.status === 202 ? acceptedJobId(reply.data) : null;
  if (!jobId) return reply;
  const interval = options.intervalMs ?? DEFAULT_INTERVAL_MS;
  const timeout = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
  const sleep = options.sleep ?? ((ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms)));
  const now = options.now ?? (() => Date.now());
  const deadline = now() + timeout;
  let last = reply;
  while (now() < deadline) {
    await sleep(Math.min(interval, Math.max(0, deadline - now())));
    const next = await read(jobResultPath(jobId));
    if (next.status !== 202) return next;
    last = { ...next, data: reply.data };
  }
  return last;
}
