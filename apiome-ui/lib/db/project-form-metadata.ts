/**
 * The part of `apiome.projects.metadata` the Edit project dialog owns (#7838).
 *
 * The column is shared: imports store the document's `x-*` extensions and tag taxonomy there, and
 * apiome-rest reads `domain` from it. A save of the dialog may only touch the keys below.
 */

/** The metadata keys the project form edits (`ProjectOpenApiMetadata`). */
export const FORM_METADATA_KEYS = ['summary', 'termsOfService', 'contact', 'license', 'domainCategory'] as const;

/** What a save of the form changes in the stored metadata. */
export interface FormMetadataChange {
  /** The form's keys to store. */
  set: Record<string, unknown>;
  /** The form's keys to remove: the fields the user cleared. */
  cleared: string[];
}

/**
 * Split the metadata a form sent into what to store and what to remove. Keys the form does not own
 * are dropped, so a caller cannot write them either.
 *
 * @param metadata The form's metadata, without its empty fields; `null` or `undefined` changes nothing.
 * @returns The keys to set and to remove.
 */
export function splitFormMetadata(metadata: Record<string, unknown> | null | undefined): FormMetadataChange {
  const change: FormMetadataChange = { set: {}, cleared: [] };
  if (!metadata) return change;
  for (const key of FORM_METADATA_KEYS) {
    const value = metadata[key];
    if (value === undefined || value === null) change.cleared.push(key);
    else change.set[key] = value;
  }
  return change;
}
