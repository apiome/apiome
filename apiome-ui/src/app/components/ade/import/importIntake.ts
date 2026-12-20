/**
 * What the import wizard holds between the intake step and Analyze (RCU-54, #7858).
 *
 * The wizard used to keep one buffer per source and analyze the first one that was not empty, so a
 * document fetched on the URL tab was imported in place of the file picked afterwards. There is
 * now one record. It names the source it came from, and the wizard drops it when the source
 * changes, so Analyze can only read the document that is on screen.
 *
 * Everything here is pure; `ImportDialog` owns the state.
 */

import type { FileMetadataPreview } from '../../../utils/openapi-analyzer';
import type { UrlImportSource } from '../../../utils/url-import-record';

/** The one document an intake panel has produced. */
export interface ImportIntake {
  /** The intake that produced it (`file`, `url`, `clipboard`, `llm`, `git`, …). */
  source: string;
  /** The name the analyzer reads it under; its extension is only a hint. */
  filename: string;
  /** The text, or `null` for a picked file, which is read when Analyze runs. */
  content: string | null;
  /** The picked file (`source: 'file'` only), else `null`. */
  file: File | null;
  /** What the panel's preview detected, or `null` when it has not said. */
  metadata: FileMetadataPreview | null;
  /** Where a fetched document came from (`source: 'url'` only); recorded for auto-refresh (RAR-6.1). */
  urlSource: UrlImportSource | null;
}

/**
 * Build the record for a source that hands over text.
 *
 * @param source The intake that produced it.
 * @param content The document's text.
 * @param filename The name to read it under.
 * @param extra The preview metadata and, for a URL, where it was fetched from.
 * @returns The record.
 */
export function textIntake(
  source: string,
  content: string,
  filename: string,
  extra: { metadata?: FileMetadataPreview | null; urlSource?: UrlImportSource | null } = {},
): ImportIntake {
  return {
    source,
    content,
    filename: filename || 'openapi-spec.yaml',
    file: null,
    metadata: extra.metadata ?? null,
    urlSource: extra.urlSource ?? null,
  };
}

/**
 * Build the record for a picked file.
 *
 * @param file The file.
 * @param metadata The preview metadata, once it has been read.
 * @returns The record.
 */
export function fileIntake(file: File, metadata: FileMetadataPreview | null = null): ImportIntake {
  return { source: 'file', content: null, filename: file.name, file, metadata, urlSource: null };
}

/**
 * Whether Analyze may run: the record belongs to the source on screen, holds something, and its
 * format is importable. Pasted text is always offered, because the analyzer gives the better answer.
 *
 * @param intake The record, or `null` when the panel has produced nothing.
 * @param activeSource The source the wizard is showing.
 * @returns `true` when Analyze is offered.
 */
export function isIntakeReady(intake: ImportIntake | null, activeSource: string | null): intake is ImportIntake {
  if (!intake || intake.source !== activeSource) return false;
  if (!intake.file && !intake.content) return false;
  if (intake.source === 'clipboard' || intake.source === 'llm') return true;
  return intake.metadata === null || intake.metadata.formatSupported;
}

/**
 * Whether the source's panel can show this record again after **Back** from Analyze.
 *
 * Panels remount empty. The File intake draws the record itself, and the Clipboard and URL panels
 * are given it to start from. The rest — and a URL fetched with credentials, which are never
 * kept — would leave Analyze enabled for a document nobody can see, so their record is dropped.
 *
 * @param intake The record.
 * @returns `true` when it survives Back.
 */
export function canRestoreIntake(intake: ImportIntake): boolean {
  if (intake.source === 'url') return Boolean(intake.urlSource && !intake.urlSource.authenticated);
  return intake.source === 'file' || intake.source === 'clipboard' || intake.source === 'llm';
}

/** Shown when the server gave no usable reason for refusing to start. */
export const IMPORT_START_FAILED =
  'The import could not be started. Check your connection and that the document is under 25 MB, then try again.';

/**
 * The sentence shown when starting the import throws.
 *
 * A production build replaces a server action's error with a generic notice ("…omitted in
 * production builds…") or "An unexpected response was received from the server" (a 413, a proxy
 * error page). Neither helps the reader, so both give {@link IMPORT_START_FAILED}.
 *
 * @param error What was thrown.
 * @returns The message for the wizard's alert.
 */
export function importStartErrorMessage(error: unknown): string {
  const message = error instanceof Error ? error.message.trim() : '';
  if (!message || /omitted in production|unexpected response/i.test(message)) return IMPORT_START_FAILED;
  return `The import could not be started: ${message}`;
}
