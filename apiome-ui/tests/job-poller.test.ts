/**
 * @jest-environment node
 *
 * The UI's one job poller (JOB-1.7, #7905): a finished start response is not polled, polling
 * follows `Retry-After`, gives up at its timeout and stops when aborted.
 */

import {
  abortableSleep,
  isJobDone,
  JobPollTimeoutError,
  parseRetryAfter,
  pollJob,
  readJson,
  type JobStatusRead,
} from '@lib/job-poller';

type Status = { state: string };

/** A clock that moves only when the poller sleeps. */
function fakeClock() {
  const clock = { now: 0, sleeps: [] as number[] };
  return {
    clock,
    now: () => clock.now,
    sleep: async (ms: number) => {
      clock.sleeps.push(ms);
      clock.now += ms;
    },
  };
}

/** A reader that answers each status in turn, repeating the last. */
function reader(...reads: Array<JobStatusRead<Status>>) {
  let i = 0;
  const read = jest.fn(async () => reads[Math.min(i++, reads.length - 1)]);
  return read;
}

const done = (status: Status) => status.state === 'completed';

describe('pollJob', () => {
  it('returns a finished start response without polling', async () => {
    const read = reader({ data: { state: 'running' } });
    const { now, sleep } = fakeClock();
    const result = await pollJob({ read, isDone: done, initial: { state: 'completed' }, now, sleep });
    expect(result).toEqual({ state: 'completed' });
    expect(read).not.toHaveBeenCalled();
  });

  it('polls until done, waiting the longer of the interval and Retry-After', async () => {
    const read = reader(
      { data: { state: 'queued' }, retryAfterSeconds: 3 },
      { data: { state: 'running' } },
      { data: { state: 'completed' } },
    );
    const updates: string[] = [];
    const { clock, now, sleep } = fakeClock();
    const result = await pollJob({
      read,
      isDone: done,
      initial: { state: 'queued' },
      intervalMs: 400,
      now,
      sleep,
      onUpdate: (status) => updates.push(status.state),
    });
    expect(result.state).toBe('completed');
    expect(clock.sleeps).toEqual([400, 3000, 400]);
    expect(updates).toEqual(['queued', 'queued', 'running', 'completed']);
  });

  it('throws a timeout error carrying the last status', async () => {
    const read = reader({ data: { state: 'running' } });
    const { now, sleep } = fakeClock();
    const error = await pollJob({ read, isDone: done, intervalMs: 1000, timeoutMs: 2500, now, sleep }).catch((e) => e);
    expect(error).toBeInstanceOf(JobPollTimeoutError);
    expect((error as JobPollTimeoutError<Status>).last).toEqual({ state: 'running' });
    expect(read).toHaveBeenCalledTimes(3);
  });

  it('stops with an AbortError when aborted', async () => {
    const controller = new AbortController();
    controller.abort();
    const error = await pollJob({ read: reader({ data: { state: 'running' } }), isDone: done, signal: controller.signal }).catch((e) => e);
    expect(error.name).toBe('AbortError');
  });

  it('passes a failed read on', async () => {
    const read = jest.fn(async () => {
      throw new Error('Failed to check import status.');
    });
    const { now, sleep } = fakeClock();
    await expect(pollJob({ read, isDone: done, now, sleep })).rejects.toThrow('Failed to check import status.');
  });
});

describe('helpers', () => {
  it('parses Retry-After seconds and ignores anything else', () => {
    expect(parseRetryAfter(null)).toBeNull();
    expect(parseRetryAfter('2')).toBe(2);
    expect(parseRetryAfter('600')).toBe(60);
    expect(parseRetryAfter('-1')).toBeNull();
    expect(parseRetryAfter('Wed, 21 Oct 2026 07:28:00 GMT')).toBeNull();
  });

  it('knows the final job states', () => {
    expect(isJobDone({ state: 'succeeded' })).toBe(true);
    expect(isJobDone({ state: 'cancelled' })).toBe(true);
    expect(isJobDone({ state: 'running' })).toBe(false);
  });

  it('rejects an aborted sleep', async () => {
    const controller = new AbortController();
    const pending = abortableSleep(10_000, controller.signal);
    controller.abort();
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('reads a JSON status with its Retry-After, and throws the route error', async () => {
    const fetchMock = jest.fn()
      .mockResolvedValueOnce(Response.json({ success: true, state: 'running' }, { headers: { 'Retry-After': '2' } }))
      .mockResolvedValueOnce(Response.json({ success: false, error: 'Job not found' }, { status: 404 }));
    const original = global.fetch;
    global.fetch = fetchMock as unknown as typeof fetch;
    try {
      await expect(readJson<Status>('/api/jobs/j')).resolves.toEqual({
        data: { success: true, state: 'running' },
        retryAfterSeconds: 2,
      });
      await expect(readJson<Status>('/api/jobs/j')).rejects.toThrow('Job not found');
    } finally {
      global.fetch = original;
    }
  });
});
