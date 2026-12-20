/**
 * The largest specification file the import wizard reads (RCU-56, #7860).
 *
 * The wizard sends the parsed document to a server action, which refuses a larger body than
 * `APIOME_SERVER_ACTION_BODY_LIMIT`. Checking the file's size first says so before the browser has
 * spent memory reading and parsing a file that could not be imported anyway.
 */

/** The limit when none is configured: the server action default in `next.config.ts`. */
const DEFAULT_LIMIT = '25mb';

const UNIT_BYTES: Record<string, number> = { b: 1, kb: 1024, mb: 1024 ** 2, gb: 1024 ** 3 };

/**
 * Read a size in Next's syntax (`25mb`, `512kb`, `1048576`).
 *
 * @param size - the size.
 * @returns the number of bytes, or null when it cannot be read.
 */
export function parseByteSize(size: string): number | null {
  const match = /^(\d+(?:\.\d+)?)\s*(b|kb|mb|gb)?$/i.exec(size.trim());
  return match ? Math.floor(Number(match[1]) * UNIT_BYTES[(match[2] ?? 'b').toLowerCase()]) : null;
}

/** The limit in bytes. `next.config.ts` inlines the configured one at build time. */
export const MAX_SPEC_SOURCE_BYTES =
  parseByteSize(process.env.APIOME_SPEC_SOURCE_LIMIT ?? DEFAULT_LIMIT) ?? parseByteSize(DEFAULT_LIMIT)!;

/** A size in megabytes, to one decimal at most. */
function megabytes(bytes: number): string {
  return `${Number((bytes / UNIT_BYTES.mb).toFixed(1)).toLocaleString('en-US')} MB`;
}

/**
 * Why a file is too large to read.
 *
 * @param file - the chosen file.
 * @param limit - the largest size accepted, in bytes.
 * @returns the message, or null when the file can be read.
 */
export function specFileTooLarge(file: Pick<File, 'name' | 'size'>, limit: number = MAX_SPEC_SOURCE_BYTES): string | null {
  if (file.size <= limit) return null;
  return `${file.name} is ${megabytes(file.size)}. The import wizard reads files up to ${megabytes(limit)}.`;
}
