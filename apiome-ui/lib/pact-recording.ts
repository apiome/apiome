/**
 * **Keep it current from CI** — standing CI recording and the "pact got looser" policy (PFX-9.6,
 * #7324): the model of the fourth source of **Generate a pact from a mock**, its held-pact review,
 * and the landing's **held for review** status.
 *
 * A consumer's pipeline runs `apiome pact record --publish -- npm test` against the hosted mock on
 * every build. What each recorded pact does next is a setting per mocked version and consumer:
 *
 * * **Publish when** — *The tests pass* (`tests-pass`, default) or *Always*;
 * * **If the pact got looser** — the new pact no longer expects an interaction or field the last one
 *   did: *Publish and tell me* (`publish-notify`, default: publish, and tell the provider's and the
 *   consumer's owners) or *Hold for review* (`hold`: keep it, unpublished, until someone approves —
 *   which publishes exactly that document — or discards it).
 *
 * This module holds what the panel, the dialog and their `/api/pact/from-mock/{recording-settings,
 * held}` proxies decide without a component or a network call: the proxies' input checks, the
 * readers of REST's answers, the sentences, and **The same, from anywhere**. A reader returns
 * `null` for an answer it cannot read; nothing here throws.
 */

import { tenantPath, type PactAction } from './pact-commands';
import {
  MAX_NAME_CHARS,
  RECORD_EXAMPLE_COMMAND,
  isSessionId,
  nameProblem,
  type Checked,
  type ReportPrevious,
} from './pact-from-mock';

/** REST paths below `/v1/tenants/{slug}`. */
export const RECORDING_SETTINGS_PROXY_PATH = 'pact-recording/settings';
export const HELD_PROXY_PATH = 'pact-recording/held';

/** The page, opened on this source (the landing's status links here). */
export const CI_SOURCE_ROUTE = '/ade/dashboard/pacts/from-mock?source=ci';

/** *Publish when*, as REST names the values and as the page words them. */
export const PUBLISH_WHEN = ['tests-pass', 'always'] as const;
export type PublishWhen = (typeof PUBLISH_WHEN)[number];
export const PUBLISH_WHEN_LABEL: Record<PublishWhen, string> = {
  'tests-pass': 'The tests pass',
  always: 'Always',
};

/** *If the pact got looser*, as REST names the values and as the page words them. */
export const IF_LOOSER = ['publish-notify', 'hold'] as const;
export type IfLooser = (typeof IF_LOOSER)[number];
export const IF_LOOSER_LABEL: Record<IfLooser, string> = {
  'publish-notify': 'Publish and tell me',
  hold: 'Hold for review',
};

/** What each choice does, under the selects. */
export const IF_LOOSER_HINT: Record<IfLooser, string> = {
  'publish-notify':
    'A pact that no longer expects something the last one did is published, and the provider’s and the consumer’s owners are told.',
  hold: 'A pact that no longer expects something the last one did waits here, unpublished, until someone approves or discards it.',
};

/** A held pact's statuses, and the list filter's `all`. */
export const HELD_STATUSES = ['held', 'published', 'discarded'] as const;
export type HeldStatus = (typeof HELD_STATUSES)[number];
export const HELD_FILTERS = [...HELD_STATUSES, 'all'] as const;

/** Most held pacts one list reads (REST's ceiling). */
export const MAX_HELD_LIST = 200;
/** Longest discard note REST keeps. */
export const MAX_NOTE_CHARS = 1000;

/** The last run REST kept for the mock and consumer. */
export interface LastRun {
  outcome: 'published' | 'held' | 'skipped';
  reason: string;
  consumerVersion: string;
  branch: string | null;
  interactions: number;
  /** `first`, `unchanged`, `changed` or `looser`. */
  change: string;
  testsPassed: boolean;
  heldId: string | null;
  at: string | null;
}

/** The policy of one mock and consumer. */
export interface RecordingSetting {
  publishWhen: PublishWhen;
  ifLooser: IfLooser;
  /** False while the defaults apply. */
  saved: boolean;
  updatedBy: string | null;
  canEdit: boolean;
  lastRun: LastRun | null;
}

