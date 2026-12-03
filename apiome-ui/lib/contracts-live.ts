/**
 * Live runs of a contract (SCT-8.4, #7421): the model behind **Run live…** on a contract's page and
 * the live facts on a run.
 *
 * A live run sends each case's stored request to a **verification target** and checks the answer
 * against the version and against the response the case stores. This module reads the targets the
 * dialog offers, says why one cannot be picked, checks the BFF's `live` body, and turns what REST
 * stores about a live run — on the run (`live`) and on each case's entry (`live`) — into what the
 * pages show. Pure: no I/O.
 */

/** The `live` option of `POST …/runs`. */
export interface LiveOption {
  /** The verification target's slug. */
  target: string;
  /** Also send requests that change data. */
  allow_mutating: boolean;
}

/** What a run stores about its `live` option. */
export interface RunLive {
  target: { slug: string; name: string; environment: string; protocol: string; baseUrl: string };
  allowMutating: boolean;
  /** `could-not-connect` when the target did not answer the first request. */
  outcome: 'could-not-connect' | null;
}

/** A verification target, as **Run live…** lists it. */
export interface LiveTarget {
  slug: string;
  name: string;
  baseUrl: string;
  environment: string;
  protocol: string;
  enabled: boolean;
  /** Whether the target's own policy lets a run send requests that change data. */
  allowsMutating: boolean;
}

/** The target protocols a live run can send to. */
export const LIVE_PROTOCOLS: readonly string[] = ['http', 'graphql'];

/** The longest target slug REST takes. */
export const MAX_LIVE_TARGET = 200;

type Json = Record<string, unknown>;
const isObject = (value: unknown): value is Json => typeof value === 'object' && value !== null && !Array.isArray(value);
const text = (value: unknown, fallback = ''): string => (typeof value === 'string' && value ? value : fallback);

/**
 * Read `GET /api/verification-targets` for the dialog.
 *
 * @param body - REST's JSON (`{ targets }`).
 * @returns The targets: the ones a live run can use first, then by name.
 */
export function readLiveTargets(body: unknown): LiveTarget[] {
  const rows = isObject(body) && Array.isArray(body.targets) ? body.targets : [];
  return rows
    .filter(isObject)
    .map((row) => ({
      slug: text(row.slug),
      name: text(row.name, text(row.slug)),
      baseUrl: text(row.base_url),
      environment: text(row.environment),
      protocol: text(row.protocol, 'http'),
      enabled: row.enabled !== false,
      allowsMutating: isObject(row.policy) && row.policy.allow_mutating_methods === true,
    }))
    .filter((target) => target.slug)
    .sort((a, b) => Number(liveTargetBlocker(a) !== null) - Number(liveTargetBlocker(b) !== null) || a.name.localeCompare(b.name));
}

/**
 * Why a live run cannot be sent to a target.
 *
 * @param target - The target.
 * @returns The reason, or `null` when it can.
 */
export function liveTargetBlocker(target: Pick<LiveTarget, 'enabled' | 'protocol'>): string | null {
  if (!target.enabled) return 'This target is turned off.';
  if (!LIVE_PROTOCOLS.includes(target.protocol)) return `Live runs send HTTP and GraphQL cases; this target speaks ${target.protocol}.`;
  return null;
}

/**
 * How a target is listed: `Staging — https://staging.acme.dev`, marked when production or unusable.
 *
 * @param target - The target.
 * @returns The option text.
 */
export function liveTargetLabel(target: LiveTarget): string {
  const environment = target.environment === 'production' ? ' (production)' : target.environment === 'mock' ? ' (mock)' : '';
  const off = !target.enabled ? ' — turned off' : !LIVE_PROTOCOLS.includes(target.protocol) ? ` — ${target.protocol}` : '';
  return `${target.name}${environment} — ${target.baseUrl || target.slug}${off}`;
}

/**
 * Why **Also send requests that change data** cannot be turned on for a target.
 *
 * @param target - The chosen target, or `null` before one is chosen.
 * @returns The reason, or `null` when it can.
 */
export function mutatingBlocker(target: Pick<LiveTarget, 'environment' | 'allowsMutating'> | null): string | null {
  if (!target) return 'Choose a target first.';
  if (target.environment === 'production') return 'Requests that change data are never sent to a production target.';
  if (!target.allowsMutating) return 'This target’s policy does not allow requests that change data.';
  return null;
}

/**
 * The command that starts the same live run.
 *
 * @param slug - The contract's handle.
 * @param target - The target's slug (`''` before one is chosen).
 * @param allowMutating - Whether requests that change data are sent too.
 * @returns The `apiome` command.
 */
export function liveCommand(slug: string, target: string, allowMutating: boolean): string {
  return `apiome contract test --contract ${slug} --live ${target || '<target>'}${allowMutating ? ' --allow-mutating' : ''}`;
}

/** A checked value, or why it is refused. */
type Picked<T> = { ok: true; value: T } | { ok: false; error: string };

/**
 * Check the `live` field of `POST /api/contracts/{slug}/runs`.
 *
 * @param raw - The parsed field (`{ target, allow_mutating? }`).
 * @returns The option to send to REST, or why it is refused.
 */
