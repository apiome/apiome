/**
 * @jest-environment node
 *
 * The guarded HTTPS reachability probe (RCU-38, #7842).
 *
 * Driven with a fake transport and resolver: no network. Each case pins one rule of the guard —
 * every hop's host is checked, redirects stay on HTTPS and are capped, refusals say nothing
 * about the internal host, and a 405 to HEAD falls back to a one-byte GET.
 */

import { describe, expect, jest, test } from '@jest/globals';

import {
  guardedLookup,
  PROBE_MAX_REDIRECTS,
  PROBE_NOT_HTTPS_MESSAGE,
  PROBE_REFUSED_MESSAGE,
  PROBE_TOO_MANY_REDIRECTS_MESSAGE,
  PROBE_UNREACHABLE_MESSAGE,
  probeHttpsUrl,
  type ProbeHop,
  type ProbeTransport,
} from '@lib/outbound-https-probe';
import { SSRF_BLOCKED_CODE } from '@lib/tryit/relay';

/** A resolver from a fixed table; an unknown host fails like NXDOMAIN. */
function resolverOf(table: Record<string, string[]>) {
  return jest.fn(async (hostname: string) => {
    const addresses = table[hostname];
    if (!addresses) throw new Error(`ENOTFOUND ${hostname}`);
    return addresses;
  });
}

/** A transport answering from a URL → hop table; records every request it was asked to send. */
function transportOf(table: Record<string, ProbeHop | ProbeHop[]>) {
  const calls: { url: string; method: string }[] = [];
  const transport: ProbeTransport = async (url, init) => {
    calls.push({ url: url.href, method: init.method });
    const entry = table[url.href];
    if (!entry) throw new Error(`unexpected request to ${url.href}`);
    if (Array.isArray(entry)) return entry.shift() as ProbeHop;
    return entry;
  };
  return { transport, calls };
}

const PUBLIC = { 'git.example.com': ['93.184.216.34'], 'other.example.com': ['93.184.216.35'] };

