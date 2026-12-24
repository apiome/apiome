/**
 * Load Monaco from this site, not from jsDelivr (RCB-10, #7589).
 *
 * Left alone, `@monaco-editor/react` fetches Monaco from `cdn.jsdelivr.net` at runtime: the editor
 * breaks under a strict CSP or on an air-gapped self-host, readers' addresses go to a third party,
 * and a compromised CDN would run script on the page where readers type API credentials.
 *
 * Browse instead serves the prebuilt editor of its own `monaco-editor` dependency
 * (`node_modules/monaco-editor/min/vs`) from `/monaco-editor/<version>/vs/…`
 * (`src/app/monaco-editor/[version]/vs/[...asset]/route.ts`), and
 * {@link configureSelfHostedMonaco} points the loader there. Monaco's web workers and its icon font
 * come from the same place. The version in the path changes with every upgrade, so browsers may
 * cache the files for good.
 *
 * Framework-free and safe in client code, so it is unit-testable under the Browse Vitest setup.
 */

import monacoPackage from 'monaco-editor/package.json';
import { basePath, withBasePath } from '../basePath';

/** The installed `monaco-editor` version, e.g. `0.55.1`. */
export const MONACO_VERSION: string = monacoPackage.version;

/** The route the editor files are served under, before the version. */
export const MONACO_ROUTE_PREFIX = '/monaco-editor';

/** The `loader` export of `@monaco-editor/react`, as far as this module uses it. */
export type MonacoLoader = {
  /** Configure where the editor comes from. */
  config: (config: { paths: { vs: string } }) => void;
};

/**
 * The URL of Monaco's `vs` folder on this site.
 *
 * @param version The `monaco-editor` version; defaults to the installed one.
 * @param base The Browse base path; defaults to `NEXT_PUBLIC_BASE_PATH`.
 * @returns E.g. `/monaco-editor/0.55.1/vs`, or `/browse/monaco-editor/0.55.1/vs` under a base path.
 */
export function monacoVsPath(version: string = MONACO_VERSION, base: string = basePath()): string {
  return withBasePath(`${MONACO_ROUTE_PREFIX}/${encodeURIComponent(version)}/vs`, base);
}

/**
 * Point `@monaco-editor/react` at the copy of Monaco this site serves. Call it before the first
 * editor mounts; calling it again only repeats the same setting.
 *
 * @param loader The `loader` export of `@monaco-editor/react`.
 * @param vs The `vs` folder URL; defaults to {@link monacoVsPath}.
 */
export function configureSelfHostedMonaco(loader: MonacoLoader, vs: string = monacoVsPath()): void {
  loader.config({ paths: { vs } });
}
