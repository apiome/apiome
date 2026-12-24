/**
 * @jest-environment node
 *
 * `POST /api/repositories/test-public-url` (RCU-38, #7842).
 *
 * Drives the real handler with the session and the role check mocked. The guard cases: signed
 * out (401), a workspace the caller is not in (404), a role without `imports:create` (403). The
 * SSRF regressions: a metadata or internal address is refused without any request, a host whose
 * name merely contains "gitlab" no longer has its project API fetched and echoed, and every
 * provider call carries a timeout.
 */

import { beforeEach, describe, expect, jest, test } from '@jest/globals';

jest.mock('@lib/auth/server-session', () => ({
  getAuthSession: jest.fn(),
}));

jest.mock('@lib/auth/action-guard', () => {
  const actual = jest.requireActual('@lib/auth/action-guard') as Record<string, unknown>;
  return { ...actual, requireTenantPermission: jest.fn() };
});

// Every DNS answer is a private address: a test that reaches the network-facing probe for a
// named host is refused instead of touching the real network.
jest.mock('node:dns', () => {
  const actual = jest.requireActual('node:dns') as Record<string, unknown>;
  return {
    ...actual,
    lookup: jest.fn((_host: string, _opts: unknown, cb: (e: null, a: { address: string; family: number }[]) => void) =>
      cb(null, [{ address: '10.1.2.3', family: 4 }])
    ),
  };
});

import { NextRequest } from 'next/server';
import { forbidden, NOT_FOUND, requireTenantPermission, UNAUTHORIZED } from '@lib/auth/action-guard';
import { getAuthSession } from '@lib/auth/server-session';
import { PROBE_REFUSED_MESSAGE } from '@lib/outbound-https-probe';
import { POST } from '@/app/api/repositories/test-public-url/route';

const mockSession = getAuthSession as unknown as jest.Mock;
const mockPermission = requireTenantPermission as unknown as jest.Mock;
const TENANT_ID = '00000000-0000-4000-8000-000000000002';

let fetchMock: jest.Mock;

/** Make the global `fetch` answer every call with this JSON body. */
function upstream(body: unknown, status = 200): void {
  fetchMock = jest.fn(async () =>
    new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
  ) as unknown as jest.Mock;
  global.fetch = fetchMock as unknown as typeof fetch;
}

/** Call the handler with `{ url }`. */
async function call(url: string) {
  const res = await POST(
    new NextRequest('http://ui.test/api/repositories/test-public-url', {
      method: 'POST',
      body: JSON.stringify({ url }),
      headers: { 'Content-Type': 'application/json' },
    })
  );
  return { status: res.status, body: (await res.json()) as { ok: boolean; message: string } };
}

