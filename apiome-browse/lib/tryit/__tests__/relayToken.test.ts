/**
 * The Try It page token (RCB-3, #7582): minted for one version, valid for that version until it
 * expires, and nothing else.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';
import { mintRelayToken, RELAY_TOKEN_TTL_MS, relayTokenSecret, verifyRelayToken } from '../relayToken';

const SECRET = 'a'.repeat(32);
const CONTEXT = { tenantSlug: 'acme', projectSlug: 'payments', versionSlug: '2.0.0' };
const T0 = 1_800_000_000_000;

afterEach(() => {
  vi.unstubAllEnvs();
});

describe('relay token', () => {
  it('is valid for its own version until it expires', () => {
    const token = mintRelayToken(CONTEXT, { secret: SECRET, now: () => T0 });
    expect(token).toMatch(/^v1\.\d+\.[A-Za-z0-9_-]{43}$/);
    expect(verifyRelayToken(token, CONTEXT, { secret: SECRET, now: () => T0 })).toBe('valid');
    expect(
      verifyRelayToken(token, CONTEXT, { secret: SECRET, now: () => T0 + RELAY_TOKEN_TTL_MS - 1000 })
    ).toBe('valid');
    expect(
      verifyRelayToken(token, CONTEXT, { secret: SECRET, now: () => T0 + RELAY_TOKEN_TTL_MS + 1000 })
    ).toBe('expired');
  });

  it('is refused for another version, project or organization', () => {
    const token = mintRelayToken(CONTEXT, { secret: SECRET, now: () => T0 });
    for (const other of [
      { ...CONTEXT, versionSlug: '1.0.0' },
      { ...CONTEXT, projectSlug: 'billing' },
      { ...CONTEXT, tenantSlug: 'globex' },
    ]) {
      expect(verifyRelayToken(token, other, { secret: SECRET, now: () => T0 })).toBe('invalid');
    }
  });

  it('is refused when signed with another key, tampered with or malformed', () => {
    const token = mintRelayToken(CONTEXT, { secret: SECRET, now: () => T0 });
    const opts = { secret: SECRET, now: () => T0 };
    expect(verifyRelayToken(token, CONTEXT, { ...opts, secret: 'b'.repeat(32) })).toBe('invalid');
    // A later expiry with the old signature.
    const [, expires, signature] = token.split('.');
    expect(verifyRelayToken(`v1.${Number(expires) + 3600}.${signature}`, CONTEXT, opts)).toBe('invalid');
    for (const bad of ['v1', 'v2.1.x', `v1.${expires}.short`, 'garbage', `${token}x`]) {
      expect(verifyRelayToken(bad, CONTEXT, opts)).toBe('invalid');
    }
    expect(verifyRelayToken(null, CONTEXT, opts)).toBe('missing');
    expect(verifyRelayToken('', CONTEXT, opts)).toBe('missing');
  });

  it('shares the process key between bundles: the page mints, the relay route verifies (#8098)', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    vi.stubEnv('BROWSE_TRY_IT_TOKEN_SECRET', '');
    vi.resetModules();
    const page = await import('../relayToken');
    vi.resetModules();
    const route = await import('../relayToken');
    expect(route).not.toBe(page);
    expect(route.verifyRelayToken(page.mintRelayToken(CONTEXT), CONTEXT)).toBe('valid');
  });

  it('uses BROWSE_TRY_IT_TOKEN_SECRET when it is long enough, a process key otherwise', () => {
    vi.spyOn(console, 'warn').mockImplementation(() => undefined);
    vi.stubEnv('BROWSE_TRY_IT_TOKEN_SECRET', 'c'.repeat(40));
    expect(relayTokenSecret()).toBe('c'.repeat(40));

    vi.stubEnv('BROWSE_TRY_IT_TOKEN_SECRET', 'short');
    const fallback = relayTokenSecret();
    expect(fallback).not.toBe('short');
    expect(fallback.length).toBeGreaterThanOrEqual(32);
    expect(relayTokenSecret()).toBe(fallback);

    // Minting and checking without an explicit key agree.
    const token = mintRelayToken(CONTEXT);
    expect(verifyRelayToken(token, CONTEXT)).toBe('valid');
  });
});
