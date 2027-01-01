'use client';

/**
 * **Incidents** in the admin console (`/admin/dashboard/incidents`, OPS-1.17, #8190).
 *
 * Lists the periods an alert rule fired in, newest first: when each started, how long until it was
 * noticed and until things were back to normal, and the rules. **Write the lines** opens three
 * fields on one incident: what people saw, the cause, and what changed.
 *
 * The incidents themselves come from the metrics history and cannot be changed. The monitor site
 * shows the lines and cannot write them, so this page is the only place they are written. Every call
 * goes through the super-admin proxy (`/api/admin/incidents`).
 */
import { useCallback, useEffect, useId, useState } from 'react';
import { AlertTriangle, Loader2, PencilLine, RefreshCw } from 'lucide-react';
import { extractRestErrorMessage } from '@lib/auth/admin-provider-config';
import { formatWhen } from '@lib/admin-document-store';
import {
  changedLines,
  LINE_FIELDS,
  MAX_LINE_LENGTH,
  minutesBetween,
  type Incident,
  type IncidentLines,
  type IncidentList,
} from '@lib/admin-incidents';
import {
  INPUT_CLASSES,
  NEUTRAL_CHIP_CLASSES,
  PRIMARY_BUTTON_CLASSES,
  SECONDARY_BUTTON_CLASSES,
} from '../settings/settingsStyles';

/** Proxy route the page reads from; an incident's lines are written under it. */
const INCIDENTS_URL = '/api/admin/incidents';
/** Shown when the proxy rejects the admin session. */
const SESSION_EXPIRED = 'Your admin session has expired. Sign out and back in.';

/** Shared classes for the page's cards. */
const CARD_CLASSES =
  'rounded-lg border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900';
/** Chip of an incident that is still going on. */
const OPEN_CHIP_CLASSES =
  'inline-flex items-center rounded-full border border-rose-200 bg-rose-50 px-2 py-0.5 text-2xs font-medium text-rose-700 dark:border-rose-900/60 dark:bg-rose-950/40 dark:text-rose-300';
/** Red notice, for a failure. */
const ERROR_CLASSES =
  'flex items-start gap-3 rounded-lg border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800 dark:border-rose-900/60 dark:bg-rose-950/40 dark:text-rose-300';
/** A label in a definition list. */
const TERM_CLASSES = 'text-sm text-slate-500 dark:text-slate-400';
/** A value in a definition list. */
const VALUE_CLASSES = 'break-words text-sm text-slate-900 dark:text-slate-100';

/**
 * Call the proxy.
 *
 * @param url The proxy route.
 * @param init The request, for a write.
 * @param fallback The message when the answer names none.
 * @returns `{ body }` on success, `{ error }` with the message to show otherwise.
 */
async function call<T>(
  url: string,
  init: RequestInit | undefined,
  fallback: string,
): Promise<{ body: T } | { error: string }> {
  try {
    const response = await fetch(url, { cache: 'no-store', ...init });
    const body: unknown = await response.json().catch(() => null);
    if (response.ok) return { body: body as T };
    if (response.status === 401 || response.status === 403) return { error: SESSION_EXPIRED };
    return { error: extractRestErrorMessage(body, fallback) };
  } catch {
    return { error: `${fallback.replace(/\.$/, '')}: the server could not be reached.` };
  }
}

/** The page: the list, and one incident's form at a time. */
export default function IncidentsClient() {
  const [incidents, setIncidents] = useState<Incident[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    const result = await call<IncidentList>(INCIDENTS_URL, undefined, 'Could not load the incidents.');
    if ('error' in result) setError(result.error);
    else setIncidents(result.body.incidents ?? []);
    setLoading(false);
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the first load
    void load();
  }, [load]);

  const saved = useCallback((incident: Incident) => {
    setIncidents((all) => (all ?? []).map((one) => (one.id === incident.id ? incident : one)));
    setEditing(null);
  }, []);

  return (
    <>
      <header className="shrink-0 border-b border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-start justify-between gap-4 px-6 py-4">
          <div className="min-w-0">
            <h2 className="text-2xl font-bold text-gray-900 dark:text-white">Incidents</h2>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
              Times an alert rule fired. Write what people saw, the cause and what changed: the monitor site shows
              it.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void load()}
            disabled={loading}
            title={loading ? 'Wait for the incidents to load' : undefined}
            className={SECONDARY_BUTTON_CLASSES}
          >
            {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
            Refresh
          </button>
        </div>
      </header>

      <main className="min-h-0 flex-1 overflow-y-auto bg-slate-50 p-6 dark:bg-slate-950" data-testid="incidents-page">
        <div className="mx-auto flex max-w-3xl flex-col gap-4">
          {loading && incidents === null && (
            <div className="flex items-center gap-2 py-10 text-sm text-slate-500 dark:text-slate-400">
              <Loader2 className="h-4 w-4 animate-spin" /> Loading the incidents…
            </div>
          )}

          {error && (
            <div role="alert" className={ERROR_CLASSES}>
              <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0" />
              <p>{error}</p>
            </div>
          )}

          {incidents?.length === 0 && !error && (
            <p className="py-10 text-center text-sm text-slate-600 dark:text-slate-400" data-testid="incidents-empty">
              No incident has been recorded. One appears here when an alert rule fires.
            </p>
          )}

          {incidents?.map((incident) => (
            <IncidentCard
              key={incident.id}
              incident={incident}
              editing={editing === incident.id}
              onEdit={() => setEditing(incident.id)}
              onCancel={() => setEditing(null)}
              onSaved={saved}
            />
          ))}
        </div>
      </main>
    </>
  );
}

