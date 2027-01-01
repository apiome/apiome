/**
 * The admin console's view of an incident (OPS-1.17, #8190).
 *
 * Types for the REST bodies of `GET /v1/admin/incidents` and `PUT /v1/admin/incidents/{id}/lines`,
 * plus the pure helpers the **Incidents** page renders them with.
 *
 * Client-safe: no server imports.
 */

/** An alert rule that fired in an incident. */
export interface IncidentRule {
  id: string;
  /** Its name with the installation's limit in it: `Job waiting over 10 min`. */
  name: string;
}

/** The three lines a person writes on an incident. */
export interface IncidentLines {
  saw: string | null;
  cause: string | null;
  changed: string | null;
}

/** A period off target in which an alert rule fired. Times are ISO 8601. */
export interface Incident extends IncidentLines {
  id: string;
  started_at: string;
  noticed_at: string;
  /** Null while it goes on. */
  ended_at: string | null;
  rules: IncidentRule[];
  /** When one of the lines was last written; null when none ever was. */
  lines_updated_at: string | null;
}

/** `GET /v1/admin/incidents`. */
export interface IncidentList {
  incidents: Incident[];
}

/** The most characters a line may have; apiome-rest refuses a longer one. */
export const MAX_LINE_LENGTH = 200;

/** The lines, in the order of the monitor site's Incidents table, with their labels. */
export const LINE_FIELDS: ReadonlyArray<{ name: keyof IncidentLines; label: string; example: string }> = [
  { name: 'saw', label: 'What people saw', example: 'Exports queued and REST slow' },
  { name: 'cause', label: 'Cause', example: 'Export pool too small for one bulk export' },
  { name: 'changed', label: 'What changed', example: 'Pool raised from 2 to 4' },
];

/**
 * The time between two moments, in words.
 *
 * @param from ISO 8601.
 * @param to ISO 8601.
 * @returns `8 min`, or `1 h 23 min` from an hour on; `—` when either is not a time.
 */
export function minutesBetween(from: string, to: string): string {
  const minutes = Math.round((Date.parse(to) - Date.parse(from)) / 60_000);
  if (!Number.isFinite(minutes)) return '—';
  if (minutes < 60) return `${minutes} min`;
  const rest = minutes % 60;
  return rest === 0 ? `${Math.floor(minutes / 60)} h` : `${Math.floor(minutes / 60)} h ${rest} min`;
}

/**
 * The lines of a form as the API takes them.
 *
 * @param before The incident as it was read.
 * @param draft What the form holds.
 * @returns Only the lines that differ; an emptied one is `''`, which clears it.
 */
export function changedLines(before: IncidentLines, draft: Record<keyof IncidentLines, string>) {
  const changed: Partial<Record<keyof IncidentLines, string>> = {};
  for (const { name } of LINE_FIELDS) {
    const text = draft[name].trim();
    if (text !== (before[name] ?? '')) changed[name] = text;
  }
  return changed;
}
