import { describe, expect, it } from 'vitest';

import { readBodyCapped } from '../readBodyCapped';
import { chunkedBody } from './chunkedBody';

/** A POST with this body and headers. */
function post(body: BodyInit | null, headers: Record<string, string> = {}): Request {
  return new Request('http://browse.test/', { method: 'POST', body, headers, duplex: 'half' } as RequestInit);
}

describe('readBodyCapped', () => {
  it('returns a body of exactly the cap, and null for one byte more', async () => {
    expect(await readBodyCapped(post('é'.repeat(5)), 10)).toBe('é'.repeat(5));
    expect(await readBodyCapped(post('é'.repeat(5) + 'x'), 10)).toBeNull();
  });

  it('joins characters split across chunks', async () => {
    const bytes = new TextEncoder().encode('a🐕b');
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const byte of bytes) controller.enqueue(new Uint8Array([byte]));
        controller.close();
      },
    });
    expect(await readBodyCapped(post(stream), 100)).toBe('a🐕b');
  });

  it('stops reading a body without Content-Length at the cap', async () => {
    const chunked = chunkedBody(1000, 1000);
    expect(await readBodyCapped(post(chunked.stream), 2500)).toBeNull();
    expect(chunked.pulled()).toBeLessThan(6);
  });

  it('refuses a declared length over the cap without reading', async () => {
    const request = post('small', { 'content-length': '999' });
    expect(await readBodyCapped(request, 10)).toBeNull();
    expect(request.bodyUsed).toBe(false);
  });

  it('does not trust a declared length under the cap', async () => {
    expect(await readBodyCapped(post('x'.repeat(50), { 'content-length': '5' }), 10)).toBeNull();
  });

  it('returns an empty string for no body', async () => {
    expect(await readBodyCapped(post(null), 10)).toBe('');
  });
});
