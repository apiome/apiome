/**
 * @jest-environment node
 *
 * `POST /api/schemas/validate` — the Test bench's validate proxy (IXH-5.3, #5115). Since SCT-9.5
 * (#7480) it also forwards how a payload is judged — `profile`, `mode` and `ignore` (SCT-9.3) — so
 * the answer carries the Contracts `report` both the Test bench and Check a payload → A schema read.
 * Anything else in the body stays behind: apiome-rest forbids unknown fields.
 */

const getAuthenticatedTenantContext = jest.fn();
jest.mock('@lib/primitives-api-proxy', () => ({
  getAuthenticatedTenantContext: () => getAuthenticatedTenantContext(),
}));

const forwardSchemaRequest = jest.fn();
jest.mock('@lib/schema-bench-proxy', () => ({
  ...jest.requireActual('@lib/schema-bench-proxy'),
  forwardSchemaRequest: (...args: unknown[]) => forwardSchemaRequest(...args),
}));

import { NextRequest } from 'next/server';
import { POST } from '../src/app/api/schemas/validate/route';

const send = (body: unknown) =>
  POST(new NextRequest('http://localhost/api/schemas/validate', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }));

beforeEach(() => {
  getAuthenticatedTenantContext.mockReset();
  getAuthenticatedTenantContext.mockResolvedValue({ ok: true, user: { id: 'u1' }, tenantSlug: 'acme' });
  forwardSchemaRequest.mockReset();
  forwardSchemaRequest.mockResolvedValue(Response.json({ success: true, valid: true }));
});

describe('POST /api/schemas/validate', () => {
  it('forwards the payload with its strictness, reading and ignore rules', async () => {
    const ignore = [{ code: 'payload.undeclared', schema: 'Order', reason: 'Old clients send it.' }];
    const response = await send({
      ref: '/project/shop/2.0.0/Order/',
      instance_text: '{"total": 1}',
      media_type: 'application/json',
      max_findings: 200,
      profile: 'strict',
      mode: 'consumer',
      ignore,
    });
    expect(await response.json()).toEqual({ success: true, valid: true });
    expect(forwardSchemaRequest).toHaveBeenCalledWith({ id: 'u1' }, 'acme', 'project/shop/2.0.0/Order', 'validate', {
      instance_text: '{"total": 1}',
      media_type: 'application/json',
      max_findings: 200,
      profile: 'strict',
      mode: 'consumer',
      ignore,
    });
  });

  it('sends no report option the caller did not name, so a plain validation stays plain', async () => {
    await send({ ref: 'project/shop/2.0.0/Order', instance: { total: 1 } });
    expect(forwardSchemaRequest.mock.calls[0][4]).toEqual({ instance: { total: 1 } });
  });

  it('forwards a request to find the schema of a whole version (SCT-9.12)', async () => {
    await send({ ref: 'project/shop/2.0.0', instance_text: '{}', detect: true });
    expect(forwardSchemaRequest).toHaveBeenCalledWith({ id: 'u1' }, 'acme', 'project/shop/2.0.0', 'validate', { instance_text: '{}', detect: true });
  });

  it('leaves behind what it does not know and options of the wrong type', async () => {
    await send({ ref: 'project/shop/2.0.0/Order', instance_text: '{}', profile: 3, mode: null, ignore: 'all', detect: 'yes', spec_document: { openapi: '3.1.0' }, tenant: 'other' });
    expect(forwardSchemaRequest.mock.calls[0][4]).toEqual({ instance_text: '{}' });
  });

  it('refuses a request without a schema reference, or without a session, before calling REST', async () => {
    expect((await send({ instance_text: '{}' })).status).toBe(400);
    getAuthenticatedTenantContext.mockResolvedValue({ ok: false, error: 'Unauthorized', status: 401 });
    expect((await send({ ref: 'project/shop/2.0.0/Order', instance_text: '{}' })).status).toBe(401);
    expect(forwardSchemaRequest).not.toHaveBeenCalled();
  });
});
