/** `GET /api/portal/reader` (RCB-30, #7609): who is signed in to a portal, never cached. */

import { NextRequest } from 'next/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { cookie, fetchReader } = vi.hoisted(() => ({
  cookie: { value: undefined as string | undefined },
  fetchReader: vi.fn(),
}));

vi.mock('next/headers', () => ({
  cookies: async () => ({ get: () => (cookie.value ? { value: cookie.value } : undefined) }),
}));
vi.mock('../../../lib/portal/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../lib/portal/api')>()),
  fetchReader,
}));

import { GET } from '../api/portal/reader/route';

const SESSION = `acme:prs_${'a'.repeat(43)}`;
const ask = (query: string) => GET(new NextRequest(`https://browse.example.com/api/portal/reader${query}`));

beforeEach(() => {
  cookie.value = undefined;
  fetchReader.mockReset();
  fetchReader.mockResolvedValue({ email: 'ada@example.com', user_id: 'u-1' });
});

describe('GET /api/portal/reader', () => {
  it('answers the address only, and is never cached', async () => {
    cookie.value = SESSION;
    const response = await ask('?tenant=acme');
    expect(await response.json()).toEqual({ email: 'ada@example.com' });
    expect(response.headers.get('cache-control')).toBe('private, no-store');
  });

  it.each([
    ['nobody is signed in', undefined, '?tenant=acme'],
    ['the session is for another portal', SESSION, '?tenant=globex'],
    ['no portal is named', SESSION, ''],
    ['the portal is not a slug', SESSION, '?tenant=../acme'],
  ])('answers null without calling the REST API when %s', async (_why, value, query) => {
    cookie.value = value;
    expect(await (await ask(query)).json()).toEqual({ email: null });
    expect(fetchReader).not.toHaveBeenCalled();
  });

  it('answers null when the session is no longer live', async () => {
    cookie.value = SESSION;
    fetchReader.mockResolvedValue(null);
    expect(await (await ask('?tenant=acme')).json()).toEqual({ email: null });
  });
});
