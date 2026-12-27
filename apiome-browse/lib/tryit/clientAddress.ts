/**
 * Naming the visitor to the mock server, signed (#7736, RMK-12).
 *
 * Try It requests to a mock come from this process, so without this every visitor would share one
 * rate-limit bucket and one scenario sequence on the mock. The relay names the visitor in
 * {@link CLIENT_ADDRESS_HEADER}; the mock believes it only when the signature and its age hold.
 *
 * Header value: `<unix seconds>;<address>;<hex HMAC-SHA256 of "<unix seconds>;<address>">`, keyed
 * with `APIOME_MOCK_CLIENT_ADDRESS_SECRET` (the same value as on the mock). apiome-rest's
 * `app/mock_client_address.py` signs the same way; the tests of both assert one test vector.
 *
 * When there is nothing to sign, the header is sent as {@link UNSIGNED}. The mock ignores the value but
 * still knows that a relay sent the request, so a workspace's capture allow-list, which may name this
 * server's network, never lets a visitor record (#7730, RMK-6).
 * Server-only (`node:crypto`).
 */

import { createHmac } from 'node:crypto';
import { isIP } from 'node:net';
import type { RelayHttpRequest } from './relay';

/** Header a trusted relay names its caller in. */
export const CLIENT_ADDRESS_HEADER = 'X-Apiome-Client-Address';

/** The header's value when there is no secret or no address: it names nobody. */
export const UNSIGNED = 'unsigned';

/**
 * Build the header value that names an address as the caller.
 *
 * @param address - The visitor's IP address.
 * @param secret - The secret shared with the mock.
 * @param now - Clock in epoch milliseconds.
 * @returns The {@link CLIENT_ADDRESS_HEADER} value.
 */
export function signClientAddress(address: string, secret: string, now = Date.now()): string {
  const message = `${Math.floor(now / 1000)};${address}`;
  return `${message};${createHmac('sha256', secret).update(message).digest('hex')}`;
}

/** The origin of a URL, or null when it is not a valid URL. */
function originOf(url: string): string | null {
  try {
    return new URL(url).origin;
  } catch {
    return null;
  }
}

/**
 * Wrap the relay's HTTP client so requests to the mock server name the visitor.
 *
 * Decided by origin, not by the IP-guard exemption: a spec server or a redirect may lead to a public
 * mock on a guarded hop (RCB-6, #7585), and the mock must still know that a relay sent it. No other
 * host is told the visitor's address. A header of the same name composed by the visitor is dropped
 * on those hops.
 *
 * @param httpRequest - The client to wrap.
 * @param address - The visitor's address; anything that is not an IP address (`unknown`) is not sent.
 * @param mockServerUrl - The site's mock server URL; empty when it has none.
 * @param secret - The shared secret; unset or blank sends no address, only {@link UNSIGNED}.
 * @returns The wrapped client.
 */
export function withClientAddress(
  httpRequest: RelayHttpRequest,
  address: string,
  mockServerUrl: string,
  secret = process.env.APIOME_MOCK_CLIENT_ADDRESS_SECRET
): RelayHttpRequest {
  const mockOrigin = originOf(mockServerUrl);
  return (url, init) => {
    if (mockOrigin === null || originOf(url) !== mockOrigin) return httpRequest(url, init);
    const headers = Object.fromEntries(
      Object.entries(init.headers).filter(
        ([name]) => name.toLowerCase() !== CLIENT_ADDRESS_HEADER.toLowerCase()
      )
    );
    const key = secret?.trim();
    headers[CLIENT_ADDRESS_HEADER] = key && isIP(address) ? signClientAddress(address, key) : UNSIGNED;
    return httpRequest(url, { ...init, headers });
  };
}
