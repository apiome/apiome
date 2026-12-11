/**
 * The one job poller of the UI (JOB-1.7, #7905).
 *
 * Every screen that starts background work follows the same rules:
 *
 * - A job-creating request may already answer with the finished result: apiome-rest waits a moment
 *   before it answers `202` (submit-and-wait). Pass that body as `initial` and nothing is polled.
 * - Otherwise read the job's status until it is done, waiting `Retry-After` seconds between reads
 *   when the server sends it (never less than `intervalMs`), up to `timeoutMs`.
 * - Unmounting aborts: pass an `AbortSignal` and the poll stops with an `AbortError`.
 *
 * `readJob` reads the shared job resource (`GET /api/jobs/{id}` → REST `GET /v1/jobs/{id}`); a
 * feature whose status carries more (an import's events and result) reads its own status route with
 * `readJson` and keeps the same loop.
 */

/** One status read: the body and the server's `Retry-After`, in seconds, when it sent one. */
export interface JobStatusRead<T> {
  data: T;
  retryAfterSeconds?: number | null;
}

/** The shared job resource's states; the last three are final. */
export type JobState = 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled';

/** The shared job resource, as REST `GET /v1/jobs/{id}` returns it. */
export interface JobResource {
  id: string;
  kind: string;
  state: JobState;
  done: boolean;
  progress: number | null;
  attempts: number;
  max_attempts: number;
  cancel_requested: boolean;
  result: Record<string, unknown> | null;
  result_ref: string | null;
  error: string | null;
  created_at: string | null;
  finished_at: string | null;
  links: { self: string; cancel: string };
}

/** Options of {@link pollJob}. */
export interface PollJobOptions<T> {
  /** Reads the status once. */
  read: (signal?: AbortSignal) => Promise<JobStatusRead<T>>;
  /** Whether a status is final. */
  isDone: (data: T) => boolean;
  /** A status already in hand (a `200` start response): returned at once when it is final. */
  initial?: T;
  /** The shortest pause between reads, in milliseconds (default 1000). */
  intervalMs?: number;
  /** The longest wait, in milliseconds (default 60000). */
  timeoutMs?: number;
  /** Aborts the poll (an unmounting component). */
  signal?: AbortSignal;
  /** Called with every status read (a progress line). */
  onUpdate?: (data: T) => void;
  /** Pause (tests pass a fake). */
  sleep?: (ms: number, signal?: AbortSignal) => Promise<void>;
  /** Clock in milliseconds (tests pass a fake). */
  now?: () => number;
}

/** The longest `Retry-After` the UI honours, so a confused server cannot freeze a screen. */
const MAX_RETRY_AFTER_SECONDS = 60;

/** The job did not finish within `timeoutMs`; `last` is the last status read, if any. */
export class JobPollTimeoutError<T = unknown> extends Error {
  readonly last: T | undefined;

  constructor(last: T | undefined) {
    super('The job is taking longer than expected.');
    this.name = 'JobPollTimeoutError';
    this.last = last;
  }
}

/** An `AbortError` like the one `fetch` throws. */
function abortError(): Error {
  const error = new Error('The job poll was aborted.');
  error.name = 'AbortError';
  return error;
}

/**
 * Wait `ms` milliseconds, or reject with an `AbortError` when `signal` aborts first.
 *
 * @param ms - Milliseconds.
 * @param signal - Optional abort signal.
 */
export function abortableSleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(abortError());
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    function onAbort() {
      clearTimeout(timer);
      reject(abortError());
    }
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}

/**
 * Read a `Retry-After` header given in seconds.
 *
 * @param value - The header value, or `null`.
 * @returns The seconds (at most 60), or `null` when absent or not a non-negative number.
 */
export function parseRetryAfter(value: string | null | undefined): number | null {
  if (value == null || value.trim() === '') return null;
  const seconds = Number(value.trim());
  if (!Number.isFinite(seconds) || seconds < 0) return null;
  return Math.min(seconds, MAX_RETRY_AFTER_SECONDS);
}

/**
 * Poll a job until it is done.
 *
 * @param options - See {@link PollJobOptions}.
 * @returns The final status.
 * @throws {JobPollTimeoutError} When the job is not done within `timeoutMs`.
 * @throws An `AbortError` when `signal` aborts; whatever `read` throws (a failed request).
 */
export async function pollJob<T>(options: PollJobOptions<T>): Promise<T> {
  const {
    read,
    isDone,
    initial,
    intervalMs = 1000,
    timeoutMs = 60_000,
    signal,
    onUpdate,
    sleep = abortableSleep,
    now = Date.now,
  } = options;
  if (initial !== undefined) {
    onUpdate?.(initial);
    if (isDone(initial)) return initial;
  }
  const deadline = now() + timeoutMs;
  let last: T | undefined = initial;
  let retryAfterMs = 0;
  for (;;) {
    const remaining = deadline - now();
    if (remaining <= 0) throw new JobPollTimeoutError(last);
    await sleep(Math.min(Math.max(intervalMs, retryAfterMs), remaining), signal);
    if (signal?.aborted) throw abortError();
    const status = await read(signal);
    last = status.data;
    retryAfterMs = (status.retryAfterSeconds ?? 0) * 1000;
    onUpdate?.(status.data);
    if (isDone(status.data)) return status.data;
  }
}

/** A BFF error body (`{ success: false, error }`). */
interface BffError {
  success?: boolean;
  error?: string;
}

/**
 * Read a JSON status from a same-origin route, with its `Retry-After`.
 *
 * @param url - The route, such as `/api/catalog/import/{jobId}`.
 * @param signal - Optional abort signal.
 * @returns The body and `Retry-After`.
 * @throws An `Error` with the route's message when it answers an error.
 */
export async function readJson<T>(url: string, signal?: AbortSignal): Promise<JobStatusRead<T>> {
  const response = await fetch(url, { signal, cache: 'no-store' });
  const data = (await response.json().catch(() => ({}))) as T & BffError;
  if (!response.ok || data?.success === false) {
    throw new Error(data?.error || 'Failed to check the job.');
  }
  // A stubbed response may carry no headers at all; that is simply "no Retry-After".
  return { data, retryAfterSeconds: parseRetryAfter(response.headers?.get?.('retry-after')) };
}

/**
 * Read the shared job resource through the BFF (`GET /api/jobs/{id}`).
 *
 * @param jobId - The job id.
 * @param signal - Optional abort signal.
 * @returns The job and `Retry-After`.
 */
export function readJob(jobId: string, signal?: AbortSignal): Promise<JobStatusRead<JobResource>> {
  return readJson<JobResource>(`/api/jobs/${encodeURIComponent(jobId)}`, signal);
}

/**
 * Whether a shared job resource is final.
 *
 * @param job - The job.
 */
export function isJobDone(job: Pick<JobResource, 'state'>): boolean {
  return job.state === 'succeeded' || job.state === 'failed' || job.state === 'cancelled';
}
