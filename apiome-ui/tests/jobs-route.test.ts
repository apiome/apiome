/**
 * @jest-environment node
 *
 * `/api/jobs/{jobId}` — the BFF for the shared job resource (JOB-1.7, #7905): GET reads REST
 * `GET /v1/jobs/{id}` and passes `Retry-After` on; DELETE cancels with `POST /v1/jobs/{id}/cancel`.
 */

const getAuthenticatedTenantContext = jest.fn();
jest.mock('@lib/primitives-api-proxy', () => ({
  getAuthenticatedTenantContext: () => getAuthenticatedTenantContext(),
  restErrorMessage: (data: { detail?: string }) => data?.detail ?? 'Request failed',
}));
jest.mock('@lib/rest-auth', () => ({
  REST_API_BASE_URL: 'http://rest/v1',
  createRestAuthHeaders: () => ({ Authorization: 'Bearer t' }),
}));

import { DELETE, GET } from '../src/app/api/jobs/[jobId]/route';

const params = (jobId: string) => ({ params: Promise.resolve({ jobId }) });
const job = { id: 'j1', kind: 'import.spec', state: 'running', done: false };

let fetchMock: jest.Mock;
const originalFetch = global.fetch;

beforeEach(() => {
  getAuthenticatedTenantContext.mockReset();
  getAuthenticatedTenantContext.mockResolvedValue({ ok: true, user: { user_id: 'u1' }, tenantSlug: 'acme' });
  fetchMock = jest.fn();
  global.fetch = fetchMock as unknown as typeof fetch;
});

afterAll(() => {
  global.fetch = originalFetch;
});

describe('/api/jobs/{jobId}', () => {
  it('reads the job and passes Retry-After on', async () => {
    fetchMock.mockResolvedValue(Response.json(job, { headers: { 'Retry-After': '2' } }));
    const response = await GET(new Request('http://localhost/api/jobs/j1'), params('j1'));
    expect(response.status).toBe(200);
    expect(response.headers.get('Retry-After')).toBe('2');
    expect(await response.json()).toEqual({ success: true, ...job });
    expect(fetchMock).toHaveBeenCalledWith('http://rest/v1/jobs/j1', expect.objectContaining({ method: 'GET' }));
  });

  it('cancels through POST …/cancel', async () => {
    fetchMock.mockResolvedValue(Response.json({ ...job, state: 'cancelled', done: true }));
    const response = await DELETE(new Request('http://localhost/api/jobs/j1', { method: 'DELETE' }), params('j1'));
    expect((await response.json()).state).toBe('cancelled');
    expect(fetchMock).toHaveBeenCalledWith('http://rest/v1/jobs/j1/cancel', expect.objectContaining({ method: 'POST' }));
  });

  it("answers REST's refusal", async () => {
    fetchMock.mockResolvedValue(Response.json({ detail: 'Job not found' }, { status: 404 }));
    const response = await GET(new Request('http://localhost/api/jobs/nope'), params('nope'));
    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({ success: false, error: 'Job not found' });
  });

  it('refuses a signed-out caller before calling REST', async () => {
    getAuthenticatedTenantContext.mockResolvedValue({ ok: false, status: 401, error: 'Unauthorized' });
    const response = await GET(new Request('http://localhost/api/jobs/j1'), params('j1'));
    expect(response.status).toBe(401);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
