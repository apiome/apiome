/**
 * The Try It relay's abuse limits (RCB-3, #7582): settings, the same-origin check, the per-key
 * request buckets and the concurrency cap.
 */

import { describe, expect, it } from 'vitest';
import {
  clientAddress,
  ConcurrencyGate,
  DEFAULT_CLIENT_REQUESTS_PER_MINUTE,
  DEFAULT_MAX_CONCURRENT_RELAYS,
  DEFAULT_VERSION_REQUESTS_PER_MINUTE,
  isSameOriginRequest,
  readTryItRelaySettings,
  TokenBucketLimiter,
} from '../relayGuard';

/** Headers from a plain object, as a route handler sees them. */
const headers = (values: Record<string, string>) => new Headers(values);

describe('readTryItRelaySettings', () => {
  it('keeps custom hosts off and uses the defaults when nothing is set', () => {
    expect(readTryItRelaySettings({})).toEqual({
      customHosts: false,
      clientRequestsPerMinute: DEFAULT_CLIENT_REQUESTS_PER_MINUTE,
      versionRequestsPerMinute: DEFAULT_VERSION_REQUESTS_PER_MINUTE,
      maxConcurrent: DEFAULT_MAX_CONCURRENT_RELAYS,
    });
  });

  it('turns custom hosts on only for "on"', () => {
    expect(readTryItRelaySettings({ BROWSE_TRY_IT_CUSTOM_HOSTS: 'on' }).customHosts).toBe(true);
    expect(readTryItRelaySettings({ BROWSE_TRY_IT_CUSTOM_HOSTS: ' ON ' }).customHosts).toBe(true);
    for (const value of ['off', 'true', '1', 'yes', '']) {
      expect(readTryItRelaySettings({ BROWSE_TRY_IT_CUSTOM_HOSTS: value }).customHosts).toBe(false);
    }
  });

  it('reads positive whole numbers and falls back on anything else', () => {
    const settings = readTryItRelaySettings({
      BROWSE_TRY_IT_CLIENT_PER_MINUTE: '5',
      BROWSE_TRY_IT_VERSION_PER_MINUTE: '50',
      BROWSE_TRY_IT_MAX_CONCURRENT: '2',
    });
    expect(settings).toMatchObject({
      clientRequestsPerMinute: 5,
      versionRequestsPerMinute: 50,
      maxConcurrent: 2,
    });
    for (const bad of ['0', '-3', '2.5', 'many']) {
      expect(readTryItRelaySettings({ BROWSE_TRY_IT_MAX_CONCURRENT: bad }).maxConcurrent).toBe(
        DEFAULT_MAX_CONCURRENT_RELAYS
      );
    }
  });
});

describe('isSameOriginRequest', () => {
  it('lets Sec-Fetch-Site decide when the browser sends it', () => {
    expect(isSameOriginRequest(headers({ 'sec-fetch-site': 'same-origin' }))).toBe(true);
    for (const site of ['cross-site', 'same-site', 'none']) {
      expect(
        isSameOriginRequest(
          headers({ 'sec-fetch-site': site, origin: 'https://browse.test', host: 'browse.test' })
        )
      ).toBe(false);
    }
  });

  it('falls back to an Origin that names this host', () => {
    expect(
      isSameOriginRequest(headers({ origin: 'https://browse.test', host: 'browse.test' }))
    ).toBe(true);
    expect(
      isSameOriginRequest(
        headers({
          origin: 'https://apis.example.com',
          host: 'internal:3000',
          'x-forwarded-host': 'apis.example.com',
        })
      )
    ).toBe(true);
    expect(
      isSameOriginRequest(headers({ origin: 'https://evil.test', host: 'browse.test' }))
    ).toBe(false);
    expect(isSameOriginRequest(headers({ origin: 'null', host: 'browse.test' }))).toBe(false);
  });

  it('refuses a request with neither header (a script, not a page)', () => {
    expect(isSameOriginRequest(headers({ host: 'browse.test' }))).toBe(false);
  });
});

describe('clientAddress', () => {
  it('reads the first forwarded hop, then X-Real-IP, then unknown', () => {
    expect(clientAddress(headers({ 'x-forwarded-for': '203.0.113.7, 10.0.0.1' }))).toBe('203.0.113.7');
    expect(clientAddress(headers({ 'x-real-ip': ' 198.51.100.2 ' }))).toBe('198.51.100.2');
    expect(clientAddress(headers({}))).toBe('unknown');
  });
});

describe('TokenBucketLimiter', () => {
  it('allows a burst of perMinute, then asks the caller to wait', () => {
    let now = 0;
    const limiter = new TokenBucketLimiter(3, 100, () => now);
    expect(limiter.take('a')).toEqual({ allowed: true });
    expect(limiter.take('a')).toEqual({ allowed: true });
    expect(limiter.take('a')).toEqual({ allowed: true });
    expect(limiter.take('a')).toEqual({ allowed: false, retryAfterSeconds: 20 });
    // Another key has its own bucket.
    expect(limiter.take('b')).toEqual({ allowed: true });
    // One request refills every 20 seconds at 3 a minute.
    now = 20_000;
    expect(limiter.take('a')).toEqual({ allowed: true });
    expect(limiter.take('a').allowed).toBe(false);
  });

  it('never refills past the burst size', () => {
    let now = 0;
    const limiter = new TokenBucketLimiter(2, 100, () => now);
    limiter.take('a');
    now = 10 * 60_000;
    expect(limiter.take('a').allowed).toBe(true);
    expect(limiter.take('a').allowed).toBe(true);
    expect(limiter.take('a').allowed).toBe(false);
  });

  it('keeps at most maxKeys buckets, dropping the least recently used', () => {
    const limiter = new TokenBucketLimiter(1, 2, () => 0);
    limiter.take('a');
    limiter.take('b');
    limiter.take('a'); // a is now the most recent (and empty)
    limiter.take('c'); // evicts b
    expect(limiter.take('a').allowed).toBe(false);
    expect(limiter.take('b').allowed).toBe(true); // b came back with a full bucket
  });
});

describe('ConcurrencyGate', () => {
  it('hands out at most max slots and takes them back', () => {
    const gate = new ConcurrencyGate(2);
    expect(gate.tryAcquire()).toBe(true);
    expect(gate.tryAcquire()).toBe(true);
    expect(gate.tryAcquire()).toBe(false);
    expect(gate.inUse).toBe(2);
    gate.release();
    expect(gate.tryAcquire()).toBe(true);
    gate.release();
    gate.release();
    gate.release(); // an extra release never goes below zero
    expect(gate.inUse).toBe(0);
  });
});
