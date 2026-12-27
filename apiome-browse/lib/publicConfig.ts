/**
 * The addresses Browse gives to its visitors' browsers (RCB-29, #7608).
 *
 * Server-side only: a server component calls {@link publicConfig} and passes the value it needs to its
 * client components as a prop. A client component must not read `process.env.NEXT_PUBLIC_*` for an
 * address: Next writes that value into the script when the image is built, so the browser would talk to
 * another REST API than the one the server was started with.
 *
 * The environment is read through a variable for the same reason: Next replaces the literal
 * `process.env.NEXT_PUBLIC_…` in server code too.
 */

import { mockPublicBaseUrl } from './mock/mockUrl';
import { DEFAULT_REST_API_BASE_URL } from './security-headers';

/** The environment variables this module reads. */
type Env = Record<string, string | undefined>;

/** What the browser may be told about this deployment. */
export interface PublicConfig {
  /** The REST root as browsers reach it, ending in `/v1` (`NEXT_PUBLIC_REST_API_BASE_URL`). */
  restApiBaseUrl: string;
  /** The mock server as browsers reach it (`APIOME_MOCK_PUBLIC_BASE_URL`), or `''` when there is none. */
  mockBaseUrl: string;
}

/**
 * Read the public addresses when they are needed, not when the site is built.
 *
 * @param env - The environment to read (`process.env` by default).
 * @returns The addresses. Outside production an unset one is the local development server's.
 * @throws Error in production when `NEXT_PUBLIC_REST_API_BASE_URL` is unset or blank: a visitor's
 *   browser cannot reach the server's `localhost`.
 */
export function publicConfig(env: Env = process.env): PublicConfig {
  const restApiBaseUrl = env.NEXT_PUBLIC_REST_API_BASE_URL?.trim();
  if (!restApiBaseUrl && env.NODE_ENV === 'production') {
    throw new Error(
      'NEXT_PUBLIC_REST_API_BASE_URL is not set. Set it to the REST API address that browsers reach, ' +
        'ending in /v1 (for example https://api.example.com/v1), in the environment Browse is started with.'
    );
  }
  return {
    restApiBaseUrl: restApiBaseUrl || DEFAULT_REST_API_BASE_URL,
    mockBaseUrl: mockPublicBaseUrl(env),
  };
}

/**
 * Stop a production server that has no public REST address, with the reason in the log. An error thrown
 * from the start-up hook is not enough: Next.js logs it, keeps running and answers every request `500`.
 */
export function exitWithoutPublicConfig(): void {
  try {
    publicConfig();
  } catch (err) {
    console.error(`[apiome-browse] not started: ${(err as Error).message}`);
    process.exit(1);
  }
}
