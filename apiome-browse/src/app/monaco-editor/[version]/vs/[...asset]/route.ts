import { readMonacoAsset } from '../../../../../../lib/monaco/vendor';

/**
 * GET /monaco-editor/{version}/vs/{asset…} — the Monaco editor, served from this site (RCB-10, #7589).
 *
 * Serves the prebuilt editor of the installed `monaco-editor` package (`min/vs`) so the Code view,
 * the Try It body editor and the response viewer load nothing from a CDN
 * (`lib/monaco/selfHostedMonaco.ts`). Another version, a path outside `vs/` or an unknown file type
 * is a 404. The version is in the URL, so the files are cached for good.
 *
 * @param _request The request (unused).
 * @param context The route params: `version` and the `asset` path segments.
 * @returns The file, or `404`.
 */
export async function GET(
  _request: Request,
  { params }: { params: Promise<{ version: string; asset: string[] }> },
): Promise<Response> {
  const { version, asset } = await params;
  const found = await readMonacoAsset(version, asset);
  if (!found) return new Response('Not found', { status: 404 });
  return new Response(new Uint8Array(found.bytes), {
    headers: {
      'Content-Type': found.contentType,
      'X-Content-Type-Options': 'nosniff',
      'Cache-Control': 'public, max-age=31536000, immutable',
    },
  });
}
