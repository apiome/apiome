/**
 * Format maturity in the UI (FMT-2, #8017 / #8018).
 *
 * Every format Apiome reads or writes carries a **maturity** on the server (FMT-1): `stable`
 * formats are round-trip tested in CI over their import corpus, every other format is `beta`. The
 * UI shows a **Beta** badge wherever a beta format is chosen or shown, and a one-line notice on the
 * result of a beta import, export or conversion. Stable formats show nothing.
 *
 * This module is the pure half of that: the types, the copy, the docs link, and the lookup that
 * turns any format token the UI holds (a catalog item's `sourceFormat`, an import-source key, an
 * export target key, a version key such as `openapi-3.1`) into a maturity. The React half — the
 * store the app shell fills once, the badge and the notice — lives beside the components that use
 * it (`components/ui/FormatMaturityBadge.tsx`).
 *
 * The answer comes from the server's format matrix (`GET /v1/formats/matrix`, proxied as
 * `GET /api/formats/maturity`), never from a list kept here: a format promoted to stable on the
 * server loses its badge with no UI change. A format the matrix does not name — or every format,
 * before the matrix has loaded or when it cannot be reached — has an **unknown** maturity and is
 * shown without a badge, because claiming "Beta" without the server saying so would be a guess.
 */

import { resolveCatalogFormat, catalogFormatFamilyId } from './catalog-format-registry';
import { catalogAdapterForFormat } from './catalog-import-formats';
import { buildDocsHref } from './docsLinks';

/** The two maturities the server declares (REST `FormatMaturity`). */
export type FormatMaturity = 'stable' | 'beta';

/**
 * The slice of a format-matrix row this module reads (REST `FormatMatrixRow`). Every field but
 * `key` is optional so an older REST build — one without `maturity` — degrades to "unknown"
 * instead of failing to parse.
 */
export interface FormatMaturityRow {
  /** The import-source registry key, e.g. `raml`, `grpc`, `openapi`. */
  key: string;
  /** `stable` or `beta`; absent on REST builds older than FMT-1. */
  maturity?: string | null;
  /** Every version key the adapter emits, e.g. `openapi-3.1`, `swagger-2.0`. */
  version_coverage?: readonly string[] | null;
  /** The export half; its `target_key` is the emitter key an export target card carries. */
  export_support?: { target_key?: string | null } | null;
}

/** Format token (lower-cased) → maturity. Built once from the matrix by {@link buildFormatMaturityIndex}. */
export type FormatMaturityIndex = ReadonlyMap<string, FormatMaturity>;

/** The badge's text. */
export const BETA_BADGE_LABEL = 'Beta';

/** The badge's tooltip and accessible description. */
export const BETA_BADGE_TITLE =
  'Beta format: it works, but its round-trip fidelity is not tested in CI.';

/** The one-line notice shown on the result of a beta import, export or conversion. */
export const BETA_RESULT_NOTICE = 'Beta format: check the result. Conversion may leave out detail.';

/** The link text that follows the notice. */
export const FORMAT_MATURITY_LINK_LABEL = 'Format maturity';

/** The label of the format pickers' optional filter. */
export const STABLE_ONLY_FILTER_LABEL = 'Stable formats only';

/**
 * Where the notice links: the **Format maturity** section of the Supported formats page, which
 * explains what stable and beta mean.
 */
export const FORMAT_MATURITY_DOCS_HREF = buildDocsHref(
  'apiome-docs/docs/bring-in/supported-formats.md',
  'stable-and-beta',
);

/**
 * Narrow an untyped maturity value to {@link FormatMaturity}.
 *
 * @param value The raw value off a REST payload.
 * @returns `stable` or `beta`, or `null` for anything else (absent, empty, an unknown word).
 */
export function parseFormatMaturity(value: unknown): FormatMaturity | null {
  if (typeof value !== 'string') return null;
  const normalized = value.trim().toLowerCase();
  return normalized === 'stable' || normalized === 'beta' ? normalized : null;
}

/**
 * Trim untyped format-matrix rows to the fields this module reads, dropping malformed rows.
 *
 * @param rows The `formats` array of a `GET /v1/formats/matrix` response (untrusted).
 * @returns The slim rows; empty when `rows` is not an array.
 */
