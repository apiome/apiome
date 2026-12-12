/**
 * @jest-environment node
 *
 * Following a lint run (JOB-1.15, #7998): a lint route that answers 200 is passed through; a 202
 * is followed to the run's end and answered as the report, or as the run's failure.
 */

import { fetchLintReport, LINT_PREFER_WAIT_SECONDS, restUrl } from '@lib/lint-run';

const REST = 'http://rest:8000/v1';
const LINT_URL = `${REST}/versions/acme/p1/r1/lint`;
const STATUS_PATH = '/v1/versions/acme/p1/r1/lint/runs/j1';

/** A JSON response with optional headers. */
function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
}

/** A fetch that answers each call in turn, repeating the last, and records the calls. */
function fakeFetch(...answers: Response[]) {
  let i = 0;
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const impl = jest.fn(async (url: string | URL | Request, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    const answer = answers[Math.min(i++, answers.length - 1)];
    return answer.clone();
  }) as unknown as typeof fetch;
  return { impl, calls };
}

/** A clock that moves only when the poller sleeps. */
function fakeClock() {
  const clock = { now: 0 };
  return {
    now: () => clock.now,
    sleep: async (ms: number) => {
      clock.now += ms;
    },
  };
}

const accepted = () => json({ job_id: 'j1', state: 'queued', status_path: STATUS_PATH }, 202, { 'Retry-After': '1' });

describe('restUrl', () => {
  it('resolves a /v1 path against the base URL origin', () => {
    expect(restUrl('http://rest:8000/v1', STATUS_PATH)).toBe(`http://rest:8000${STATUS_PATH}`);
    expect(restUrl('http://rest:8000/v1/', STATUS_PATH)).toBe(`http://rest:8000${STATUS_PATH}`);
  });
});

describe('fetchLintReport', () => {
  it('passes a finished report through and asks for the longest wait', async () => {
    const { impl, calls } = fakeFetch(json({ score: 90 }));
    const response = await fetchLintReport(LINT_URL, { headers: { Authorization: 'Bearer t' }, restBaseUrl: REST, fetchImpl: impl });
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ score: 90 });
    expect(calls).toHaveLength(1);
    expect((calls[0].init?.headers as Record<string, string>).Prefer).toBe(`wait=${LINT_PREFER_WAIT_SECONDS}`);
    expect((calls[0].init?.headers as Record<string, string>).Authorization).toBe('Bearer t');
  });

  it('passes an error through unchanged', async () => {
    const { impl } = fakeFetch(json({ detail: 'Revision not found' }, 404));
    const response = await fetchLintReport(LINT_URL, { headers: {}, restBaseUrl: REST, fetchImpl: impl });
    expect(response.status).toBe(404);
  });

  it('follows a 202 to the report', async () => {
    const { impl, calls } = fakeFetch(
      accepted(),
      json({ job_id: 'j1', state: 'running', done: false }, 200, { 'Retry-After': '2' }),
      json({ job_id: 'j1', state: 'succeeded', done: true, report: { score: 77 } })
    );
    const response = await fetchLintReport(LINT_URL, {
      headers: { Authorization: 'Bearer t' },
      restBaseUrl: REST,
      fetchImpl: impl,
      ...fakeClock(),
    });
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ score: 77 });
    expect(calls.map((c) => c.url)).toEqual([LINT_URL, `http://rest:8000${STATUS_PATH}`, `http://rest:8000${STATUS_PATH}`]);
    expect((calls[1].init?.headers as Record<string, string>).Authorization).toBe('Bearer t');
  });

  it('answers 500 with the error of a failed run', async () => {
    const { impl } = fakeFetch(accepted(), json({ job_id: 'j1', state: 'failed', done: true, error: 'boom' }));
    const response = await fetchLintReport(LINT_URL, { headers: {}, restBaseUrl: REST, fetchImpl: impl, ...fakeClock() });
    expect(response.status).toBe(500);
    expect(await response.json()).toEqual({ detail: 'boom' });
  });

  it('answers 409 for a cancelled run', async () => {
    const { impl } = fakeFetch(accepted(), json({ job_id: 'j1', state: 'cancelled', done: true }));
    const response = await fetchLintReport(LINT_URL, { headers: {}, restBaseUrl: REST, fetchImpl: impl, ...fakeClock() });
    expect(response.status).toBe(409);
  });

  it('answers 504 when the run is still going at the timeout', async () => {
    const { impl } = fakeFetch(accepted(), json({ job_id: 'j1', state: 'running', done: false }));
    const response = await fetchLintReport(LINT_URL, {
      headers: {},
      restBaseUrl: REST,
      fetchImpl: impl,
      timeoutMs: 5000,
      ...fakeClock(),
    });
    expect(response.status).toBe(504);
  });

  it('answers 502 when a 202 names no status path', async () => {
    const { impl } = fakeFetch(json({ job_id: 'j1' }, 202));
    const response = await fetchLintReport(LINT_URL, { headers: {}, restBaseUrl: REST, fetchImpl: impl });
    expect(response.status).toBe(502);
  });

  it('raises when the status read itself fails', async () => {
    const { impl } = fakeFetch(accepted(), json({ detail: 'Lint run not found: j1' }, 404));
    await expect(
      fetchLintReport(LINT_URL, { headers: {}, restBaseUrl: REST, fetchImpl: impl, ...fakeClock() })
    ).rejects.toThrow('Lint run not found: j1');
  });
});
