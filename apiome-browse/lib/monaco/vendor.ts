/**
 * Read Monaco's prebuilt editor files from `node_modules` for the self-hosting route
 * (RCB-10, #7589). Server-only: it reads the file system.
 *
 * The files are `monaco-editor/min/vs/**` of the installed `monaco-editor` package, found by walking
 * up from the server's working directory to the nearest `node_modules` holding them: the monorepo
 * root in development, `/app/node_modules` in the Docker image, where `outputFileTracingIncludes` in
 * `next.config.ts` puts them. Only plain file names with a known
 * extension are served, so a request cannot leave that folder.
 */

import { promises as fs } from 'node:fs';
import path from 'node:path';

import { MONACO_VERSION } from './selfHostedMonaco';

/** The editor's folder, relative to `node_modules`. */
export const MONACO_MIN_VS = path.join('monaco-editor', 'min', 'vs');

/** Content types of the files the route serves, by extension. Anything else is refused. */
export const MONACO_CONTENT_TYPES: Readonly<Record<string, string>> = {
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
};

/** One path segment: starts with a letter or digit (so never `.` or `..`), then `[A-Za-z0-9._-]`. */
const SAFE_SEGMENT = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;

/** Most segments a path under `vs/` may have (the deepest today is `language/json/monaco.contribution.js`). */
const MAX_SEGMENTS = 4;

/**
 * Check a requested path under `vs/` and give its content type.
 *
 * @param segments The path segments after `vs/`, e.g. `['editor', 'editor.main.js']`.
 * @returns The path relative to `vs/` and its content type, or `null` when the path is not one the
 *   route may serve (empty, too deep, a `.`/`..` or odd segment, an unknown extension).
 */
export function monacoAssetRequest(segments: readonly string[]): { relative: string; contentType: string } | null {
  if (segments.length === 0 || segments.length > MAX_SEGMENTS) return null;
  if (!segments.every((segment) => SAFE_SEGMENT.test(segment))) return null;
  const relative = segments.join('/');
  const contentType = MONACO_CONTENT_TYPES[path.extname(relative).toLowerCase()];
  return contentType ? { relative, contentType } : null;
}

/**
 * Find a path under the nearest `node_modules` that has it, walking up from `start`.
 *
 * @param relative The path under `node_modules`.
 * @param start Where to start (the server's working directory by default).
 * @returns The absolute path, or `null` when no ancestor has it.
 */
export async function findInNodeModules(relative: string, start?: string): Promise<string | null> {
  // turbopackIgnore: a runtime lookup, not a file the build should trace (next.config.ts lists the files).
  let dir = path.resolve(/*turbopackIgnore: true*/ start ?? process.cwd());
  for (;;) {
    const candidate = path.join(/*turbopackIgnore: true*/ dir, 'node_modules', relative);
    try {
      await fs.access(candidate);
      return candidate;
    } catch {
      const parent = path.dirname(dir);
      if (parent === dir) return null;
      dir = parent;
    }
  }
}

/**
 * Read one editor file.
 *
 * @param version The version named in the URL; only the installed version is served.
 * @param segments The path segments after `vs/`.
 * @param start Where the `node_modules` search starts (tests).
 * @returns The file's bytes and content type, or `null` for another version, a refused path or a
 *   missing file.
 */
export async function readMonacoAsset(
  version: string,
  segments: readonly string[],
  start?: string,
): Promise<{ bytes: Buffer; contentType: string } | null> {
  if (version !== MONACO_VERSION) return null;
  const request = monacoAssetRequest(segments);
  if (!request) return null;
  const vsDir = await findInNodeModules(MONACO_MIN_VS, start);
  if (!vsDir) return null;
  const file = path.resolve(/*turbopackIgnore: true*/ vsDir, request.relative);
  if (!file.startsWith(vsDir + path.sep)) return null;
  try {
    return { bytes: await fs.readFile(file), contentType: request.contentType };
  } catch {
    return null;
  }
}
