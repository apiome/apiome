import { createServer, get, type IncomingHttpHeaders } from 'node:http';
import type { AddressInfo } from 'node:net';
import { unsubscribe } from 'node:diagnostics_channel';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { callerAddress, markMissingAddress, watchForMissingAddresses } from '../callerAddress';

afterEach(() => vi.unstubAllEnvs());

const from = (values: Record<string, string>) => callerAddress(new Headers(values));
const forwarded = (value: string) => from({ 'x-forwarded-for': value });

describe('callerAddress', () => {
  it('reads the entry the nearest proxy added, not the one the caller sent', () => {
    expect(forwarded('203.0.113.7')).toBe('203.0.113.7');
    expect(forwarded('192.0.2.1, 203.0.113.7')).toBe('203.0.113.7');
    expect(forwarded('192.0.2.2,198.51.100.1 , 203.0.113.7')).toBe('203.0.113.7');
  });

  it('counts as many entries from the right as there are trusted proxies', () => {
    vi.stubEnv('APIOME_TRUSTED_PROXY_HOPS', '2');
    expect(forwarded('192.0.2.1, 203.0.113.7, 10.0.0.1')).toBe('203.0.113.7');
    expect(forwarded('203.0.113.7')).toBe('203.0.113.7');
  });

  it.each(['0', '-1', 'two', '1.5', ''])('trusts one proxy when the setting is %j', (value) => {
    vi.stubEnv('APIOME_TRUSTED_PROXY_HOPS', value);
    expect(forwarded('192.0.2.1, 203.0.113.7')).toBe('203.0.113.7');
  });

  it('drops the port a proxy adds', () => {
    expect(forwarded('203.0.113.7:51234')).toBe('203.0.113.7');
    expect(forwarded('[2001:DB8::1]:51234')).toBe('2001:db8::1');
    expect(forwarded('2001:db8::1')).toBe('2001:db8::1');
  });

  it('falls back to X-Real-IP, then to unknown', () => {
    expect(from({ 'x-real-ip': ' 198.51.100.2 ' })).toBe('198.51.100.2');
    expect(from({ 'x-forwarded-for': '', 'x-real-ip': '198.51.100.2' })).toBe('198.51.100.2');
    expect(from({})).toBe('unknown');
    expect(forwarded('not-an-address')).toBe('unknown');
  });
});

describe('watchForMissingAddresses', () => {
  it('marks a request without X-Forwarded-For before the server handles it, and leaves others alone', async () => {
    watchForMissingAddresses();
    const seen: IncomingHttpHeaders[] = [];
    const server = createServer((request, response) => {
      seen.push(request.headers);
      response.end();
    });
    await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
    const { port } = server.address() as AddressInfo;
    const request = (headers: Record<string, string>) =>
      new Promise<void>((resolve, reject) => {
        get({ host: '127.0.0.1', port, headers, agent: false }, (response) => {
          response.resume();
          response.on('end', () => resolve());
        }).on('error', reject);
      });
    try {
      await request({});
      await request({ 'X-Forwarded-For': '203.0.113.7' });
    } finally {
      unsubscribe('http.server.request.start', markMissingAddress);
      await new Promise((resolve) => server.close(resolve));
    }
    expect(seen.map((headers) => headers['x-forwarded-for'])).toEqual(['', '203.0.113.7']);
  });
});
