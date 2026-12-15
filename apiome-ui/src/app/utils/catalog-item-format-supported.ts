/**
 * Whether Apiome still supports a catalog item's source format (#8015, #8016).
 *
 * Apiome narrowed to APIs only and removed the mainframe record-layout formats (COBOL copybook,
 * PL/I structures, IMS DBD/PSB, Natural/ADABAS DDM, VSAM IDCAMS and CICS BMS) and the
 * data-platform formats (Kafka Connect, dbt, ODCS, Apache Iceberg, Apache Arrow and SQL DDL). An item imported
 * in one of those formats before the removal is still listed and still opens, but read-only:
 * Apiome no longer imports, converts, exports, lints or refreshes it, and only its original
 * source can still be viewed and downloaded.
 *
 * apiome-rest decides which formats are supported and says so per item, as the boolean
 * `formatSupported` on every catalog item in the list and detail responses. This module is the
 * one place the UI reads that flag, so the catalog list, the card menu and the detail page agree.
 */

/** Anything carrying the REST `formatSupported` flag — a list row or the detail payload. */
export interface CatalogFormatSupportFields {
  /**
   * `false` when the item's source format was removed from Apiome; `true` otherwise. A response
   * from a REST build that predates the flag leaves it out, which reads as supported.
   */
  formatSupported?: boolean | null;
}

/** The notice's title, shown on an item whose format was removed. */
export const FORMAT_UNSUPPORTED_TITLE = 'Format no longer supported';

/** The notice's one supporting sentence. */
export const FORMAT_UNSUPPORTED_DESCRIPTION =
  'Apiome no longer imports, converts or exports this format. The item stays read-only, and you can still download its original source.';

/**
 * Whether the item's source format is still supported.
 *
 * Only an explicit `formatSupported: false` marks an item unsupported; a missing or `null` flag
 * (an older REST response, or a row built without it) is treated as supported, so nothing that
 * worked before the flag existed loses its actions.
 *
 * @param item The catalog item (list row or detail payload); `null` / `undefined` reads as supported.
 * @returns `false` only when REST reported the format as removed.
 */
export function isFormatSupported(item: CatalogFormatSupportFields | null | undefined): boolean {
  return item?.formatSupported !== false;
}
