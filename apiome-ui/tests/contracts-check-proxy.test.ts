/**
 * @jest-environment node
 *
 * `POST /api/contracts/check` — SCT-6.2 (#7404): the check goes to apiome-rest as a stream, and a
 * request that is not JSON or has no body is refused without calling REST.
 */

const forwardSeedRequest = jest.fn();
jest.mock('@lib/contracts-rest', () => ({
  forwardSeedRequest: (...args: unknown[]) => forwardSeedRequest(...args),
  contractsError: (status: number, error: string) => Response.json({ success: false, error }, { status }),
}));

import { NextRequest } from 'next/server';
import { POST } from '../src/app/api/contracts/check/route';

const URL = 'http://localhost/api/contracts/check';

beforeEach(() => {
  forwardSeedRequest.mockReset();
  forwardSeedRequest.mockResolvedValue(Response.json({ verdict: 'passed', exchanges: [] }));
});

describe('POST /api/contracts/check', () => {
  it('hands the body to REST’s check as a stream, and answers what REST answers', async () => {
    const body = JSON.stringify({ spec: 'project/payments-api/3.1.0', input: 'curl https://a', source: 'curl' });
    const response = await POST(new NextRequest(URL, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body }));
    expect(await response.json()).toEqual({ verdict: 'passed', exchanges: [] });
    expect(forwardSeedRequest).toHaveBeenCalledTimes(1);
    const [path, stream] = forwardSeedRequest.mock.calls[0];
    expect(path).toBe('contracts/check');
    expect(await new Response(stream as ReadableStream).text()).toBe(body);
  });

  it('refuses a request that is not JSON without calling REST', async () => {
    const response = await POST(new NextRequest(URL, { method: 'POST', headers: { 'Content-Type': 'text/plain' }, body: 'curl https://a' }));
    expect(response.status).toBe(415);
    expect(await response.json()).toEqual({ success: false, error: 'Send the check as application/json.' });
    expect(forwardSeedRequest).not.toHaveBeenCalled();
  });

  it('refuses a request with no body without calling REST', async () => {
    const response = await POST(new NextRequest(URL, { method: 'POST', headers: { 'Content-Type': 'application/json' } }));
    expect(response.status).toBe(400);
    expect(forwardSeedRequest).not.toHaveBeenCalled();
  });
});
