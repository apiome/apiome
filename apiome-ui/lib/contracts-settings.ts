/**
 * The Contracts **Settings** page — SCT-6.8 (#7410), built to `docs/mockups/contract-testing/settings.html`.
 *
 * What a workspace repeats on every contract, kept once: the strictness and reading mode a new contract
 * and the Check page start with, how long runs are kept, the findings every contract skips, whether an
 * AI agent may start a run, and what the Publish dialog does with failing contracts. The values live in
 * apiome-rest (`GET|PUT /v1/tenants/{t}/contracts/settings`); this module holds the types, the wording,
 * the checks that decide **Save**'s state, and the BFF's check of a saved body. Pure: no network.
 */

import { isObject } from '@lib/contracts-check-payload';

/** The page. */
export const SETTINGS_ROUTE = '/ade/dashboard/contracts/settings';
/** The BFF route of the settings. */
export const SETTINGS_PROXY_PATH = '/api/contracts/settings';

/** The strictness a check reads with. */
export type SettingsProfile = 'strict' | 'balanced' | 'lenient';
/** How responses are read. */
export type SettingsMode = 'provider' | 'consumer';
/** What the Publish dialog does with failing contracts. */
export type GatePolicy = 'off' | 'warn' | 'block';

/** One workspace-wide ignore rule, as the check engine reads it. */
export interface SettingsIgnoreRule {
  code?: string;
  pointer?: string;
  operation?: string;
  reason: string;
  /** The last day the rule ignores (`YYYY-MM-DD`), or none. */
  expires?: string;
}

/** The settings a person edits. */
export interface SettingsDraft {
  default_profile: SettingsProfile;
  default_mode: SettingsMode;
  run_keep_count: number;
  run_keep_days: number;
  ignore: SettingsIgnoreRule[];
  agent_run_start: boolean;
  gate_policy: GatePolicy;
}

/** What REST answers. */
export interface ContractsSettings extends SettingsDraft {
  /** `false` while the workspace has never saved settings (these are the defaults). */
  configured: boolean;
  /** Whether the caller holds `contracts:delete`. */
  can_edit: boolean;
  updated_at: string | null;
}

export const PROFILES: readonly SettingsProfile[] = ['strict', 'balanced', 'lenient'];
export const MODES: readonly SettingsMode[] = ['provider', 'consumer'];
export const GATE_POLICIES: readonly GatePolicy[] = ['off', 'warn', 'block'];

/** The retention bounds REST enforces. */
export const KEEP_COUNT_RANGE = { min: 1, max: 10000 } as const;
export const KEEP_DAYS_RANGE = { min: 1, max: 3650 } as const;
/** The most workspace-wide rules. */
export const MAX_RULES = 100;
/** The longest reason or selector REST reads. */
export const MAX_RULE_TEXT = 500;

/** The words the page uses for each choice (the mockup's). */
export const PROFILE_OPTIONS: ReadonlyArray<{ value: SettingsProfile; label: string; description: string }> = [
  { value: 'strict', label: 'Strict', description: 'Undeclared parameters and fields are errors.' },
  { value: 'balanced', label: 'Balanced', description: 'Undeclared parameters are warnings.' },
  { value: 'lenient', label: 'Lenient', description: 'Only shape and required fields fail.' },
];
export const MODE_OPTIONS: ReadonlyArray<{ value: SettingsMode; label: string; description: string }> = [
  { value: 'provider', label: 'Provider', description: 'The response must satisfy the schema.' },
  {
    value: 'consumer',
    label: 'Consumer',
    description: 'The response lists what you rely on; missing optional fields are fine.',
  },
];
export const GATE_OPTIONS: ReadonlyArray<{ value: GatePolicy; label: string; description: string }> = [
  { value: 'off', label: 'Say nothing', description: 'No Contracts card in Publish.' },
  { value: 'warn', label: 'Warn', description: 'Show the card; publishing is allowed.' },
  { value: 'block', label: 'Block', description: 'Publishing needs a reason, which is audited.' },
];

/** The settings of a workspace that never saved any (REST's defaults). */
export const DEFAULT_SETTINGS: ContractsSettings = {
  default_profile: 'balanced',
  default_mode: 'provider',
  run_keep_count: 200,
  run_keep_days: 180,
  ignore: [],
  agent_run_start: false,
  gate_policy: 'warn',
  configured: false,
  can_edit: false,
  updated_at: null,
};

/** What **Save** says while there is nothing to save. */
export const NO_CHANGES = 'No changes to save.';
/** What **Save** says while a rule has no reason. */
export const RULE_NEEDS_REASON = 'Every ignore rule needs a reason.';
/** The neutral banner a caller without `contracts:delete` sees. */
export const READ_ONLY_NOTE = 'You can view these settings. Ask a workspace admin to change them.';

/** `YYYY-MM-DD` that is a real calendar day. */
function isDay(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(date.getTime()) && date.toISOString().startsWith(value);
}

