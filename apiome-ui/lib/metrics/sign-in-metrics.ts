/**
 * Sign-ins that succeeded and failed, for the metrics database (OPS-1.3, #8174).
 *
 * `apiome_auth_sign_ins_total{outcome="succeeded"|"failed"}`, served with the request metrics
 * (`http-metrics.ts`). The count has no other label: never a user, an email address, a workspace or a
 * provider's name.
 *
 * Read in the after-hook of `lastSignInPlugin` (`lib/auth/last-sign-in.ts`), which Better Auth runs after
 * every other hook, the second factor's included:
 *
 * - **succeeded**: the endpoint issued a session that survived every hook, so a sign-in that asks for a
 *   second factor counts once, when the factor is verified;
 * - **failed**: a sign-in endpoint ({@link SIGN_IN_PATHS}) answered with an error, or a provider callback
 *   sent the browser back with `error=`;
 * - anything else (the second factor asked for, a session read, a sign-out) is not counted.
 *
 * Server-only.
 */

import { httpMetrics, type LabelledCounter } from './http-metrics';

/** The `outcome` label's values. */
export const SIGN_IN_OUTCOMES = ['succeeded', 'failed'] as const;

/** One sign-in's outcome. */
export type SignInOutcome = (typeof SIGN_IN_OUTCOMES)[number];

/**
 * The Better Auth endpoints (paths under `/api/auth`) a person signs in with: a password, a one-time code,
 * a second factor, or a provider's callback (OAuth, OIDC, enterprise SSO).
 */
export const SIGN_IN_PATHS: readonly RegExp[] = [
  /^\/sign-in\/email$/,
  /^\/one-time-code\/verify$/,
  /^\/two-factor\/verify-(totp|otp|backup-code)$/,
  /^\/callback\//,
  /^\/oauth2\/callback\//,
  /^\/sso\/callback(\/|$)/,
  /^\/sso\/saml2\/(callback|sp\/acs)\//,
];

/** What the outcome is read from: the endpoint context of a Better Auth after-hook. */
export interface SignInContext {
  path?: unknown;
  context?: {
    newSession?: { user?: { id?: unknown } | null } | null;
    /** What the endpoint answered: an `APIError` (a redirect is one, status 302) or a `Response`. */
    returned?: unknown;
  } | null;
}

/** The HTTP status of what an endpoint answered, or null. */
function statusOf(returned: unknown): number | null {
  if (!returned || typeof returned !== 'object') return null;
  const candidate = returned as { statusCode?: unknown; status?: unknown };
  if (typeof candidate.statusCode === 'number') return candidate.statusCode;
  if (typeof candidate.status === 'number') return candidate.status;
  return null;
}

/** The `Location` an endpoint answered with, or an empty string. */
function locationOf(returned: unknown): string {
  const headers = (returned as { headers?: unknown } | null)?.headers;
  if (!headers) return '';
  if (typeof (headers as Headers).get === 'function') return (headers as Headers).get('location') ?? '';
  const record = headers as Record<string, unknown>;
  return String(record.location ?? record.Location ?? '');
}

/**
 * The outcome of one Better Auth endpoint call, if it was a sign-in.
 *
 * @param ctx - The after-hook's endpoint context.
 * @returns `succeeded`, `failed`, or null when the call was no sign-in or is not over yet.
 */
export function signInOutcome(ctx: SignInContext | null | undefined): SignInOutcome | null {
  const userId = ctx?.context?.newSession?.user?.id;
  if (typeof userId === 'string' && userId !== '') return 'succeeded';
  const path = typeof ctx?.path === 'string' ? ctx.path : '';
  if (!SIGN_IN_PATHS.some((pattern) => pattern.test(path))) return null;
  const returned = ctx?.context?.returned;
  const status = statusOf(returned);
  if (status !== null && status >= 400) return 'failed';
  if (status !== null && status >= 300 && /[?&#]error=/.test(locationOf(returned))) return 'failed';
  return null;
}

/** This process's sign-in counter. */
export function signInCounter(): LabelledCounter {
  return httpMetrics().counter(
    'apiome_auth_sign_ins',
    'Sign-ins, by outcome: succeeded (a session was issued) or failed.',
    'outcome',
    SIGN_IN_OUTCOMES
  );
}

/**
 * Count the call when it was a sign-in. Never throws.
 *
 * @param ctx - The after-hook's endpoint context.
 * @param counter - Where to count (tests); the process's {@link signInCounter} by default.
 */
export function recordSignInOutcome(ctx: SignInContext | null | undefined, counter?: LabelledCounter): void {
  try {
    const outcome = signInOutcome(ctx);
    if (outcome) (counter ?? signInCounter()).inc(outcome);
  } catch (error) {
    console.warn('[metrics] could not count a sign-in:', (error as Error)?.name ?? 'Error');
  }
}
