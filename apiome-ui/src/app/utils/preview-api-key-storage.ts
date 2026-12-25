/**
 * Remembers a workspace API key for one browser tab, so the Published page can open private
 * versions without asking for it every time.
 *
 * The key is held in `sessionStorage` only, under the user and the workspace it was typed for
 * (RCU-61, #7865): it ends with the tab, and {@link clearAllPreviewApiKeys} removes it on sign-out
 * and on a workspace switch. Releases before that kept it in `localStorage`;
 * {@link clearLegacyPreviewApiKeys} removes what they left behind.
 */

/** What every version of the storage key starts with. */
const STORAGE_FAMILY = 'apiome.previewApiKey.';

const STORAGE_PREFIX = `${STORAGE_FAMILY}v2:`;

type MaybeId = string | null | undefined;

/** The storage key of one user's remembered API key for one workspace. */
export function previewApiKeyStorageKey(userId: string, tenantId: string): string {
  return `${STORAGE_PREFIX}${userId}:${tenantId}`;
}

/**
 * Read the remembered key.
 *
 * @param userId The signed-in user.
 * @param tenantId The current workspace.
 * @returns The key, or `null` when none is remembered or storage is unavailable.
 */
export function getStoredPreviewApiKey(userId: MaybeId, tenantId: MaybeId): string | null {
  if (!userId || !tenantId || typeof window === 'undefined') return null;
  try {
    return sessionStorage.getItem(previewApiKeyStorageKey(userId, tenantId))?.trim() || null;
  } catch {
    return null;
  }
}

/** Remember a key for this tab. A blank key forgets the one there is. */
export function setStoredPreviewApiKey(userId: string, tenantId: string, apiKey: string): void {
  if (typeof window === 'undefined') return;
  const key = apiKey.trim();
  if (!key) {
    clearStoredPreviewApiKey(userId, tenantId);
    return;
  }
  try {
    sessionStorage.setItem(previewApiKeyStorageKey(userId, tenantId), key);
  } catch {
    /* quota / private mode */
  }
}

/** Forget one user's key for one workspace. */
export function clearStoredPreviewApiKey(userId: MaybeId, tenantId: MaybeId): void {
  if (!userId || !tenantId || typeof window === 'undefined') return;
  try {
    sessionStorage.removeItem(previewApiKeyStorageKey(userId, tenantId));
  } catch {
    /* ignore */
  }
}

/** Remove every preview key, of any user, workspace and release, from one store. */
function clearFamily(store: () => Storage): void {
  if (typeof window === 'undefined') return;
  try {
    const storage = store();
    for (const name of Object.keys(storage)) {
      if (name.startsWith(STORAGE_FAMILY)) storage.removeItem(name);
    }
  } catch {
    /* storage unavailable: nothing is remembered there */
  }
}

/** Remove the keys that earlier releases kept in `localStorage`. */
export function clearLegacyPreviewApiKeys(): void {
  clearFamily(() => localStorage);
}

/** Forget every preview key this tab remembers: when the session ends and on a workspace switch. */
export function clearAllPreviewApiKeys(): void {
  clearFamily(() => sessionStorage);
  clearLegacyPreviewApiKeys();
}