function isIn<T extends string>(list: readonly T[], value: unknown): value is T {
  return typeof value === 'string' && (list as readonly string[]).includes(value);
}

function isRule(value: unknown): value is SettingsIgnoreRule {
  return isObject(value) && typeof value.reason === 'string';
}

/**
 * Read REST's answer.
 *
 * @param body - The parsed JSON.
 * @returns The settings, or `null` when the body is not them.
 */
export function readSettings(body: unknown): ContractsSettings | null {
  if (!isObject(body)) return null;
  const { default_profile: profile, default_mode: mode, gate_policy: gate } = body;
  if (!isIn(PROFILES, profile) || !isIn(MODES, mode) || !isIn(GATE_POLICIES, gate)) return null;
  if (typeof body.run_keep_count !== 'number' || typeof body.run_keep_days !== 'number') return null;
  if (!Array.isArray(body.ignore) || !body.ignore.every(isRule)) return null;
  return {
    default_profile: profile,
    default_mode: mode,
    run_keep_count: body.run_keep_count,
    run_keep_days: body.run_keep_days,
    ignore: body.ignore.map((rule) => ({ ...rule })),
    agent_run_start: body.agent_run_start === true,
    gate_policy: gate,
    configured: body.configured === true,
    can_edit: body.can_edit === true,
    updated_at: typeof body.updated_at === 'string' ? body.updated_at : null,
  };
}

/**
 * The editable part of the settings.
 *
 * @param settings - As read.
 * @returns A copy to edit.
 */
export function draftOf(settings: ContractsSettings): SettingsDraft {
  return {
    default_profile: settings.default_profile,
    default_mode: settings.default_mode,
    run_keep_count: settings.run_keep_count,
    run_keep_days: settings.run_keep_days,
    ignore: settings.ignore.map((rule) => ({ ...rule })),
    agent_run_start: settings.agent_run_start,
    gate_policy: settings.gate_policy,
  };
}

/** A rule as it is stored: blank fields dropped, text trimmed. */
function tidyRule(rule: SettingsIgnoreRule): SettingsIgnoreRule {
  const out: SettingsIgnoreRule = { reason: rule.reason.trim() };
  for (const key of ['code', 'pointer', 'operation', 'expires'] as const) {
    const value = rule[key]?.trim();
    if (value) out[key] = value;
  }
  return out;
}

/**
 * The draft as it would be saved (rules tidied).
 *
 * @param draft - The edited settings.
 * @returns The body of the save.
 */
export function savedForm(draft: SettingsDraft): SettingsDraft {
  return { ...draft, ignore: draft.ignore.map(tidyRule) };
}

/**
 * Whether the draft differs from what is saved.
 *
 * @param draft - The edited settings.
 * @param saved - The saved settings.
 * @returns `true` when saving would change something.
 */
export function isDirty(draft: SettingsDraft, saved: ContractsSettings): boolean {
  return JSON.stringify(savedForm(draft)) !== JSON.stringify(savedForm(draftOf(saved)));
}

/**
 * What is wrong with one rule, in the words the page shows beside it.
 *
 * @param rule - The rule as edited.
 * @returns The problem, or `null`.
 */
export function ruleProblem(rule: SettingsIgnoreRule): string | null {
  if (!rule.reason.trim()) return RULE_NEEDS_REASON;
  const code = rule.code?.trim();
  const pointer = rule.pointer?.trim();
  const operation = rule.operation?.trim();
  if (!code && !pointer && !operation) return 'Name a code, a pointer or an operation.';
  if (pointer && !pointer.startsWith('/')) return 'A pointer starts with “/”.';
  const expires = rule.expires?.trim();
  if (expires && !isDay(expires)) return 'Write the expiry as YYYY-MM-DD.';
  if ([rule.reason, code, pointer, operation].some((text) => (text ?? '').length > MAX_RULE_TEXT)) {
    return `Keep each field under ${MAX_RULE_TEXT} characters.`;
  }
  return null;
}

/**
 * Why **Save** is disabled, or `null` when it can be pressed. The first problem found wins.
 *
 * @param draft - The edited settings.
 * @param saved - The saved settings.
 * @returns The sentence under Save, or `null`.
 */
export function saveBlocker(draft: SettingsDraft, saved: ContractsSettings): string | null {
  const unreasoned = draft.ignore.find((rule) => !rule.reason.trim());
  if (unreasoned) return RULE_NEEDS_REASON;
  const bad = draft.ignore.map(ruleProblem).find((problem) => problem !== null);
  if (bad) return bad;
  if (!Number.isInteger(draft.run_keep_count) || draft.run_keep_count < KEEP_COUNT_RANGE.min || draft.run_keep_count > KEEP_COUNT_RANGE.max) {
    return `Keep between ${KEEP_COUNT_RANGE.min} and ${KEEP_COUNT_RANGE.max} runs per contract.`;
  }
  if (!Number.isInteger(draft.run_keep_days) || draft.run_keep_days < KEEP_DAYS_RANGE.min || draft.run_keep_days > KEEP_DAYS_RANGE.max) {
    return `Keep runs for between ${KEEP_DAYS_RANGE.min} and ${KEEP_DAYS_RANGE.max} days.`;
  }
  if (draft.ignore.length > MAX_RULES) return `At most ${MAX_RULES} ignore rules.`;
  if (!isDirty(draft, saved)) return NO_CHANGES;
  return null;
}

