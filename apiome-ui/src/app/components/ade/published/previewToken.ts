/**
 * The browser's half of opening a private version without its key in the URL (RCU-61, #7865).
 *
 * @see `src/app/api/published/preview-token/route.ts` — the exchange itself.
 */

import type { PublishedVersion } from './publishedModel';

/** What the dialog says when the exchange failed without a reason of its own. */
export const PREVIEW_TOKEN_FAILURE = 'The private version could not be opened. Try again.';

/** A preview token, or why there is none. */
export type PreviewTokenResult = { ok: true; token: string } | { ok: false; error: string };

/**
 * Exchange an API key for a token that opens one private version for a few minutes.
 *
 * @param version The published revision to open.
 * @param apiKey The workspace API key, as typed or remembered.
 * @returns The token, or the reason to show. Never rejects.
 */
export async function requestPreviewToken(
  version: PublishedVersion,
  apiKey: string
): Promise<PreviewTokenResult> {
  try {
    const response = await fetch('/api/published/preview-token', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        projectSlug: version.project_slug,
        version: version.version_id,
        apiKey,
      }),
    });
    const data = (await response.json()) as { token?: unknown; error?: unknown } | null;
    if (response.ok && typeof data?.token === 'string') return { ok: true, token: data.token };
    return {
      ok: false,
      error: typeof data?.error === 'string' && data.error ? data.error : PREVIEW_TOKEN_FAILURE,
    };
  } catch {
    return { ok: false, error: PREVIEW_TOKEN_FAILURE };
  }
}