describe('probeHttpsUrl', () => {
  test('answers the status of a public host', async () => {
    const { transport, calls } = transportOf({ 'https://git.example.com/repo.git': { status: 200, location: null } });
    const result = await probeHttpsUrl('https://git.example.com/repo.git', { transport, resolve: resolverOf(PUBLIC) });
    expect(result).toEqual({ kind: 'response', status: 200 });
    expect(calls).toEqual([{ url: 'https://git.example.com/repo.git', method: 'HEAD' }]);
  });

  test.each([
    ['cloud metadata', 'https://169.254.169.254/latest/meta-data/'],
    ['loopback', 'https://127.0.0.1:6379/'],
    ['RFC 1918', 'https://10.0.0.5/'],
    ['IPv6 loopback', 'https://[::1]/'],
  ])('refuses a %s literal without sending anything', async (_label, url) => {
    const { transport, calls } = transportOf({});
    const result = await probeHttpsUrl(url, { transport, resolve: resolverOf({}) });
    expect(result).toEqual({ kind: 'refused', message: PROBE_REFUSED_MESSAGE });
    expect(calls).toEqual([]);
  });

  test('refuses a name that resolves to a private address', async () => {
    const { transport, calls } = transportOf({});
    const resolve = resolverOf({ 'gitlab.internal.corp': ['10.1.2.3'] });
    const result = await probeHttpsUrl('https://gitlab.internal.corp/group/project.git', { transport, resolve });
    expect(result).toEqual({ kind: 'refused', message: PROBE_REFUSED_MESSAGE });
    expect(calls).toEqual([]);
  });

  test('refuses a name when any one of its addresses is private', async () => {
    const { transport, calls } = transportOf({});
    const resolve = resolverOf({ 'mixed.example.com': ['93.184.216.34', '192.168.0.10'] });
    const result = await probeHttpsUrl('https://mixed.example.com/', { transport, resolve });
    expect(result.kind).toBe('refused');
    expect(calls).toEqual([]);
  });

  test('refuses a redirect to the metadata address and never requests it', async () => {
    const { transport, calls } = transportOf({
      'https://git.example.com/repo.git': { status: 302, location: 'https://169.254.169.254/latest/meta-data/' },
    });
    const result = await probeHttpsUrl('https://git.example.com/repo.git', { transport, resolve: resolverOf(PUBLIC) });
    expect(result).toEqual({ kind: 'refused', message: PROBE_REFUSED_MESSAGE });
    expect(calls.map((c) => c.url)).toEqual(['https://git.example.com/repo.git']);
  });

  test('refuses a redirect off HTTPS', async () => {
    const { transport, calls } = transportOf({
      'https://git.example.com/repo.git': { status: 301, location: 'http://git.example.com/repo.git' },
    });
    const result = await probeHttpsUrl('https://git.example.com/repo.git', { transport, resolve: resolverOf(PUBLIC) });
    expect(result).toEqual({ kind: 'refused', message: PROBE_NOT_HTTPS_MESSAGE });
    expect(calls).toHaveLength(1);
  });

  test('follows a redirect to another public HTTPS host, checking it first', async () => {
    const resolve = resolverOf(PUBLIC);
    const { transport, calls } = transportOf({
      'https://git.example.com/repo.git': { status: 307, location: 'https://other.example.com/repo.git' },
      'https://other.example.com/repo.git': { status: 200, location: null },
    });
    const result = await probeHttpsUrl('https://git.example.com/repo.git', { transport, resolve });
    expect(result).toEqual({ kind: 'response', status: 200 });
    expect(calls.map((c) => c.url)).toEqual(['https://git.example.com/repo.git', 'https://other.example.com/repo.git']);
    expect(resolve.mock.calls.map((c) => c[0])).toEqual(['git.example.com', 'other.example.com']);
  });

  test('resolves a relative Location against the current hop', async () => {
    const { transport } = transportOf({
      'https://git.example.com/a': { status: 302, location: '/b' },
      'https://git.example.com/b': { status: 204, location: null },
    });
    const result = await probeHttpsUrl('https://git.example.com/a', { transport, resolve: resolverOf(PUBLIC) });
    expect(result).toEqual({ kind: 'response', status: 204 });
  });

  test(`gives up after ${PROBE_MAX_REDIRECTS} redirects`, async () => {
    const loop: ProbeTransport = async () => ({ status: 302, location: 'https://git.example.com/again' });
    const transport = jest.fn(loop);
    const result = await probeHttpsUrl('https://git.example.com/start', { transport, resolve: resolverOf(PUBLIC) });
    expect(result).toEqual({ kind: 'refused', message: PROBE_TOO_MANY_REDIRECTS_MESSAGE });
    expect(transport).toHaveBeenCalledTimes(PROBE_MAX_REDIRECTS + 1);
  });

  test('falls back to a one-byte GET when HEAD is not allowed', async () => {
    const { transport, calls } = transportOf({
      'https://git.example.com/repo.git': [
        { status: 405, location: null },
        { status: 206, location: null },
      ],
    });
    const result = await probeHttpsUrl('https://git.example.com/repo.git', { transport, resolve: resolverOf(PUBLIC) });
    expect(result).toEqual({ kind: 'response', status: 206 });
    expect(calls.map((c) => c.method)).toEqual(['HEAD', 'GET']);
  });

  test('a host that does not resolve is unreachable', async () => {
    const { transport, calls } = transportOf({});
    const result = await probeHttpsUrl('https://nowhere.example.com/', { transport, resolve: resolverOf({}) });
    expect(result).toEqual({ kind: 'unreachable', message: PROBE_UNREACHABLE_MESSAGE });
    expect(calls).toEqual([]);
  });

  test('a connect-time SSRF block (DNS rebinding) is a refusal', async () => {
    const transport: ProbeTransport = async () => {
      throw Object.assign(new Error('blocked'), { code: SSRF_BLOCKED_CODE });
    };
    const result = await probeHttpsUrl('https://git.example.com/', { transport, resolve: resolverOf(PUBLIC) });
    expect(result).toEqual({ kind: 'refused', message: PROBE_REFUSED_MESSAGE });
  });

  test('a transport error or timeout is unreachable', async () => {
    const transport: ProbeTransport = async (_url, init) => {
      await new Promise((resolve) => setTimeout(resolve, 50));
      init.signal.throwIfAborted();
      throw new Error('ECONNRESET');
    };
    const result = await probeHttpsUrl('https://git.example.com/', {
      transport,
      resolve: resolverOf(PUBLIC),
      timeoutMs: 1,
    });
    expect(result).toEqual({ kind: 'unreachable', message: PROBE_UNREACHABLE_MESSAGE });
  });

  test('passes one abort signal with a deadline to every hop', async () => {
    const signals: AbortSignal[] = [];
    const transport: ProbeTransport = async (url, init) => {
      signals.push(init.signal);
      return url.pathname === '/a' ? { status: 302, location: '/b' } : { status: 200, location: null };
    };
    await probeHttpsUrl('https://git.example.com/a', { transport, resolve: resolverOf(PUBLIC) });
    expect(signals).toHaveLength(2);
    expect(signals[0]).toBe(signals[1]);
  });
});

describe('guardedLookup', () => {
  test('fails the connection for a loopback name', async () => {
    const err = await new Promise<NodeJS.ErrnoException | null>((resolve) => {
      guardedLookup('localhost', {}, (e) => resolve(e));
    });
    expect(err?.code).toBe(SSRF_BLOCKED_CODE);
  });
});