/** What changed since the previous pact (the generator's diff). */
export interface HeldChanges {
  added: string[];
  removed: string[];
  changed: Array<{ interaction: string; fieldsAdded: string[]; fieldsRemoved: string[] }>;
  unchanged: number;
  looser: boolean;
}

/** A pact held for review. */
export interface HeldPact {
  id: string;
  project: string;
  version: string;
  consumer: string;
  provider: string;
  consumerVersion: string;
  branch: string | null;
  tags: string[];
  sha: string;
  interactions: number;
  changes: HeldChanges;
  previousConsumerVersion: string | null;
  status: HeldStatus;
  heldBy: string | null;
  heldAt: string;
  decidedBy: string | null;
  decidedAt: string | null;
  note: string | null;
}

/** A held pact with the document approving publishes. */
export interface HeldPactDetail extends HeldPact {
  pact: Record<string, unknown>;
}

/** The held list and how many wait in the workspace. */
export interface HeldList {
  held: HeldPact[];
  heldCount: number;
}

// --- small readers ---------------------------------------------------------------------------------

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

function textOrNull(value: unknown): string | null {
  return typeof value === 'string' && value ? value : null;
}

function count(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? Math.floor(value) : 0;
}

function texts(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : [];
}

function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? '' : 's'}`;
}

// --- the proxies' input ----------------------------------------------------------------------------

/** The names a setting is read and saved by. */
const SETTING_NAMES = ['project', 'version', 'consumer'] as const;

/**
 * Check the mock and consumer names of a setting.
 *
 * @param get - Reads one name.
 * @returns A sentence refusing them, or `null`.
 */
function namesProblem(get: (key: (typeof SETTING_NAMES)[number]) => unknown): string | null {
  for (const key of ['project', 'version'] as const) {
    const value = get(key);
    if (typeof value !== 'string' || !value || value.length > MAX_NAME_CHARS)
      return `The ${key} must be a name of at most ${MAX_NAME_CHARS} characters.`;
  }
  const consumer = get('consumer');
  return nameProblem(typeof consumer === 'string' ? consumer : '', 'consumer');
}

/**
 * Check the settings read's query: exactly `project`, `version` and `consumer`, once each.
 *
 * @param params - The browser's query string.
 * @returns The REST query, or a 400's sentence naming the parameter.
 */
export function pickSettingsQuery(params: URLSearchParams): Checked<URLSearchParams> {
  const query = new URLSearchParams();
  for (const [key, value] of params.entries()) {
    if (!(SETTING_NAMES as readonly string[]).includes(key))
      return {
        ok: false,
        error: `Unsupported parameter ${key}: this read accepts ${SETTING_NAMES.join(', ')}.`,
      };
    if (query.has(key))
      return { ok: false, error: `The ${key} parameter is given more than once.` };
    query.set(key, value);
  }
  const problem = namesProblem((key) => query.get(key) ?? '');
  return problem ? { ok: false, error: problem } : { ok: true, value: query };
}

/** The body REST saves a setting from. */
export interface SettingBody {
  project: string;
  version: string;
  consumer: string;
  publish_when: PublishWhen;
  if_looser: IfLooser;
}

/**
 * Check a setting to save. An unknown field or value is refused by name, never dropped.
 *
 * @param raw - The browser's body.
 * @returns The REST body, or the sentence that refuses it.
 */
export function pickSettingBody(raw: unknown): Checked<SettingBody> {
  if (!isObject(raw)) return { ok: false, error: 'The body must be a JSON object.' };
  const allowed = [...SETTING_NAMES, 'publish_when', 'if_looser'];
  const unknown = Object.keys(raw).find((key) => !allowed.includes(key));
  if (unknown) return { ok: false, error: `Unsupported field ${unknown}.` };
  const problem = namesProblem((key) => raw[key]);
  if (problem) return { ok: false, error: problem };
  if (!(PUBLISH_WHEN as readonly unknown[]).includes(raw.publish_when))
    return { ok: false, error: `publish_when must be one of ${PUBLISH_WHEN.join(', ')}.` };
  if (!(IF_LOOSER as readonly unknown[]).includes(raw.if_looser))
    return { ok: false, error: `if_looser must be one of ${IF_LOOSER.join(', ')}.` };
  return {
    ok: true,
    value: {
      project: text(raw.project),
      version: text(raw.version),
      consumer: text(raw.consumer),
      publish_when: raw.publish_when as PublishWhen,
      if_looser: raw.if_looser as IfLooser,
    },
  };
}

/**
 * Check the held list's query: `status` (`held`, `published`, `discarded`, `all`) and `limit`.
 *
 * @param params - The browser's query string.
 * @returns The REST query, or a 400's sentence naming the parameter.
 */
export function pickHeldQuery(params: URLSearchParams): Checked<URLSearchParams> {
  const query = new URLSearchParams();
  for (const [key, value] of params.entries()) {
    if (key !== 'status' && key !== 'limit')
      return { ok: false, error: `Unsupported parameter ${key}: this read accepts status, limit.` };
    if (query.has(key))
      return { ok: false, error: `The ${key} parameter is given more than once.` };
    if (key === 'status' && !(HELD_FILTERS as readonly string[]).includes(value))
      return { ok: false, error: `status must be one of ${HELD_FILTERS.join(', ')}.` };
    if (
      key === 'limit' &&
      !(/^\d+$/.test(value) && Number(value) >= 1 && Number(value) <= MAX_HELD_LIST)
    )
      return { ok: false, error: `limit must be a whole number from 1 to ${MAX_HELD_LIST}.` };
    query.set(key, value);
  }
  return { ok: true, value: query };
}

/**
 * Check a discard's body: an optional `note` of at most {@link MAX_NOTE_CHARS} characters.
 *
 * @param raw - The browser's body (`null` when there was none).
 * @returns The REST body, or the sentence that refuses it.
 */
export function pickDiscardBody(raw: unknown): Checked<{ note?: string }> {
  if (raw === null || raw === undefined) return { ok: true, value: {} };
  if (!isObject(raw)) return { ok: false, error: 'The body must be a JSON object.' };
  const unknown = Object.keys(raw).find((key) => key !== 'note');
  if (unknown) return { ok: false, error: `Unsupported field ${unknown}.` };
  if (raw.note === undefined || raw.note === '') return { ok: true, value: {} };
  if (typeof raw.note !== 'string' || raw.note.length > MAX_NOTE_CHARS)
    return { ok: false, error: `note must be text of at most ${MAX_NOTE_CHARS} characters.` };
  return { ok: true, value: { note: raw.note } };
}

/** Whether an address segment can be a held pact's id (a UUID). */
export const isHeldId = isSessionId;

// --- REST's answers --------------------------------------------------------------------------------

/**
 * Read the setting REST answers.
 *
 * @param body - `GET` / `PUT …/pact-recording/settings`.
 * @returns The setting, or `null`.
 */
export function readRecordingSetting(body: unknown): RecordingSetting | null {
  if (!isObject(body)) return null;
  if (!(PUBLISH_WHEN as readonly unknown[]).includes(body.publish_when)) return null;
  if (!(IF_LOOSER as readonly unknown[]).includes(body.if_looser)) return null;
  const run = isObject(body.last_run) ? body.last_run : null;
  const outcome = run?.outcome;
  return {
    publishWhen: body.publish_when as PublishWhen,
    ifLooser: body.if_looser as IfLooser,
    saved: body.saved === true,
    updatedBy: textOrNull(body.updated_by_label),
    canEdit: body.can_edit === true,
    lastRun:
      run && (outcome === 'published' || outcome === 'held' || outcome === 'skipped')
        ? {
            outcome,
            reason: text(run.reason),
            consumerVersion: text(run.consumer_version),
            branch: textOrNull(run.branch),
            interactions: count(run.interactions),
            change: text(run.change) || 'first',
            testsPassed: run.tests_passed !== false,
            heldId: textOrNull(run.held_id),
            at: textOrNull(body.last_run_at),
          }
        : null,
  };
}

function readChanges(raw: unknown): HeldChanges {
  const value = isObject(raw) ? raw : {};
  return {
    added: texts(value.added),
    removed: texts(value.removed),
    changed: (Array.isArray(value.changed) ? value.changed : []).filter(isObject).map((item) => ({
      interaction: text(item.interaction),
      fieldsAdded: texts(item.fields_added),
      fieldsRemoved: texts(item.fields_removed),
    })),
    unchanged: count(value.unchanged),
    looser: value.looser === true,
  };
}

/**
 * Read one held pact.
 *
 * @param raw - A row of `GET …/pact-recording/held`, or the detail.
 * @returns The held pact, or `null`.
 */
export function readHeldPact(raw: unknown): HeldPact | null {
  if (!isObject(raw) || !text(raw.id) || !text(raw.consumer) || !text(raw.provider)) return null;
  const status = raw.status;
  if (!(HELD_STATUSES as readonly unknown[]).includes(status)) return null;
  return {
    id: text(raw.id),
    project: text(raw.project),
    version: text(raw.version),
    consumer: text(raw.consumer),
    provider: text(raw.provider),
    consumerVersion: text(raw.consumer_version),
    branch: textOrNull(raw.branch),
    tags: texts(raw.tags),
    sha: text(raw.sha),
    interactions: count(raw.interaction_count),
    changes: readChanges(raw.changes),
    previousConsumerVersion: textOrNull(raw.previous_consumer_version),
    status: status as HeldStatus,
    heldBy: textOrNull(raw.held_by_label),
    heldAt: text(raw.held_at),
    decidedBy: textOrNull(raw.decided_by_label),
    decidedAt: textOrNull(raw.decided_at),
    note: textOrNull(raw.decision_note),
  };
}

/**
 * Read the held list.
 *
 * @param body - `GET …/pact-recording/held`.
 * @returns The rows it could read and the count waiting, or `null`.
 */
export function readHeldList(body: unknown): HeldList | null {
  if (!isObject(body) || !Array.isArray(body.held)) return null;
  return {
    held: body.held.map(readHeldPact).filter((row): row is HeldPact => row !== null),
    heldCount: count(body.held_count),
  };
}

/**
 * Read one held pact with its document.
 *
 * @param body - `GET …/pact-recording/held/{id}`.
 * @returns The held pact, or `null`.
 */
export function readHeldDetail(body: unknown): HeldPactDetail | null {
  const held = readHeldPact(body);
  if (!held || !isObject(body) || !isObject(body.pact)) return null;
  return { ...held, pact: body.pact };
}

// --- sentences -------------------------------------------------------------------------------------

/** How the *Last run* line words a change since the previous pact. */
const CHANGE_WORD: Record<string, string> = {
  first: 'first pact',
  unchanged: 'unchanged',
  changed: 'changed',
  looser: 'looser',
};

/**
 * The panel's *Last run* line: `Last run: main · 3.4.0+a1c9e02 · 6 interactions · unchanged.`
 *
 * @param run - The last run, or `null`.
 * @returns The line.
 */
export function lastRunLine(run: LastRun | null): string {
  if (!run) return 'No run yet. The first CI run with --publish shows here.';
  const parts = [run.branch, run.consumerVersion, plural(run.interactions, 'interaction')].filter(
    Boolean,
  );
  const change = CHANGE_WORD[run.change] ?? run.change;
  const what =
    run.outcome === 'held'
      ? `${change}, held for review`
      : run.outcome === 'skipped'
        ? 'not published: the tests failed'
        : change;
  return `Last run: ${parts.join(' · ')} · ${what}.`;
}

/**
 * What a held pact no longer expects, one line per interaction or field set.
 *
 * @param changes - The diff.
 * @returns The lines (`No longer needed: GET /a returns 200`, `$.phone on GET /b returns 200`).
 */
export function droppedLines(changes: HeldChanges): string[] {
  const lines = changes.removed.map((label) => `No longer needed: ${label}`);
  for (const item of changes.changed)
    if (item.fieldsRemoved.length)
      lines.push(`No longer expected: ${item.fieldsRemoved.join(', ')} on ${item.interaction}`);
  return lines;
}

/**
 * One line summing a held pact up for its row.
 *
 * @param held - The held pact.
 * @returns E.g. `1 interaction and 2 fields no longer expected since 3.3.0.`
 */
export function heldSummary(held: HeldPact): string {
  const fields = held.changes.changed.reduce((sum, item) => sum + item.fieldsRemoved.length, 0);
  const parts = [
    held.changes.removed.length ? plural(held.changes.removed.length, 'interaction') : '',
    fields ? plural(fields, 'field') : '',
  ].filter(Boolean);
  const since = held.previousConsumerVersion ? ` since ${held.previousConsumerVersion}` : '';
  return `${parts.join(' and ') || 'Something'} no longer expected${since}.`;
}

/**
 * The pipeline line the panel shows: what to add to the consumer's CI.
 *
 * @param input - The mock and the consumer as typed.
 * @returns `apiome pact record --mock billing-api/2.7.0 --consumer "Orders UI" --publish -- npm test`.
 */
export function pipelineLine(input: {
  project: string;
  version: string;
  consumer: string;
}): string {
  const mock = `${input.project.trim() || '<project>'}/${input.version.trim() || '<version>'}`;
  const consumer = input.consumer.trim() || '<consumer>';
  const quoted = /^[A-Za-z0-9._/@-]+$/.test(consumer)
    ? consumer
    : `"${consumer.replace(/(["\\$`])/g, '\\$1')}"`;
  return `apiome pact record --mock ${mock} --consumer ${quoted} --publish -- ${RECORD_EXAMPLE_COMMAND}`;
}

