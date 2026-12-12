/**
 * Following a REST `202` to the job's answer in a BFF proxy route (JOB-1.16, #7999).
 */
import * as fs from 'fs';
import * as path from 'path';

import { acceptedJobId, followJobResult, jobResultPath, type RestReply } from '@lib/rest-job-result';

const ACCEPTED: RestReply = {
  data: { job_id: 'job-1', kind: 'convert.preview', state: 'queued', result_path: '/v1/jobs/job-1/result' },
  error: null,
  status: 202,
};

/** A fake clock the fake sleep advances. */
function clock() {
  let t = 0;
  return { now: () => t, sleep: async (ms: number) => void (t += ms) };
}

describe('followJobResult', () => {
  it('returns a reply that is not a 202 untouched, reading nothing', async () => {
    const read = jest.fn();
    const ok: RestReply = { data: { status: 'pass' }, error: null, status: 200 };
    await expect(followJobResult(ok, read)).resolves.toBe(ok);
    const refused: RestReply = { data: null, error: 'Not found', status: 404 };
    await expect(followJobResult(refused, read)).resolves.toBe(refused);
    expect(read).not.toHaveBeenCalled();
  });

  it('reads the job result until it is no longer a 202', async () => {
    const replies: RestReply[] = [
      { data: { state: 'running' }, error: null, status: 202 },
      { data: { status: 'pass' }, error: null, status: 200 },
    ];
    const read = jest.fn(async () => replies.shift() as RestReply);
    const result = await followJobResult(ACCEPTED, read, { ...clock(), intervalMs: 10 });
    expect(result).toEqual({ data: { status: 'pass' }, error: null, status: 200 });
    expect(read).toHaveBeenCalledTimes(2);
    expect(read).toHaveBeenCalledWith('/jobs/job-1/result');
  });

  it("passes the job's refusal on with its status", async () => {
    const read = jest.fn(async () => ({ data: null, error: 'No captured source', status: 422 }));
    const result = await followJobResult(ACCEPTED, read, clock());
    expect(result.status).toBe(422);
    expect(result.error).toBe('No captured source');
  });

  it('gives back the accepted job when the wait runs out', async () => {
    const read = jest.fn(async () => ({ data: { state: 'running' }, error: null, status: 202 }));
    const result = await followJobResult(ACCEPTED, read, { ...clock(), intervalMs: 1000, timeoutMs: 3000 });
    expect(result.status).toBe(202);
    expect(acceptedJobId(result.data)).toBe('job-1');
    expect(read).toHaveBeenCalledTimes(3);
  });

  it('builds the result path and reads the job id safely', () => {
    expect(jobResultPath('a/b')).toBe('/jobs/a%2Fb/result');
    expect(acceptedJobId({ job_id: '' })).toBeNull();
    expect(acceptedJobId(null)).toBeNull();
  });
});

describe('the conversion and round-trip proxies follow a 202', () => {
  const routes = [
    'src/app/api/export/roundtrip/route.ts',
    'src/app/api/catalog/[itemId]/convert/route.ts',
  ];
  it.each(routes)('%s uses followJobResult with proxyRestGet', (route: string) => {
    const src = fs.readFileSync(path.resolve(__dirname, '..', route), 'utf8');
    expect(src).toContain('followJobResult');
    expect(src).toContain('proxyRestGet');
  });
});