/** One incident: its times, its rules, and its lines or the form that writes them. */
function IncidentCard({
  incident,
  editing,
  onEdit,
  onCancel,
  onSaved,
}: {
  incident: Incident;
  editing: boolean;
  onEdit: () => void;
  onCancel: () => void;
  onSaved: (incident: Incident) => void;
}) {
  const headingId = useId();
  const written = LINE_FIELDS.some(({ name }) => incident[name]);
  return (
    <section aria-labelledby={headingId} className={CARD_CLASSES} data-testid="incident">
      <div className="flex flex-wrap items-center gap-2">
        <h3 id={headingId} className="text-base font-semibold text-slate-900 dark:text-slate-100">
          {formatWhen(incident.started_at)}
        </h3>
        {incident.ended_at === null && <span className={OPEN_CHIP_CLASSES}>Going on</span>}
        {incident.rules.map((rule) => (
          <span key={rule.id} className={NEUTRAL_CHIP_CLASSES}>
            {rule.name}
          </span>
        ))}
      </div>
      <p className="mt-2 text-sm text-slate-600 dark:text-slate-400">
        Noticed after {minutesBetween(incident.started_at, incident.noticed_at)}.{' '}
        {incident.ended_at === null
          ? 'Not back to normal yet.'
          : `Back to normal after ${minutesBetween(incident.started_at, incident.ended_at)}.`}
      </p>

      {editing ? (
        <LinesForm incident={incident} onCancel={onCancel} onSaved={onSaved} />
      ) : (
        <>
          {written && (
            <dl className="mt-3 grid grid-cols-1 gap-x-6 gap-y-2 sm:grid-cols-[10rem_1fr]">
              {LINE_FIELDS.map(({ name, label }) => (
                <div key={name} className="contents">
                  <dt className={TERM_CLASSES}>{label}</dt>
                  <dd className={VALUE_CLASSES}>{incident[name] ?? '—'}</dd>
                </div>
              ))}
            </dl>
          )}
          <div className="mt-3 flex flex-wrap items-center gap-3">
            <button type="button" onClick={onEdit} className={SECONDARY_BUTTON_CLASSES} aria-describedby={headingId}>
              <PencilLine className="h-3.5 w-3.5" />
              {written ? 'Change the lines' : 'Write the lines'}
            </button>
            {incident.lines_updated_at && (
              <span className="text-xs text-slate-500 dark:text-slate-400">
                Written {formatWhen(incident.lines_updated_at)}
              </span>
            )}
          </div>
        </>
      )}
    </section>
  );
}

/** The three fields of one incident. Only the lines that were changed are sent. */
function LinesForm({
  incident,
  onCancel,
  onSaved,
}: {
  incident: Incident;
  onCancel: () => void;
  onSaved: (incident: Incident) => void;
}) {
  const formId = useId();
  const [draft, setDraft] = useState<Record<keyof IncidentLines, string>>({
    saw: incident.saw ?? '',
    cause: incident.cause ?? '',
    changed: incident.changed ?? '',
  });
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const lines = changedLines(incident, draft);
  const unchanged = Object.keys(lines).length === 0;

  const save = async () => {
    setSaving(true);
    setError(null);
    const result = await call<Incident>(
      `${INCIDENTS_URL}/${encodeURIComponent(incident.id)}/lines`,
      { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(lines) },
      'Could not save the lines.',
    );
    setSaving(false);
    if ('error' in result) setError(result.error);
    else onSaved(result.body);
  };

  return (
    <form
      className="mt-4 flex flex-col gap-3"
      onSubmit={(event) => {
        event.preventDefault();
        void save();
      }}
    >
      {LINE_FIELDS.map(({ name, label, example }) => (
        <div key={name} className="flex flex-col gap-1">
          <label htmlFor={`${formId}-${name}`} className="text-sm font-medium text-slate-700 dark:text-slate-200">
            {label}
          </label>
          <input
            id={`${formId}-${name}`}
            type="text"
            value={draft[name]}
            maxLength={MAX_LINE_LENGTH}
            placeholder={example}
            disabled={saving}
            onChange={(event) => setDraft((all) => ({ ...all, [name]: event.target.value }))}
            className={INPUT_CLASSES}
          />
        </div>
      ))}
      {error && (
        <p role="alert" className="text-sm text-rose-700 dark:text-rose-400">
          {error}
        </p>
      )}
      <div className="flex items-center gap-2">
        <button
          type="submit"
          disabled={saving || unchanged}
          title={saving ? 'Wait for the lines to be saved' : unchanged ? 'Change a line first' : undefined}
          className={PRIMARY_BUTTON_CLASSES}
        >
          {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          Save
        </button>
        <button
          type="button"
          onClick={onCancel}
          disabled={saving}
          title={saving ? 'Wait for the lines to be saved' : undefined}
          className={SECONDARY_BUTTON_CLASSES}
        >
          Cancel
        </button>
      </div>
    </form>
  );
}
