/**
 * @jest-environment node
 */
/**
 * Sign-ins that succeeded and failed (OPS-1.3, #8174): `lib/metrics/sign-in-metrics.ts`.
 */

import { HttpMetrics, httpMetrics } from '../lib/metrics/http-metrics';
import { recordSignInOutcome, signInCounter, signInOutcome } from '../lib/metrics/sign-in-metrics';

const session = { newSession: { user: { id: 'user-ada' } } };

const STATUS: Record<string, number> = { FOUND: 302, BAD_REQUEST: 400, UNAUTHORIZED: 401 };

/**
 * An error shaped as better-call's `APIError` (`status`, `statusCode`, `headers`), which Better Auth sets on
 * `ctx.context.returned`; a redirect is one with status 302. (better-auth ships ESM only, which this Jest
 * setup cannot load.)
 */
class APIError extends Error {
  readonly statusCode: number;
  constructor(
    readonly status: string,
    _body?: unknown,
    readonly headers: Record<string, string> = {}
  ) {
    super(status);
    this.statusCode = STATUS[status];
  }
}

describe('signInOutcome', () => {
  it('is succeeded whenever a session was issued', () => {
    expect(signInOutcome({ path: '/sign-in/email', context: session })).toBe('succeeded');
    expect(signInOutcome({ path: '/two-factor/verify-totp', context: session })).toBe('succeeded');
    expect(signInOutcome({ path: '/callback/:id', context: session })).toBe('succeeded');
  });

  it('is failed when a sign-in endpoint answered with an error', () => {
    const wrongPassword = new APIError('UNAUTHORIZED', { message: 'Invalid email or password' });
    expect(signInOutcome({ path: '/sign-in/email', context: { returned: wrongPassword } })).toBe('failed');
    expect(signInOutcome({ path: '/two-factor/verify-otp', context: { returned: new APIError('UNAUTHORIZED') } })).toBe('failed');
    expect(signInOutcome({ path: '/one-time-code/verify', context: { returned: new Response(null, { status: 401 }) } })).toBe('failed');
  });

  it('is failed when a provider callback sends the browser back with error=', () => {
    const back = new APIError('FOUND', undefined, { Location: '/login?error=access_denied' });
    expect(signInOutcome({ path: '/callback/:id', context: { returned: back } })).toBe('failed');
    expect(signInOutcome({ path: '/oauth2/callback/:providerId', context: { returned: back } })).toBe('failed');
    expect(signInOutcome({ path: '/sso/saml2/callback/:providerId', context: { returned: back } })).toBe('failed');
  });

  it('is nothing for a second factor asked for, a redirect without an error, or another endpoint', () => {
    expect(signInOutcome({ path: '/sign-in/email', context: { returned: { twoFactorRedirect: true } } })).toBeNull();
    const toSecondFactor = new APIError('FOUND', undefined, { Location: '/login/2fa' });
    expect(signInOutcome({ path: '/callback/:id', context: { returned: toSecondFactor } })).toBeNull();
    expect(signInOutcome({ path: '/get-session', context: { returned: new APIError('UNAUTHORIZED') } })).toBeNull();
    expect(signInOutcome({ path: '/sign-in/social', context: { returned: new APIError('BAD_REQUEST') } })).toBeNull();
    expect(signInOutcome(null)).toBeNull();
  });
});

describe('recordSignInOutcome', () => {
  it('counts by outcome only, in the process metrics', () => {
    const counter = signInCounter();
    const succeeded = counter.get('succeeded');
    const failed = counter.get('failed');
    recordSignInOutcome({ path: '/sign-in/email', context: session });
    recordSignInOutcome({ path: '/sign-in/email', context: { returned: new APIError('UNAUTHORIZED') } });
    recordSignInOutcome({ path: '/get-session', context: {} });
    expect(counter.get('succeeded')).toBe(succeeded + 1);
    expect(counter.get('failed')).toBe(failed + 1);
    const text = httpMetrics().render();
    expect(text).toContain('# TYPE apiome_auth_sign_ins_total counter');
    expect(text).toMatch(/^apiome_auth_sign_ins_total\{outcome="succeeded"\} \d/m);
    expect(text).toMatch(/^apiome_auth_sign_ins_total\{outcome="failed"\} \d/m);
    expect(text).not.toContain('user-ada');
  });

  it('never throws', () => {
    const broken = { inc: () => { throw new Error('no'); }, get: () => 0 };
    const warn = jest.spyOn(console, 'warn').mockImplementation(() => undefined);
    expect(() => recordSignInOutcome({ path: '/sign-in/email', context: session }, broken)).not.toThrow();
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });

  it('writes into the counter it is given', () => {
    const counter = new HttpMetrics().counter('apiome_auth_sign_ins', 'x', 'outcome', ['succeeded', 'failed']);
    recordSignInOutcome({ path: '/sign-in/email', context: session }, counter);
    expect(counter.get('succeeded')).toBe(1);
  });
});
