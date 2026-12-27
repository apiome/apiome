/** The signed visitor address on Try It requests to the mock (#7736, RMK-12). */

import { describe, expect, it, vi } from 'vitest';
import { CLIENT_ADDRESS_HEADER, UNSIGNED, signClientAddress, withClientAddress } from '../clientAddress';
import type { RelayHttpRequest } from '../relay';

const SECRET = 'k'.repeat(32);
/** Also asserted by apiome-rest/tests/test_mock_client_address.py and by apiome-mock. */
const VECTOR =
  '1700000000;203.0.113.7;d9aea364519e90f729f331d84990e99c13b6765744bf981b2ce323921967deed';

/** Send one hop through the wrapper and return the headers the real client was given. */
async function sentHeaders(
  options: {
    address?: string;
    secret?: string;
    url?: string;
    ipGuard?: boolean;
    mockServerUrl?: string;
    headers?: Record<string, string>;
  } = {}
): Promise<Record<string, string>> {
  const client = vi.fn<RelayHttpRequest>();
  await withClientAddress(
    client,
    options.address ?? '203.0.113.7',
    options.mockServerUrl ?? 'http://mock.test/',
    options.secret ?? SECRET
  )(
    options.url ?? 'http://mock.test/acme/payments/2.0.0/pets',
    {
      method: 'GET',
      headers: options.headers ?? { Accept: 'application/json' },
      body: null,
      signal: new AbortController().signal,
      ipGuard: options.ipGuard ?? false,
    }
  );
  return client.mock.calls[0][1].headers;
}

describe('signClientAddress', () => {
  it('matches the vector the mock verifies', () => {
    expect(signClientAddress('203.0.113.7', SECRET, 1_700_000_000_900)).toBe(VECTOR);
  });
});

describe('withClientAddress', () => {
  it('names the visitor to the mock and keeps the composed headers', async () => {
    const headers = await sentHeaders({ address: '2001:db8::7' });
    expect(headers.Accept).toBe('application/json');
    const [stamp, address] = headers[CLIENT_ADDRESS_HEADER].split(';');
    expect(address).toBe('2001:db8::7');
    expect(headers[CLIENT_ADDRESS_HEADER]).toBe(
      signClientAddress(address, SECRET, Number(stamp) * 1000)
    );
  });

  it('never tells another host the visitor’s address', async () => {
    const composed = { Accept: 'application/json' };
    expect(await sentHeaders({ url: 'https://api.example.com/pets', ipGuard: true })).toEqual(composed);
    expect(await sentHeaders({ mockServerUrl: '', ipGuard: true })).toEqual(composed);
  });

  it('still tells the mock that a relay sent a guarded hop, such as a redirect (#7585)', async () => {
    const headers = await sentHeaders({ ipGuard: true });
    expect(headers[CLIENT_ADDRESS_HEADER]).toMatch(/^\d+;203\.0\.113\.7;[0-9a-f]{64}$/);
  });

  it('drops a header the visitor composed', async () => {
    const composed = { 'x-apiome-client-address': VECTOR };
    expect(Object.keys(await sentHeaders({ headers: composed }))).toEqual([CLIENT_ADDRESS_HEADER]);
    expect(await sentHeaders({ headers: composed, secret: ' ' })).toEqual({
      [CLIENT_ADDRESS_HEADER]: UNSIGNED,
    });
  });

  it('names nobody, but still says it is a relay, without a secret or a real address', async () => {
    expect((await sentHeaders({ secret: '' }))[CLIENT_ADDRESS_HEADER]).toBe(UNSIGNED);
    expect((await sentHeaders({ address: 'unknown' }))[CLIENT_ADDRESS_HEADER]).toBe(UNSIGNED);
  });
});
