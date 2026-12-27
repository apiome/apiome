/** The deadline and address of Browse's server-side REST calls (RCB-24, #7603). */

import { afterEach, describe, expect, it, vi } from 'vitest';

import { REST_DOCUMENT_TIMEOUT_MS, restFetch, serverRestBase } from '../restFetch';

afterEach(() => {
  vi.restoreAllMocks();
});

describe('serverRestBase', () => {
  it('prefers the internal address, then the public one, then the local default', () => {
    expect(
      serverRestBase({
        APIOME_REST_INTERNAL_BASE_URL: 'http://rest:8000/v1',
        NEXT_PUBLIC_REST_API_BASE_URL: 'https://api.example.com/v1',
      }),
    ).toBe('http://rest:8000/v1');
    expect(serverRestBase({ NEXT_PUBLIC_REST_API_BASE_URL: 'https://api.example.com/v1' })).toBe(
      'https://api.example.com/v1',
    );
    expect(serverRestBase({})).toBe('http://localhost:8000/v1');
  });
});

describe('restFetch', () => {
  it('passes the options on with a signal, and keeps its own out of them', async () => {
    const timeout = vi.spyOn(AbortSignal, 'timeout');
    const fetchImpl = vi.fn(async () => new Response('ok'));
    await restFetch('http://rest/v1/x', { method: 'POST', body: '{}', cache: 'no-store', timeoutMs: 1234, fetchImpl });
    expect(timeout).toHaveBeenCalledWith(1234);
    expect(fetchImpl).toHaveBeenCalledWith('http://rest/v1/x', {
      method: 'POST',
      body: '{}',
      cache: 'no-store',
      signal: timeout.mock.results[0].value,
    });
  });

  it('sets the document deadline when none is given', async () => {
    const timeout = vi.spyOn(AbortSignal, 'timeout');
    await restFetch('http://rest/v1/x', { fetchImpl: async () => new Response('ok') });
    expect(timeout).toHaveBeenCalledWith(REST_DOCUMENT_TIMEOUT_MS);
  });

  it('rejects with a TimeoutError once the time is up', async () => {
    const stalled = ((_url: string, init: RequestInit) =>
      new Promise((_resolve, reject) => {
        init.signal!.addEventListener('abort', () => reject(init.signal!.reason));
      })) as unknown as typeof fetch;
    await expect(restFetch('http://rest/v1/x', { timeoutMs: 10, fetchImpl: stalled })).rejects.toMatchObject({
      name: 'TimeoutError',
    });
  });
});
