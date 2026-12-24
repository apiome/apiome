import { describe, expect, it } from 'vitest';
import { MONACO_VERSION } from '../../../../../../lib/monaco/selfHostedMonaco';
import { GET } from './route';

/** RCB-10 (#7589): the self-hosted Monaco route. Run from `apiome-browse/`, so `node_modules` is found. */

/** Call the route for a version and path under `vs/`. */
function get(version: string, asset: string[]): Promise<Response> {
  return GET(new Request('http://browse.test/'), { params: Promise.resolve({ version, asset }) });
}

describe('GET /monaco-editor/{version}/vs/{asset…}', () => {
  it('serves the loader as JavaScript, cached for good', async () => {
    const response = await get(MONACO_VERSION, ['loader.js']);
    expect(response.status).toBe(200);
    expect(response.headers.get('Content-Type')).toBe('text/javascript; charset=utf-8');
    expect(response.headers.get('X-Content-Type-Options')).toBe('nosniff');
    expect(response.headers.get('Cache-Control')).toBe('public, max-age=31536000, immutable');
    expect((await response.text()).length).toBeGreaterThan(0);
  });

  it('answers 404 for another version or a path outside vs/', async () => {
    expect((await get('0.0.1', ['loader.js'])).status).toBe(404);
    expect((await get(MONACO_VERSION, ['..', 'package.json'])).status).toBe(404);
  });
});
