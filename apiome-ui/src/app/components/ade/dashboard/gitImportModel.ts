/**
 * The Git import panel's two gates (RCU-70, #7874): which linked accounts it lists, and which files
 * it opens.
 *
 * Both used to be written inline and both were wrong. The account list showed every linked account
 * (Google, GitLab, AWS, …) though only GitHub has repository routes, so choosing any other answered
 * "Failed to load repositories: Not Found". The file gate accepted `.json` / `.yaml` / `.yml` only,
 * while the panel's own text names GraphQL, Protobuf, RAML, Avro and Thrift as supported.
 */

import { FALLBACK_IMPORT_FILE_EXTENSIONS } from './importSourceCatalog';

/**
 * The providers that have repository routes under `/api/sso/<provider>/`. Add a provider here only
 * together with its `repos`, `files` and `content` routes.
 */
export const GIT_IMPORT_PROVIDERS: ReadonlyArray<string> = ['github'];

/**
 * Whether a linked account can be browsed by the Git import panel.
 *
 * @param account A linked account (only its `provider` is read).
 * @returns True when the account's provider has repository routes.
 */
export function isGitImportAccount(account: { provider?: string | null }): boolean {
  return GIT_IMPORT_PROVIDERS.includes((account.provider ?? '').toLowerCase());
}

/**
 * Extensions the panel cannot open even when a format declares them: a file is fetched as text, so
 * an archive cannot be read.
 */
const NOT_READABLE_AS_TEXT: ReadonlySet<string> = new Set(['.zip']);

/**
 * The extensions a repository file may carry to be opened, derived from the supported formats.
 *
 * @param extensions The import accept list (normally the registry-derived one from
 *   `useImportSources`). Absent or empty: the offline fallback list.
 * @returns Lower-case, dot-prefixed extensions, without archives.
 */
export function gitImportSpecExtensions(extensions?: ReadonlyArray<string> | null): string[] {
  const source = extensions && extensions.length > 0 ? extensions : FALLBACK_IMPORT_FILE_EXTENSIONS;
  return source.map((ext) => ext.toLowerCase()).filter((ext) => !NOT_READABLE_AS_TEXT.has(ext));
}

/**
 * Whether a repository file looks like a specification the importer can read.
 *
 * A name containing `openapi` or `swagger` is accepted whatever its extension, as before. What the
 * file really is gets decided by content detection after it is fetched; this only stops an obvious
 * non-specification (a README, an image) from being fetched at all.
 *
 * @param name The file's name (not its path).
 * @param extensions The accepted extensions, from {@link gitImportSpecExtensions}.
 * @returns True when the file may be opened.
 */
export function isGitImportSpecFile(name: string, extensions: ReadonlyArray<string>): boolean {
  const lower = name.toLowerCase();
  if (lower.includes('openapi') || lower.includes('swagger')) return true;
  return extensions.some((ext) => lower.endsWith(ext));
}

/**
 * The accepted extensions as a short phrase for an error message.
 *
 * @param extensions The accepted extensions.
 * @param limit How many to name before eliding the rest.
 * @returns For example `.yaml, .yml, .json and 6 more`.
 */
export function describeGitImportExtensions(extensions: ReadonlyArray<string>, limit = 9): string {
  const shown = extensions.slice(0, limit).join(', ');
  const remaining = extensions.length - Math.min(limit, extensions.length);
  return remaining > 0 ? `${shown} and ${remaining} more` : shown;
}
