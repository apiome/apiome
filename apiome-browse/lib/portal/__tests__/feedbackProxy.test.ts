/**
 * The feedback proxy caps what it reads in bytes, as it reads (RCB-7, #7586).
 */

import { NextRequest } from 'next/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { forwardFeedback } from '../../../src/app/api/portal/feedback/proxy';
import { chunkedBody } from '../../http/__tests__/chunkedBody';
import { encodeReaderCookie, READER_SESSION_COOKIE } from '../session';

const ROUTE = { tenant: 'acme', project: 'pets', version: '1.0.0' };
const fetchMock = vi.fn<typeof fetch>();

/** A signed-in reader's same-origin POST with this body. */
function feedbackPost(body: string | ReadableStream<Uint8Array>): NextRequest {
  return new NextRequest('http://browse.test/api/portal/feedback/acme/pets/1.0.0/threads', {
    method: 'POST',
    headers: {
      origin: 'http://browse.test',
      cookie: `${READER_SESSION_COOKIE}=${encodeReaderCookie('acme', `prs_${'a'.repeat(32)}`)}`,
    },
    body,
    duplex: 'half',
  });
}

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockResolvedValue(new Response('{"ok":true}', { status: 201 }));
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('forwardFeedback body cap', () => {
  it('stops reading a chunked body at the cap', async () => {
    const chunked = chunkedBody(64 * 1024, 1000);
    const response = await forwardFeedback(feedbackPost(chunked.stream), ROUTE, 'POST');
    expect(response.status).toBe(413);
    expect((await response.json()).detail.code).toBe('feedback-too-large');
    expect(chunked.pulled()).toBeLessThan(10);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('counts bytes, not UTF-16 units', async () => {
    // 50,000 units, 150,000 bytes: over the 128 KiB cap.
    const response = await forwardFeedback(feedbackPost('語'.repeat(50_000)), ROUTE, 'POST');
    expect(response.status).toBe(413);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('forwards a body within the cap unchanged, and an empty one as {}', async () => {
    const message = JSON.stringify({ body: 'Größe 語 🐕' });
    expect((await forwardFeedback(feedbackPost(message), ROUTE, 'POST')).status).toBe(201);
    expect(fetchMock.mock.calls[0][1]?.body).toBe(message);
    await forwardFeedback(feedbackPost(''), ROUTE, 'POST');
    expect(fetchMock.mock.calls[1][1]?.body).toBe('{}');
  });
});