// --- the same, from anywhere -----------------------------------------------------------------------

/** Why saving the policy has no command. */
export const NO_SETTING_COMMAND =
  'No command sets the policy; apiome pact record --publish applies it on every run (the pipeline line on the page).';

/**
 * What the panel does, for **The same, from anywhere**: saving the policy (REST only — every CI run
 * then applies it through `apiome pact record --publish`).
 *
 * @param input - The mock, the consumer and the choices.
 * @returns The action a `CommandBlock` renders.
 */
export function ciCommandAction(input: {
  project: string;
  version: string;
  consumer: string;
  publishWhen: PublishWhen;
  ifLooser: IfLooser;
  tenant?: string;
}): PactAction {
  return {
    verb: null,
    noCommandReason: NO_SETTING_COMMAND,
    rest: {
      method: 'PUT',
      path: tenantPath(input.tenant ?? '', `/${RECORDING_SETTINGS_PROXY_PATH}`),
      body: {
        project: input.project.trim() || '<project>',
        version: input.version.trim() || '<version>',
        consumer: input.consumer.trim() || '<consumer>',
        publish_when: input.publishWhen,
        if_looser: input.ifLooser,
      },
    },
  };
}

// --- the landing -----------------------------------------------------------------------------------

/**
 * The landing's status for pacts held for review, or `null` when none waits.
 *
 * @param list - The held list (its first rows name the pairs).
 * @returns The status the strip draws.
 */
