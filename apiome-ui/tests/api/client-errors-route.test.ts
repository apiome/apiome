/**
 * @jest-environment node
 *
 * `POST /api/client-errors` — RCU-16 (#7820): who may write to the server's log, and what lands in it.
 */

import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';

let session: { user: { user_id: string; email: string } } | null;
let admin: boolean;

jest.mock('@lib/auth/server-session', () => ({ getAuthSession: jest.fn(async () => session) }));
jest.mock('@/app/utils/adminAuth', () => ({ isAdminAuthenticated: jest.fn(async () => admin) }));

import { NextRequest } from 'next/server';
import { POST } from '@/app/api/client-errors/route';
import { _resetLoginRateLimit } from '@lib/auth/login-rate-limit';
import { CLIENT_ERROR_LIMITS } from '@lib/client-error-report';

const REPORT = {
  boundary: 'ade/dashboard',
  name: 'TypeError',
  message: 'x is undefined',
  path: '/ade/dashboard/versions',
  stack: 'TypeError: x is undefined\n    at Versions',
};

const post = (body: unknown) =>
  POST(
    new NextRequest('http://localhost/api/client-errors', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: typeof body === 'string' ? body : JSON.stringify(body),
    }),
  );

describe('POST /api/client-errors', () => {
  let log: ReturnType<typeof jest.spyOn>;

  beforeEach(() => {
    session = { user: { user_id: 'user-a', email: 'ada@example.com' } };
    admin = false;
    _resetLoginRateLimit();
    log = jest.spyOn(console, 'error').mockImplementation(() => undefined);
  });
  afterEach(() => log.mockRestore());

  /** The one logged entry. */
  const entry = () => {
    expect(log).toHaveBeenCalledTimes(1);
    const [tag, line] = log.mock.calls[0] as [string, string];
    expect(tag).toBe('[client-error]');
    return { line, value: JSON.parse(line) as Record<string, string> };
  };

  it('logs the failure under the id it answers with', async () => {
    const response = await post(REPORT);
    expect(response.status).toBe(201);
    const { id } = (await response.json()) as { id: string };
    expect(id).toMatch(/^[0-9a-f-]{36}$/);
    expect(entry().value).toEqual({ id, reporter: 'user:user-a', ...REPORT });
  });

  it('refuses a signed-out caller and logs nothing', async () => {
    session = null;
    expect((await post(REPORT)).status).toBe(401);
    expect(log).not.toHaveBeenCalled();
  });

  it('accepts the admin console, which has its own sign-in', async () => {
    session = null;
    admin = true;
    expect((await post(REPORT)).status).toBe(201);
    expect(entry().value.reporter).toBe('admin');
  });

  it('keeps a report on one line, within its limits, without the query string or extra fields', async () => {
    await post({
      ...REPORT,
      id: 'forged',
      reporter: 'admin',
      extra: 'dropped',
      message: `first\n[client-error] forged ${'x'.repeat(5000)}`,
      path: '/ade/dashboard?token=secret#part',
      stack: 42,
    });
    const { line, value } = entry();
    expect(line).not.toContain('\n');
    expect(line).not.toContain('secret');
    expect(value.message).toHaveLength(CLIENT_ERROR_LIMITS.message);
    expect(value).toMatchObject({ reporter: 'user:user-a', path: '/ade/dashboard', stack: '' });
    expect(value.id).not.toBe('forged');
    expect(value).not.toHaveProperty('extra');
  });

  it.each(['{broken', 'null', '[]'])('answers 400 to %s', async (body) => {
    expect((await post(body)).status).toBe(400);
    expect(log).not.toHaveBeenCalled();
  });

  it('stops one person who sends too many, and nobody else', async () => {
    let last = 0;
    for (let i = 0; i < 21; i += 1) last = (await post(REPORT)).status;
    expect(last).toBe(429);
    expect(log).toHaveBeenCalledTimes(20);
    session = { user: { user_id: 'user-b', email: 'grace@example.com' } };
    expect((await post(REPORT)).status).toBe(201);
  });
});