describe('POST /api/repositories/test-public-url', () => {
  beforeEach(() => {
    mockSession.mockReset();
    mockPermission.mockReset();
    mockSession.mockResolvedValue({
      user: { user_id: 'u1', email: 'ada@example.com', name: 'Ada', current_tenant_id: TENANT_ID },
    } as never);
    mockPermission.mockResolvedValue(null as never);
    upstream({});
  });

  describe('guards', () => {
    test('signed out is 401 and fetches nothing', async () => {
      mockSession.mockResolvedValue(null as never);
      const { status } = await call('https://github.com/acme/repo');
      expect(status).toBe(401);
      expect(fetchMock).not.toHaveBeenCalled();
    });

    test('a workspace the caller is not in is 404', async () => {
      mockPermission.mockResolvedValue(NOT_FOUND as never);
      const { status } = await call('https://github.com/acme/repo');
      expect(status).toBe(404);
      expect(fetchMock).not.toHaveBeenCalled();
    });

    test('a role without imports:create is 403', async () => {
      mockPermission.mockResolvedValue(forbidden('imports:create') as never);
      const { status, body } = await call('https://github.com/acme/repo');
      expect(status).toBe(403);
      expect(body.message).toContain('imports:create');
      expect(fetchMock).not.toHaveBeenCalled();
    });

    test('asks for imports:create in the session workspace', async () => {
      upstream({ full_name: 'acme/repo', private: false, default_branch: 'main' });
      await call('https://github.com/acme/repo');
      expect(mockPermission).toHaveBeenCalledWith(TENANT_ID, 'imports:create');
    });

    test('a refusal that is Unauthorized stays 401', async () => {
      mockPermission.mockResolvedValue(UNAUTHORIZED as never);
      const { status } = await call('https://github.com/acme/repo');
      expect(status).toBe(401);
    });

    test('no workspace selected is 400', async () => {
      mockSession.mockResolvedValue({ user: { user_id: 'u1' } } as never);
      const { status } = await call('https://github.com/acme/repo');
      expect(status).toBe(400);
    });
  });

  describe('SSRF', () => {
    test.each([
      'https://169.254.169.254/latest/meta-data/',
      'https://127.0.0.1:6379/',
      'https://10.0.0.5/repo.git',
    ])('refuses %s without a request', async (url) => {
      const { status, body } = await call(url);
      expect(status).toBe(200);
      expect(body).toEqual({ ok: false, message: PROBE_REFUSED_MESSAGE });
      expect(fetchMock).not.toHaveBeenCalled();
    });

    test('a self-hosted "gitlab" name is not asked for project JSON', async () => {
      upstream({ path_with_namespace: 'secret/internal', visibility: 'internal', default_branch: 'prod' });
      const { body } = await call('https://gitlab.internal.corp/group/project.git');
      expect(fetchMock).not.toHaveBeenCalled();
      expect(body.ok).toBe(false);
      expect(body.message).not.toContain('secret/internal');
      expect(body.message).toBe(PROBE_REFUSED_MESSAGE);
    });

    test('only HTTPS URLs are accepted', async () => {
      const { status } = await call('http://169.254.169.254/');
      expect(status).toBe(400);
      expect(fetchMock).not.toHaveBeenCalled();
    });
  });

  describe('providers', () => {
    test('GitHub is asked through its API with a timeout', async () => {
      upstream({ full_name: 'acme/repo', private: false, default_branch: 'main' });
      const { body } = await call('https://github.com/acme/repo');
      expect(body).toEqual({ ok: true, message: 'GitHub repository found: acme/repo (public). Default branch: main.' });
      const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
      expect(url).toBe('https://api.github.com/repos/acme/repo');
      expect(init.signal).toBeInstanceOf(AbortSignal);
    });

    test('Bitbucket is asked through its API with a timeout', async () => {
      upstream({ full_name: 'acme/repo', is_private: false });
      const { body } = await call('https://bitbucket.org/acme/repo.git');
      expect(body.ok).toBe(true);
      const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
      expect(url).toBe('https://api.bitbucket.org/2.0/repositories/acme/repo');
      expect(init.signal).toBeInstanceOf(AbortSignal);
    });

    test('gitlab.com is asked through its API with a timeout', async () => {
      upstream({ path_with_namespace: 'group/sub/project', visibility: 'public', default_branch: 'main' });
      const { body } = await call('https://gitlab.com/group/sub/project.git');
      expect(body).toEqual({
        ok: true,
        message: 'GitLab project found: group/sub/project (public). Default branch: main.',
      });
      const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
      expect(url).toBe('https://gitlab.com/api/v4/projects/group%2Fsub%2Fproject');
      expect(init.signal).toBeInstanceOf(AbortSignal);
    });

    test('a provider that does not answer in time is reported, not thrown', async () => {
      fetchMock = jest.fn(async () => {
        throw new DOMException('timed out', 'TimeoutError');
      }) as unknown as jest.Mock;
      global.fetch = fetchMock as unknown as typeof fetch;
      const { status, body } = await call('https://github.com/acme/repo');
      expect(status).toBe(200);
      expect(body).toEqual({ ok: false, message: 'Could not reach the GitHub API (network error or timeout).' });
    });
  });
});
