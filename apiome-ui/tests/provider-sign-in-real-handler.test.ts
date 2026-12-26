/**
 * Provider sign-in against the installed Better Auth, not a mock of it (#8251).
 *
 * The other auth suites mock `better-auth`, which is why an upgrade that moved the OAuth callback
 * left them green. This one runs `support/provider-sign-in-harness.ts` in Node.
 *
 * @jest-environment node
 */
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

/** One sign-in, as the harness reports it. */
interface SignIn {
  sentRedirectUri: string | null;
  exchangedRedirectUri: string | null;
  location: string | null;
  sessions: number;
  accounts: string[];
}

interface Report {
  google: SignIn;
  azure: SignIn;
  twoFactorRegistered: SignIn;
  twoFactorCore: SignIn;
  ssoFirstSignIn: Omit<SignIn, 'sentRedirectUri'> & { passwords: string[]; events: string[] };
  opensTransaction: boolean;
  directIdToken: { status: number; sessions: number };
}

const UI_ROOT = path.join(__dirname, '..');

/**
 * Bundle the harness and run it. esbuild runs in its own process: it refuses Jest's `Uint8Array`.
 *
 * @returns What the harness reported.
 */
function runHarness(): Report {
  // Inside node_modules, so the bundle resolves the installed packages and git ignores it.
  const cache = path.join(UI_ROOT, 'node_modules', '.cache');
  fs.mkdirSync(cache, { recursive: true });
  const dir = fs.mkdtempSync(path.join(cache, 'provider-sign-in-'));
  try {
    const bundle = path.join(dir, 'harness.mjs');
    const script = path.join(UI_ROOT, 'tests/support/bundle-provider-sign-in-harness.mjs');
    execFileSync(process.execPath, [script, bundle], { cwd: UI_ROOT });
    const output = execFileSync(process.execPath, [bundle], { cwd: UI_ROOT, encoding: 'utf8' });
    const line = output.split('\n').find((candidate) => candidate.startsWith('REPORT '));
    if (!line) throw new Error(`The harness reported nothing:\n${output}`);
    return JSON.parse(line.slice('REPORT '.length)) as Report;
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

describe('provider sign-in through the real Better Auth handler', () => {
  let report: Report;
  beforeAll(() => {
    report = runHarness();
  }, 60_000);

  it.each(['google', 'azure'] as const)('sends %s the callback address its app is registered with', (provider) => {
    const registered = `http://app.example.test/api/auth/oauth2/callback/${provider}`;
    expect(report[provider].sentRedirectUri).toBe(registered);
    expect(report[provider].exchangedRedirectUri).toBe(registered);
  });

  it('completes the sign-in on that address', () => {
    expect(report.google).toMatchObject({ location: '/ade', sessions: 1, accounts: ['google-ada'] });
  });

  it('signs in from a multi-tenant Microsoft directory, keyed on the directory object id', () => {
    expect(report.azure).toMatchObject({ location: '/ade', sessions: 1, accounts: ['directory-oid'] });
  });

  it.each(['twoFactorRegistered', 'twoFactorCore'] as const)(
    'asks an account with two-factor on for its second factor (%s)',
    (name) => {
      expect(report[name].location).toMatch(/^\/login\/2fa\?/);
      expect(report[name].sessions).toBe(0);
    }
  );

  it('admits a first enterprise sign-in and clears its throwaway password', () => {
    expect(report.ssoFirstSignIn).toEqual({
      exchangedRedirectUri: 'http://app.example.test/api/auth/sso/callback/sso-acme',
      location: '/ade',
      sessions: 1,
      accounts: ['sso-ada'],
      passwords: [''],
      events: ['sign_up:success', 'sign_in:success'],
    });
  });

  it('sends the pool no transaction the hooks could not see into', () => {
    expect(report.opensTransaction).toBe(false);
  });

  it('gives no session for a valid ID token posted straight to /sign-in/social', () => {
    expect(report.directIdToken).toEqual({ status: 404, sessions: 0 });
  });
});
