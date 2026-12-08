/**
 * Tests for the client-IP resolver used in rate-limit keys (OLO-7.1, #4223; RCU-8, #7812).
 *
 * The resolver must handle both header container shapes it meets in production:
 * WHATWG `Headers` (Next.js route handlers) and plain header objects (NextAuth's
 * `authorize(credentials, req)` request shape, where values may be arrays).
 *
 * RCU-8: the address is counted from the right of `x-forwarded-for` (the entries a trusted
 * proxy appended), so a caller cannot choose its own rate-limit key by prefixing the header.
 */
import { resolveClientIp, trustedProxyHops } from '@lib/auth/client-ip';

const ORIGINAL_HOPS = process.env.APIOME_TRUSTED_PROXY_HOPS;

afterEach(() => {
  if (ORIGINAL_HOPS === undefined) delete process.env.APIOME_TRUSTED_PROXY_HOPS;
  else process.env.APIOME_TRUSTED_PROXY_HOPS = ORIGINAL_HOPS;
});

describe('resolveClientIp — Headers instance', () => {
  it('takes the right-most x-forwarded-for hop (the one the proxy appended)', () => {
    const headers = new Headers({ 'x-forwarded-for': '203.0.113.4, 10.0.0.1, 198.51.100.9' });
    expect(resolveClientIp(headers)).toBe('198.51.100.9');
  });

  it('a spoofed left-most hop does not change the key (RCU-8 regression)', () => {
    const keys = ['1.1.1.1', '2.2.2.2', '3.3.3.3'].map((spoofed) =>
      resolveClientIp(new Headers({ 'x-forwarded-for': `${spoofed}, 198.51.100.9` }))
    );
    expect(new Set(keys)).toEqual(new Set(['198.51.100.9']));
  });

  it('trims whitespace around the hop', () => {
    const headers = new Headers({ 'x-forwarded-for': '  10.0.0.1 , 203.0.113.4  ' });
    expect(resolveClientIp(headers)).toBe('203.0.113.4');
  });

  it('a single entry (a proxy that overwrites the header) is the client', () => {
    expect(resolveClientIp(new Headers({ 'x-forwarded-for': '203.0.113.4' }))).toBe('203.0.113.4');
  });

  it('falls back to x-real-ip when x-forwarded-for is absent', () => {
    const headers = new Headers({ 'x-real-ip': '198.51.100.7' });
    expect(resolveClientIp(headers)).toBe('198.51.100.7');
  });

  it('prefers x-forwarded-for over x-real-ip', () => {
    const headers = new Headers({
      'x-forwarded-for': '203.0.113.4',
      'x-real-ip': '198.51.100.7',
    });
    expect(resolveClientIp(headers)).toBe('203.0.113.4');
  });

  it("returns 'unknown' when neither header is present", () => {
    expect(resolveClientIp(new Headers())).toBe('unknown');
  });
});

describe('resolveClientIp — APIOME_TRUSTED_PROXY_HOPS', () => {
  it('with two trusted proxies, takes the second entry from the right', () => {
    process.env.APIOME_TRUSTED_PROXY_HOPS = '2';
    const headers = new Headers({ 'x-forwarded-for': '6.6.6.6, 203.0.113.4, 10.0.0.1' });
    expect(resolveClientIp(headers)).toBe('203.0.113.4');
  });

  it('a header shorter than the hop count yields its left-most entry', () => {
    process.env.APIOME_TRUSTED_PROXY_HOPS = '3';
    expect(resolveClientIp(new Headers({ 'x-forwarded-for': '203.0.113.4, 10.0.0.1' }))).toBe(
      '203.0.113.4'
    );
  });

  it.each(['', '0', '-1', 'two', '1.5'])('an invalid value (%p) falls back to 1', (raw) => {
    process.env.APIOME_TRUSTED_PROXY_HOPS = raw;
    expect(trustedProxyHops()).toBe(1);
  });
});

describe('resolveClientIp — plain header object (NextAuth authorize req)', () => {
  it('reads string values', () => {
    expect(resolveClientIp({ 'x-forwarded-for': '10.0.0.1, 203.0.113.4' })).toBe('203.0.113.4');
    expect(resolveClientIp({ 'x-real-ip': '198.51.100.7' })).toBe('198.51.100.7');
  });

  it('joins array values (Node multi-value headers) and takes the right-most entry', () => {
    expect(resolveClientIp({ 'x-forwarded-for': ['6.6.6.6', '203.0.113.4'] })).toBe('203.0.113.4');
  });

  it("returns 'unknown' for empty objects and empty values", () => {
    expect(resolveClientIp({})).toBe('unknown');
    expect(resolveClientIp({ 'x-forwarded-for': '' })).toBe('unknown');
    expect(resolveClientIp({ 'x-forwarded-for': [] })).toBe('unknown');
    expect(resolveClientIp({ 'x-real-ip': '   ' })).toBe('unknown');
  });
});

describe('resolveClientIp — degenerate inputs', () => {
  it("returns 'unknown' for null/undefined containers", () => {
    expect(resolveClientIp(null)).toBe('unknown');
    expect(resolveClientIp(undefined)).toBe('unknown');
  });

  it("returns 'unknown' when the forwarded chain is only separators", () => {
    expect(resolveClientIp({ 'x-forwarded-for': ' , , ' })).toBe('unknown');
  });
});
