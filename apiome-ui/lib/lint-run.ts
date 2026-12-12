/**
 * Read a lint report from apiome-rest, following a lint run when the report is not ready
 * (JOB-1.15, #7998).
 *
 * `GET /v1/versions/…/lint` and `GET /v1/catalog/…/lint` serve the report stored on the revision.
 * When there is none, or the content changed, a worker lints the revision: the route waits a moment
 * and answers `200` with the report, or `202` with `{ job_id, status_path }`. This helper asks for
 * the longest wait, and on a `202` polls `status_path` (waiting `Retry-After`) until the run is done,
 * then answers as the route would have: `200` with the report, or an error status with `detail`.
 *
 * Server-side only (the BFF proxies): it calls apiome-rest directly with the caller's headers.
 */
import { pollJob, parseRetryAfter, type JobState } from '@lib/job-poller';

/** A lint run as `GET …/lint/runs/{job_id}` returns it. */
export interface LintRunStatus {
  job_id: string;
  state: JobState;
  done: boolean;
  error?: string | null;
  report?: Record<string, unknown> | null;
}

/** The `202` body of a lint route. */
interface LintRunAccepted {
  job_id?: string;
  status_path?: string;
}

/** Options of {@link fetchLintReport}. */
export interface FetchLintReportOptions {
  /** Headers for every call (the caller's `Authorization`). */
  headers: Record<string, string>;
  /** apiome-rest's base URL, ending in `/v1` (the status path is resolved against its origin). */
  restBaseUrl: string;
  /** The longest time to follow a run, in milliseconds (default 120000). */
  timeoutMs?: number;
  /** The shortest pause between status reads, in milliseconds (default 1000). */
  intervalMs?: number;
  /** `fetch` (tests pass a fake). */
  fetchImpl?: typeof fetch;
  /** Pause (tests pass a fake). */
  sleep?: (ms: number, signal?: AbortSignal) => Promise<void>;
  /** Clock in milliseconds (tests pass a fake). */
  now?: () => number;
}

/** The wait asked of the lint route before it answers `202` (the server caps it). */
export const LINT_PREFER_WAIT_SECONDS = 10;

/** A JSON `Response`. */
function jsonResponse(body: unknown, status: number): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

/**
 * Resolve a REST path (`/v1/…`) against the base URL's origin.
 *
 * @param restBaseUrl - The REST base URL, such as `http://localhost:8000/v1`.
 * @param path - A path from a REST body, such as `/v1/versions/acme/p/r/lint/runs/j`.
 * @returns The absolute URL.
 */
export function restUrl(restBaseUrl: string, path: string): string {
  return `${restBaseUrl.replace(/\/+$/, '').replace(/\/v1$/, '')}${path}`;
}

/**
 * GET a lint route and return its report as one `Response`, following a lint run if needed.
 *
 * @param url - The lint route's absolute URL.
 * @param options - Headers, the REST base URL and polling options.
 * @returns The route's own response when it is not a `202`; otherwise `200` with the report once
 *   the run succeeded, or `500` (failed), `409` (cancelled) or `504` (still running at the
 *   timeout) with `{ detail }`.
 */
export async function fetchLintReport(url: string, options: FetchLintReportOptions): Promise<Response> {
  const {
    headers,
    restBaseUrl,
    timeoutMs = 120_000,
    intervalMs = 1000,
    fetchImpl = fetch,
    sleep,
    now,
  } = options;
  const first = await fetchImpl(url, {
    method: 'GET',
    headers: { ...headers, Prefer: `wait=${LINT_PREFER_WAIT_SECONDS}` },
    cache: 'no-store',
  });
  if (first.status !== 202) return first;

  const accepted = (await first.json().catch(() => ({}))) as LintRunAccepted;
  if (!accepted.status_path) {
    return jsonResponse({ detail: 'The lint run gave no status path.' }, 502);
  }
  const statusUrl = restUrl(restBaseUrl, accepted.status_path);
  let status: LintRunStatus;
  try {
    status = await pollJob<LintRunStatus>({
      read: async () => {
        const response = await fetchImpl(statusUrl, { method: 'GET', headers, cache: 'no-store' });
        const data = (await response.json().catch(() => ({}))) as LintRunStatus & { detail?: string };
        if (!response.ok) {
          throw new Error(data?.detail || `Lint run status failed (${response.status}).`);
        }
        return { data, retryAfterSeconds: parseRetryAfter(response.headers?.get?.('retry-after')) };
      },
      isDone: (data) => Boolean(data?.done),
      intervalMs: Math.max(intervalMs, (parseRetryAfter(first.headers?.get?.('retry-after')) ?? 0) * 1000),
      timeoutMs,
      sleep,
      now,
    });
  } catch (e) {
    if (e instanceof Error && e.name === 'JobPollTimeoutError') {
      return jsonResponse({ detail: 'The lint run is taking longer than expected. Try again shortly.' }, 504);
    }
    throw e;
  }
  if (status.state === 'succeeded' && status.report) return jsonResponse(status.report, 200);
  if (status.state === 'cancelled') return jsonResponse({ detail: 'The lint run was cancelled.' }, 409);
  return jsonResponse({ detail: status.error || 'The lint run failed.' }, 500);
}
