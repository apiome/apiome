/**
 * Unit tests for workspace API key scope helpers (CTG-2.3 / #4473).
 */

import {
  API_KEY_SCOPE_PRESETS,
  allowedApiKeyScopes,
  formatApiKeyScopes,
  isApiKeyScopeAllowed,
  normalizeApiKeyScopes,
  presetFromScopes,
} from '../src/app/utils/apiKeyScopes';

describe('apiKeyScopes', () => {
  const ORIGINAL_PREVIEW = process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;

  afterEach(() => {
    if (ORIGINAL_PREVIEW === undefined) delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
    else process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = ORIGINAL_PREVIEW;
  });

  test('the agreements scopes are refused while Contract Agreements are held back (SCP-7)', () => {
    delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
    expect(isApiKeyScopeAllowed('agreements:read')).toBe(false);
    expect(isApiKeyScopeAllowed('agreements:write')).toBe(false);
    expect(isApiKeyScopeAllowed('contracts:read')).toBe(true);
    expect(allowedApiKeyScopes()).not.toContain('agreements:read');
    expect(allowedApiKeyScopes()).not.toContain('agreements:write');
    expect(() => normalizeApiKeyScopes('agreements:read')).toThrow(/Invalid API key scope "agreements:read"/);
    // The message lists what is allowed, and never offers the held-back scopes.
    expect(() => normalizeApiKeyScopes('agreements:write')).toThrow(/Allowed: (?!.*agreements)/);
    // No preset offers them.
    expect(Object.values(API_KEY_SCOPE_PRESETS).flat()).not.toContain('agreements:read');
  });

  test('the agreements scopes read fine with the preview variable set (CAG-1.1)', () => {
    process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = 'agreements';
    expect(normalizeApiKeyScopes('agreements:read,agreements:write')).toEqual([
      'agreements:read',
      'agreements:write',
    ]);
    expect(formatApiKeyScopes(['agreements:read'])).toBe('agreements:read');
    expect(isApiKeyScopeAllowed('agreements:read', 'all')).toBe(true);
    expect(isApiKeyScopeAllowed('agreements:read', '')).toBe(false);
  });

  test('normalizeApiKeyScopes defaults to full access', () => {
    expect(normalizeApiKeyScopes(null)).toEqual(['*']);
    expect(normalizeApiKeyScopes(undefined)).toEqual(['*']);
    expect(normalizeApiKeyScopes([])).toEqual(['*']);
  });

  test('normalizeApiKeyScopes accepts CI scopes', () => {
    expect(normalizeApiKeyScopes(['diff:read'])).toEqual(['diff:read']);
    expect(normalizeApiKeyScopes('lint:read,diff:read')).toEqual([
      'lint:read',
      'diff:read',
    ]);
  });

  test('normalizeApiKeyScopes rejects invalid and mixed star', () => {
    expect(() => normalizeApiKeyScopes(['write'])).toThrow(/Invalid/);
    expect(() => normalizeApiKeyScopes(['*', 'diff:read'])).toThrow(/stand alone/);
  });

  test('presets map to expected scope arrays', () => {
    expect(API_KEY_SCOPE_PRESETS.full).toEqual(['*']);
    expect(API_KEY_SCOPE_PRESETS.diff).toEqual(['diff:read']);
    expect(API_KEY_SCOPE_PRESETS.lint).toEqual(['lint:read']);
    expect(API_KEY_SCOPE_PRESETS.ci_both).toEqual(['diff:read', 'lint:read']);
    expect(API_KEY_SCOPE_PRESETS.usage).toEqual(['usage:ingest']);
    expect(API_KEY_SCOPE_PRESETS.registry_read).toEqual(['registry:read']);
    expect(API_KEY_SCOPE_PRESETS.registry_client).toEqual(['registry:read', 'registry:write']);
    expect(API_KEY_SCOPE_PRESETS.pact_read).toEqual(['pact:read']);
    expect(API_KEY_SCOPE_PRESETS.pact_publish).toEqual(['pact:read', 'pact:publish']);
    expect(API_KEY_SCOPE_PRESETS.pact_verify).toEqual(['pact:read', 'pact:verify']);
    expect(API_KEY_SCOPE_PRESETS.contracts_ci).toEqual([
      'contracts:check',
      'contracts:read',
      'contracts:write',
    ]);
  });

  test('the Contracts scopes stand on their own (SCT-1.4)', () => {
    expect(normalizeApiKeyScopes('contracts:check')).toEqual(['contracts:check']);
    expect(normalizeApiKeyScopes('contracts:read,contracts:write')).toEqual([
      'contracts:read',
      'contracts:write',
    ]);
    expect(() => normalizeApiKeyScopes('*,contracts:check')).toThrow(/must stand alone/);
    expect(() => normalizeApiKeyScopes('contracts:delete')).toThrow(
      /Invalid API key scope "contracts:delete"/,
    );
    expect(() => normalizeApiKeyScopes('contracts:delete')).toThrow(/contracts:check/);
  });

  test('the Pact Broker scopes stand on their own (PFX-4.2)', () => {
    expect(normalizeApiKeyScopes('pact:read,pact:verify')).toEqual(['pact:read', 'pact:verify']);
    expect(normalizeApiKeyScopes('pact:publish')).toEqual(['pact:publish']);
    expect(() => normalizeApiKeyScopes('*,pact:read')).toThrow(/must stand alone/);
    expect(() => normalizeApiKeyScopes('pact:write')).toThrow(/Invalid API key scope "pact:write"/);
    expect(() => normalizeApiKeyScopes('pact:write')).toThrow(/pact:verify/);
  });

  test('the schema registry scopes stand on their own (CDG-4.3)', () => {
    expect(normalizeApiKeyScopes('registry:read,registry:write')).toEqual([
      'registry:read',
      'registry:write',
    ]);
    expect(() => normalizeApiKeyScopes('*,registry:read')).toThrow(/must stand alone/);
    expect(() => normalizeApiKeyScopes('registry:admin')).toThrow(/Invalid API key scope/);
  });

  test('usage:ingest is a scope of its own (RDG-1.2)', () => {
    expect(normalizeApiKeyScopes('usage:ingest')).toEqual(['usage:ingest']);
    expect(() => normalizeApiKeyScopes('*,usage:ingest')).toThrow(/must stand alone/);
    expect(() => normalizeApiKeyScopes('agent:invoke')).toThrow(/Invalid API key scope/);
  });

  test('formatApiKeyScopes labels full access', () => {
    expect(formatApiKeyScopes(['*'])).toBe('Full access');
    expect(formatApiKeyScopes(['diff:read', 'lint:read'])).toBe(
      'diff:read, lint:read',
    );
  });

  test('presetFromScopes round-trips', () => {
    expect(presetFromScopes(['*'])).toBe('full');
    expect(presetFromScopes(['diff:read'])).toBe('diff');
    expect(presetFromScopes(['lint:read'])).toBe('lint');
    expect(presetFromScopes(['lint:read', 'diff:read'])).toBe('ci_both');
    expect(presetFromScopes(['usage:ingest'])).toBe('usage');
    expect(presetFromScopes(['registry:read'])).toBe('registry_read');
    expect(presetFromScopes(['registry:write', 'registry:read'])).toBe('registry_client');
    expect(presetFromScopes(['pact:read'])).toBe('pact_read');
    expect(presetFromScopes(['pact:publish', 'pact:read'])).toBe('pact_publish');
    expect(presetFromScopes(['pact:verify', 'pact:read'])).toBe('pact_verify');
    expect(presetFromScopes(['contracts:write', 'contracts:check', 'contracts:read'])).toBe(
      'contracts_ci',
    );
    // A single Contracts scope has no preset of its own.
    expect(presetFromScopes(['contracts:check'])).toBe('full');
  });
});