export function heldStatus(list: HeldList | null): {
  label: string;
  title: string;
  body: string;
  href: string;
} | null {
  if (!list || list.heldCount <= 0) return null;
  const n = list.heldCount;
  const first = list.held[0];
  return {
    label: `${n} held for review`,
    title: `${n} recorded ${n === 1 ? 'pact got' : 'pacts got'} looser and ${n === 1 ? 'is' : 'are'} held for review.`,
    body: first
      ? `${first.consumer} → ${first.provider} (${first.consumerVersion}) no longer expects something its last pact did. Approve to publish it as recorded, or discard it.`
      : 'Approve to publish each as recorded, or discard it.',
    href: CI_SOURCE_ROUTE,
  };
}

/**
 * A held pact's diff in the shape the review's change lines read (`changeLines`, `looserNote` in
 * `pact-from-mock`), so the held review words changes exactly as the generation review does.
 *
 * @param held - The held pact.
 * @returns The comparison with the previous pact it was held against.
 */
export function heldPrevious(held: HeldPact): ReportPrevious {
  return {
    compared: true,
    reason: null,
    consumerVersion: held.previousConsumerVersion,
    same: false,
    added: held.changes.added,
    removed: held.changes.removed,
    changed: held.changes.changed,
    unchanged: held.changes.unchanged,
    looser: held.changes.looser,
  };
}
