import {
  clearAllPreviewApiKeys,
  clearLegacyPreviewApiKeys,
  clearStoredPreviewApiKey,
  getStoredPreviewApiKey,
  previewApiKeyStorageKey,
  setStoredPreviewApiKey,
} from '../../src/app/utils/preview-api-key-storage';

describe('preview-api-key-storage', () => {
  const user = 'user-uuid-1';
  const tenant = 'tenant-uuid-1';

  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
  });

  it('uses a storage key per user and tenant', () => {
    expect(previewApiKeyStorageKey(user, tenant)).toBe(`apiome.previewApiKey.v2:${user}:${tenant}`);
  });

  it('round-trips a trimmed key in session storage only (RCU-61)', () => {
    setStoredPreviewApiKey(user, tenant, '  sk_test_abc  ');
    expect(getStoredPreviewApiKey(user, tenant)).toBe('sk_test_abc');
    expect(sessionStorage).toHaveLength(1);
    expect(localStorage).toHaveLength(0);
  });

  it("does not return another user's or another tenant's key", () => {
    setStoredPreviewApiKey(user, tenant, 'sk_x');
    expect(getStoredPreviewApiKey('user-uuid-2', tenant)).toBeNull();
    expect(getStoredPreviewApiKey(user, 'tenant-uuid-2')).toBeNull();
  });

  it('stores nothing for a whitespace-only write', () => {
    setStoredPreviewApiKey(user, tenant, '   ');
    expect(sessionStorage).toHaveLength(0);
  });

  it('clearStoredPreviewApiKey removes the entry', () => {
    setStoredPreviewApiKey(user, tenant, 'sk_x');
    clearStoredPreviewApiKey(user, tenant);
    expect(getStoredPreviewApiKey(user, tenant)).toBeNull();
  });

  it('returns null when the user or tenant is missing', () => {
    expect(getStoredPreviewApiKey(null, tenant)).toBeNull();
    expect(getStoredPreviewApiKey(user, undefined)).toBeNull();
  });

  it('clearAllPreviewApiKeys removes every preview key from both stores, and nothing else', () => {
    setStoredPreviewApiKey(user, tenant, 'sk_1');
    setStoredPreviewApiKey(user, 'tenant-uuid-2', 'sk_2');
    localStorage.setItem('apiome.previewApiKey.v1:a', 'sk_3');
    localStorage.setItem('apiome.previewApiKey.v1:b', 'sk_4');
    localStorage.setItem('apiome.theme', 'dark');
    sessionStorage.setItem('other', 'kept');

    clearAllPreviewApiKeys();

    expect(Object.keys(sessionStorage)).toEqual(['other']);
    expect(Object.keys(localStorage)).toEqual(['apiome.theme']);
  });

  it('clearLegacyPreviewApiKeys leaves the key of this tab', () => {
    setStoredPreviewApiKey(user, tenant, 'sk_1');
    localStorage.setItem('apiome.previewApiKey.v1:a', 'sk_3');
    clearLegacyPreviewApiKeys();
    expect(localStorage).toHaveLength(0);
    expect(getStoredPreviewApiKey(user, tenant)).toBe('sk_1');
  });
});