/**
 * The rule as a sentence: what it skips, and why.
 *
 * @param rule - The rule.
 * @returns E.g. `request.header.undeclared on GET /pets — “added by the gateway” · no expiry`.
 */
export function describeRule(rule: SettingsIgnoreRule): string {
  const parts = [rule.code, rule.operation ? `on ${rule.operation}` : null, rule.pointer ? `at ${rule.pointer}` : null].filter(Boolean);
  return `${parts.join(' ')} — “${rule.reason}” · ${rule.expires ? `expires ${rule.expires}` : 'no expiry'}`;
}

/**
 * The retention line of the Runs page.
 *
 * @param settings - The workspace's settings, or `null` until they are read (the defaults are shown).
 * @returns E.g. `kept for 180 days or the last 200 per contract`.
 */
export function retentionText(settings: Pick<SettingsDraft, 'run_keep_count' | 'run_keep_days'> | null): string {
  const source = settings ?? DEFAULT_SETTINGS;
  return `kept for ${source.run_keep_days} days or the last ${source.run_keep_count} per contract`;
}

/**
 * Check the body of a save before it reaches REST.
 *
 * @param raw - The browser's JSON.
 * @returns The body to send (rules tidied), or why it is refused.
 */
export function pickSettingsBody(raw: unknown): { ok: true; value: SettingsDraft } | { ok: false; error: string } {
  if (!isObject(raw)) return { ok: false, error: 'Send the settings as a JSON object.' };
  const allowed = ['default_profile', 'default_mode', 'run_keep_count', 'run_keep_days', 'ignore', 'agent_run_start', 'gate_policy'];
  const extra = Object.keys(raw).find((key) => !allowed.includes(key));
  if (extra) return { ok: false, error: `${extra} is not a setting.` };
  const missing = allowed.find((key) => raw[key] === undefined);
  if (missing) return { ok: false, error: `${missing} is required.` };
  if (!isIn(PROFILES, raw.default_profile)) return { ok: false, error: `default_profile must be one of ${PROFILES.join(', ')}.` };
  if (!isIn(MODES, raw.default_mode)) return { ok: false, error: `default_mode must be one of ${MODES.join(', ')}.` };
  if (!isIn(GATE_POLICIES, raw.gate_policy)) return { ok: false, error: `gate_policy must be one of ${GATE_POLICIES.join(', ')}.` };
  if (typeof raw.agent_run_start !== 'boolean') return { ok: false, error: 'agent_run_start must be true or false.' };
  if (!Number.isInteger(raw.run_keep_count) || !Number.isInteger(raw.run_keep_days)) {
    return { ok: false, error: 'run_keep_count and run_keep_days must be whole numbers.' };
  }
  if (!Array.isArray(raw.ignore) || raw.ignore.length > MAX_RULES) {
    return { ok: false, error: `ignore must be a list of at most ${MAX_RULES} rules.` };
  }
  const rules: SettingsIgnoreRule[] = [];
  for (const [index, rule] of raw.ignore.entries()) {
    if (!isRule(rule)) return { ok: false, error: `ignore[${index}] needs a reason.` };
    const unknown = Object.keys(rule).find((key) => !['code', 'pointer', 'operation', 'reason', 'expires'].includes(key));
    if (unknown) return { ok: false, error: `ignore[${index}].${unknown} is not part of a rule.` };
    const problem = ruleProblem(rule);
    if (problem) return { ok: false, error: `ignore[${index}]: ${problem}` };
    rules.push(tidyRule(rule));
  }
  return {
    ok: true,
    value: {
      default_profile: raw.default_profile,
      default_mode: raw.default_mode,
      run_keep_count: raw.run_keep_count as number,
      run_keep_days: raw.run_keep_days as number,
      ignore: rules,
      agent_run_start: raw.agent_run_start,
      gate_policy: raw.gate_policy,
    },
  };
}

/**
 * The surfaces of the **The same, from anywhere** block: the REST requests (no `apiome contract`
 * command writes workspace settings; the parity ledger says so).
 *
 * @param draft - The settings the PUT would send, or `null` to show the read only.
 * @returns The REST surface.
 */
export function settingsCommandSurfaces(draft: SettingsDraft | null): { id: string; label: string; text: string }[] {
  const lines = ['GET /v1/tenants/{tenant}/contracts/settings', 'PUT /v1/tenants/{tenant}/contracts/settings'];
  if (draft) lines.push('', JSON.stringify(savedForm(draft), null, 2));
  return [{ id: 'rest', label: 'REST', text: lines.join('\n') }];
}