export function slimFormatMaturityRows(rows: unknown): FormatMaturityRow[] {
  if (!Array.isArray(rows)) return [];
  const out: FormatMaturityRow[] = [];
  for (const row of rows) {
    if (!row || typeof row !== 'object') continue;
    const r = row as Record<string, unknown>;
    if (typeof r.key !== 'string') continue;
    const exportSupport = r.export_support as { target_key?: unknown } | null | undefined;
    const targetKey = exportSupport && typeof exportSupport.target_key === 'string' ? exportSupport.target_key : null;
    out.push({
      key: r.key,
      maturity: parseFormatMaturity(r.maturity),
      version_coverage: Array.isArray(r.version_coverage)
        ? r.version_coverage.filter((v): v is string => typeof v === 'string')
        : [],
      export_support: { target_key: targetKey },
    });
  }
  return out;
}

/** Lower-case and trim a token so lookups ignore case and stray spaces. */
function normalizeToken(token: string): string {
  return token.trim().toLowerCase();
}

/**
 * Build the lookup index from the format matrix rows.
 *
 * Each row is indexed under its import key, its export target key and every version key it
 * covers, so a token from any surface — an import card, an export card, a catalog item — finds
 * its row. When two rows claim the same token the first one wins, matching the matrix's order.
 *
 * @param rows The matrix rows (may be empty or absent).
 * @returns The index; empty when no row carries a recognised maturity.
 */
export function buildFormatMaturityIndex(
  rows: ReadonlyArray<FormatMaturityRow> | null | undefined,
): FormatMaturityIndex {
  const index = new Map<string, FormatMaturity>();
  const add = (token: string | null | undefined, maturity: FormatMaturity) => {
    if (typeof token !== 'string') return;
    const key = normalizeToken(token);
    if (key && !index.has(key)) index.set(key, maturity);
  };

  for (const row of rows ?? []) {
    if (!row || typeof row.key !== 'string') continue;
    const maturity = parseFormatMaturity(row.maturity);
    if (!maturity) continue;
    add(row.key, maturity);
    add(row.export_support?.target_key, maturity);
    for (const version of row.version_coverage ?? []) add(version, maturity);
  }
  return index;
}

/**
 * The tokens to try for a format, most specific first: the raw token, the import adapter the
 * catalog routes it to, the catalog registry's canonical id and the format family.
 *
 * @param format Any format token the UI holds.
 * @returns The candidate tokens, lower-cased and de-duplicated.
 */
export function formatMaturityCandidates(format: string): string[] {
  const raw = normalizeToken(format);
  const entryId = resolveCatalogFormat(raw)?.id;
  const candidates = [
    raw,
    catalogAdapterForFormat(raw)?.sourceKind,
    entryId,
    entryId ? catalogAdapterForFormat(entryId)?.sourceKind : undefined,
    catalogFormatFamilyId(raw),
  ];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const candidate of candidates) {
    if (typeof candidate !== 'string') continue;
    const key = normalizeToken(candidate);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    out.push(key);
  }
  return out;
}

/**
 * Look a format's maturity up.
 *
 * @param index The index from {@link buildFormatMaturityIndex}.
 * @param format Any format token: a catalog `sourceFormat`, an import-source key, an export target
 *   key or a version key.
 * @returns `stable`, `beta`, or `null` when the format is absent or the server does not name it.
 */
export function maturityForFormat(
  index: FormatMaturityIndex,
  format: string | null | undefined,
): FormatMaturity | null {
  if (!format || !format.trim() || index.size === 0) return null;
  for (const candidate of formatMaturityCandidates(format)) {
    const maturity = index.get(candidate);
    if (maturity) return maturity;
  }
  return null;
}

/**
 * Whether a format is beta. Only a server-declared `beta` counts: an unknown format is not badged.
 *
 * @param index The maturity index.
 * @param format Any format token.
 * @returns `true` only when the server says the format is beta.
 */
export function isBetaFormat(index: FormatMaturityIndex, format: string | null | undefined): boolean {
  return maturityForFormat(index, format) === 'beta';
}

/**
 * Apply the format pickers' **Stable formats only** filter.
 *
 * With the filter off the list is returned as is. With it on, beta options are dropped; options
 * whose maturity is unknown are kept, because hiding a format the server has not labelled would
 * be a claim the UI cannot back.
 *
 * @param items The picker's options.
 * @param formatOf Reads the format token of an option.
 * @param index The maturity index.
 * @param stableOnly Whether the filter is on.
 * @returns The options to show.
 */
export function filterStableFormats<T>(
  items: ReadonlyArray<T>,
  formatOf: (item: T) => string | null | undefined,
  index: FormatMaturityIndex,
  stableOnly: boolean,
): T[] {
  if (!stableOnly) return [...items];
  return items.filter((item) => !isBetaFormat(index, formatOf(item)));
}
