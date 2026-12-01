/**
 * Mock capture sessions as a picker reads them — SCT-3.6 (#7390).
 *
 * A capture session (PFX-9.1) holds the calls one consumer made to the hosted mock. The Pacts area
 * turns a session into a pact; the Contracts area turns one into contract cases. This module is the
 * part both can share without naming each other: where REST lists the sessions of a project, and
 * how one is labelled in a picker.
 */

/** A session as a picker shows it. */
export interface CaptureSessionChoice {
  id: string;
  /** `orders-ui@3.4.0 · 1.0.0 · 42 calls`. */
  label: string;
}

/** Sessions offered in a picker (REST pages them; the newest come first). */
export const CAPTURE_SESSIONS_LIMIT = 50;

/**
 * The REST path, below `/v1/tenants/{slug}/`, of a project's live capture sessions.
 *
 * @param project - The project's handle.
 * @returns The path with its query.
 */
export function captureSessionsPath(project: string): string {
  const query = new URLSearchParams({ project, limit: String(CAPTURE_SESSIONS_LIMIT) });
  return `pact-captures/sessions?${query.toString()}`;
}

/**
 * REST's session list as picker choices.
 *
 * @param body - The answer of the sessions list.
 * @returns One choice per session that has an id; rows of any other shape are left out.
 */
export function captureSessionChoices(body: unknown): CaptureSessionChoice[] {
  const sessions = (body as { sessions?: unknown } | null)?.sessions;
  if (!Array.isArray(sessions)) return [];
  const choices: CaptureSessionChoice[] = [];
  for (const raw of sessions) {
    const row = (raw ?? {}) as Record<string, unknown>;
    if (typeof row.id !== 'string' || !row.id) continue;
    const calls = typeof row.call_count === 'number' ? row.call_count : 0;
    choices.push({
      id: row.id,
      label: `${String(row.consumer ?? 'unknown')}@${String(row.consumer_version ?? '?')} · ${String(row.version ?? '?')} · ${calls} call${calls === 1 ? '' : 's'}`,
    });
  }
  return choices;
}