export function pickLive(raw: unknown): Picked<LiveOption> {
  if (!isObject(raw)) return { ok: false, error: 'live must be an object naming a target.' };
  const extra = Object.keys(raw).find((key) => key !== 'target' && key !== 'allow_mutating');
  if (extra) return { ok: false, error: `${extra} is not a field of live.` };
  if (typeof raw.target !== 'string' || !raw.target.trim() || raw.target.length > MAX_LIVE_TARGET) {
    return { ok: false, error: `live.target must name a verification target (at most ${MAX_LIVE_TARGET} characters).` };
  }
  if (raw.allow_mutating !== undefined && typeof raw.allow_mutating !== 'boolean') {
    return { ok: false, error: 'live.allow_mutating must be true or false.' };
  }
  return { ok: true, value: { target: raw.target.trim(), allow_mutating: raw.allow_mutating === true } };
}

/**
 * Read a run's `live` field.
 *
 * @param value - REST's `run.live`.
 * @returns What the run stores, or `null` for a run that checked the stored cases.
 */
export function readRunLive(value: unknown): RunLive | null {
  if (!isObject(value) || !isObject(value.target) || !text(value.target.slug)) return null;
  const target = value.target;
  return {
    target: {
      slug: text(target.slug),
      name: text(target.name, text(target.slug)),
      environment: text(target.environment),
      protocol: text(target.protocol, 'http'),
      baseUrl: text(target.base_url),
    },
    allowMutating: value.allow_mutating === true,
    outcome: value.outcome === 'could-not-connect' ? 'could-not-connect' : null,
  };
}

/**
 * The mark a live run carries in a list of runs: `Live · Staging`.
 *
 * @param run - A run as REST sends it.
 * @returns The mark, or `null` for a run that checked the stored cases.
 */
export function runLiveMark(run: { live?: unknown }): string | null {
  const live = readRunLive(run.live);
  return live ? `Live · ${live.target.name || live.target.slug}` : null;
}

/**
 * Whether a run ended because its live target never answered.
 *
 * @param run - A run as REST sends it.
 * @returns True for `live.outcome: could-not-connect` — a run that could not run, not a failed one.
 */
export function couldNotConnect(run: { state?: string; live?: unknown }): boolean {
  return run.state === 'error' && readRunLive(run.live)?.outcome === 'could-not-connect';
}

/**
 * A live run's target, for a facts line or a table cell: `Staging (staging)`.
 *
 * @param live - What the run stores.
 * @returns The text.
 */
export function liveTargetText(live: RunLive): string {
  const { name, slug, environment } = live.target;
  return environment && environment.toLowerCase() !== name.toLowerCase() ? `${name || slug} (${environment})` : name || slug;
}

/** One response of a live case, as the evidence keeps it. */
export interface LiveResponse {
  status: string | null;
  /** The body as text: JSON pretty-printed, text as it is; `null` when there is none or it was left out. */
  body: string | null;
  /** Why there is no body to show, when there was one. */
  note: string | null;
}

/** What a run's entry says about sending one case. */
export interface CaseLive {
  sent: boolean;
  /** `answered`, `no-answer`, `mutating-refused`, `mutating-blocked` or `not-sent`. */
  outcome: string;
  /** How the outcome reads on the page. */
  label: string;
  /** Why the case was not sent or not answered. */
  reason: string | null;
  durationMs: number | null;
  /** The target's answer (an answered case). */
  response: LiveResponse | null;
  /** The response the case stores, or `null` when it stores none. */
  stored: LiveResponse | null;
  /** Why the answer is not in the evidence, when it was left out. */
  omitted: string | null;
}

const OUTCOME_LABELS: Record<string, string> = {
  answered: 'Answered',
  'no-answer': 'No answer',
  'mutating-refused': 'Refused: changes data',
  'mutating-blocked': 'Held back by the target’s policy',
  'not-sent': 'Not sent',
};

/** A size in bytes, short. */
function sizeText(bytes: number): string {
  if (bytes < 1024) return `${bytes} bytes`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MiB`;
}

/** Read one response of a `live` block. */
function readResponse(value: unknown): LiveResponse | null {
  if (!isObject(value)) return null;
  const status = value.status === undefined || value.status === null ? null : String(value.status);
  const body = isObject(value.body) ? value.body : null;
  if (!body) return { status, body: null, note: null };
  if (body.omitted === true) {
    const bytes = typeof body.bytes === 'number' ? body.bytes : 0;
    return { status, body: null, note: `The body (${sizeText(bytes)}) is too large to keep with the run.` };
  }
  if ('json' in body) return { status, body: JSON.stringify(body.json, null, 2), note: null };
  if (typeof body.text === 'string') return { status, body: body.text, note: null };
  if (typeof body.base64 === 'string') return { status, body: null, note: 'The body is not text.' };
  return { status, body: null, note: null };
}

/**
 * Read the `live` block of a run's entry.
 *
 * @param entry - One entry of the run's report (`report.exchanges[n]`).
 * @returns What happened to the case's request, or `null` when the run was not live.
 */
export function readCaseLive(entry: unknown): CaseLive | null {
  if (!isObject(entry) || !isObject(entry.live)) return null;
  const live = entry.live;
  const outcome = text(live.outcome, 'not-sent');
  return {
    sent: live.sent === true,
    outcome,
    label: OUTCOME_LABELS[outcome] ?? outcome,
    reason: text(live.reason) || null,
    durationMs: typeof live.durationMs === 'number' ? live.durationMs : null,
    response: readResponse(live.response),
    stored: readResponse(live.storedResponse),
    omitted: text(live.responseOmitted) || null,
  };
}
