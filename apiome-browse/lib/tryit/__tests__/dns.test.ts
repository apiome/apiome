/**
 * The Try It relay's DNS: bounded, off the threadpool, and guarded at connect time (RCB-7, #7586).
 */

import { createSocket } from 'node:dgram';
import type { LookupAddress, LookupOptions } from 'node:dns';
import { Resolver } from 'node:dns/promises';
import type { AddressInfo } from 'node:net';
import { describe, expect, it, vi } from 'vitest';

import { guardedLookup, resolveAllAddresses, type AddressResolver } from '../dns';
import { SSRF_BLOCKED_CODE } from '../relay';

const noData = () => Promise.reject(Object.assign(new Error('no data'), { code: 'ENODATA' }));

/** A resolver answering from these lists; a missing list fails like a host without such records. */
function resolverOf(v4?: string[], v6?: string[]): AddressResolver {
  return {
    resolve4: vi.fn(() => (v4 ? Promise.resolve(v4) : noData())),
    resolve6: vi.fn(() => (v6 ? Promise.resolve(v6) : noData())),
  } as unknown as AddressResolver;
}

/** Run {@link guardedLookup} over fixed addresses and collect what the socket would get. */
function lookupOf(addresses: string[] | Error, options: LookupOptions) {
  return new Promise<{
    err: NodeJS.ErrnoException | null;
    address: string | LookupAddress[];
    family?: number;
  }>((done) => {
    guardedLookup(
      'api.example.com',
      options,
      (err, address, family) => done({ err, address, family }),
      async () => {
        if (addresses instanceof Error) throw addresses;
        return addresses;
      }
    );
  });
}

describe('resolveAllAddresses', () => {
  it('returns the addresses of both families', async () => {
    expect(
      await resolveAllAddresses('a.example.com', resolverOf(['8.8.8.8'], ['2606:4700::1111']))
    ).toEqual(['8.8.8.8', '2606:4700::1111']);
  });

  it('accepts a host with one family only, and rejects one with neither', async () => {
    expect(await resolveAllAddresses('a.example.com', resolverOf(['8.8.8.8']))).toEqual(['8.8.8.8']);
    expect(await resolveAllAddresses('a.example.com', resolverOf(undefined, ['2606:4700::1']))).toEqual([
      '2606:4700::1',
    ]);
    await expect(resolveAllAddresses('a.example.com', resolverOf())).rejects.toThrow('no data');
  });

  it('gives up on a DNS server that never answers', async () => {
    const silent = createSocket('udp4');
    await new Promise<void>((done) => silent.bind(0, '127.0.0.1', done));
    try {
      const resolver = new Resolver({ timeout: 50, tries: 1 });
      resolver.setServers([`127.0.0.1:${(silent.address() as AddressInfo).port}`]);
      await expect(resolveAllAddresses('a.example.com', resolver)).rejects.toMatchObject({
        code: 'ETIMEOUT',
      });
    } finally {
      silent.close();
    }
  });
});

describe('guardedLookup', () => {
  it('hands public addresses to the socket, as one or as all', async () => {
    const addresses = ['8.8.8.8', '2606:4700::1111'];
    expect(await lookupOf(addresses, { all: true })).toMatchObject({
      err: null,
      address: [
        { address: '8.8.8.8', family: 4 },
        { address: '2606:4700::1111', family: 6 },
      ],
    });
    expect(await lookupOf(addresses, {})).toEqual({ err: null, address: '8.8.8.8', family: 4 });
    expect(await lookupOf(addresses, { family: 6 })).toMatchObject({ address: '2606:4700::1111' });
  });

  it('fails the connection when any address is blocked, of whichever family', async () => {
    for (const blocked of ['10.0.0.1', '::7f00:1']) {
      const { err } = await lookupOf(['8.8.8.8', blocked], { family: 4 });
      expect(err?.code).toBe(SSRF_BLOCKED_CODE);
    }
    expect((await lookupOf([], { all: true })).err?.code).toBe(SSRF_BLOCKED_CODE);
  });

  it('passes a resolver failure on, and one for a family the host lacks', async () => {
    const failure = Object.assign(new Error('gone'), { code: 'ENOTFOUND' });
    expect(await lookupOf(failure, { all: true })).toMatchObject({ err: failure, address: [] });
    expect((await lookupOf(['8.8.8.8'], { family: 6 })).err?.code).toBe('ENOTFOUND');
  });
});
