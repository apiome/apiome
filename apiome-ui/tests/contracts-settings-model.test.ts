/**
 * The Contracts settings model — SCT-6.8 (#7410): reading REST's answer, what disables **Save** and in
 * which order, the rules' checks, the BFF's body check and the retention line.
 */

import {
  DEFAULT_SETTINGS,
  NO_CHANGES,
  RULE_NEEDS_REASON,
  describeRule,
  draftOf,
  isDirty,
  pickSettingsBody,
  readSettings,
  retentionText,
  ruleProblem,
  saveBlocker,
  savedForm,
  settingsCommandSurfaces,
  type ContractsSettings,
  type SettingsDraft,
} from '../lib/contracts-settings';

const RULE = { code: 'request.header.undeclared', reason: 'Added by the gateway.' };
const STORED: ContractsSettings = {
  ...DEFAULT_SETTINGS,
  default_profile: 'strict',
  run_keep_count: 50,
  ignore: [RULE],
  configured: true,
  can_edit: true,
  updated_at: '2026-12-01T10:00:00Z',
};

describe('readSettings', () => {
  it('reads REST’s answer and refuses anything else', () => {
    expect(readSettings({ ...STORED })).toEqual(STORED);
    expect(readSettings(null)).toBeNull();
    expect(readSettings({ ...STORED, default_profile: 'loose' })).toBeNull();
    expect(readSettings({ ...STORED, gate_policy: 'ask' })).toBeNull();
    expect(readSettings({ ...STORED, run_keep_days: '30' })).toBeNull();
    expect(readSettings({ ...STORED, ignore: [{ code: 'x' }] })).toBeNull();
  });

  it('treats a missing flag as false', () => {
    const { configured: _c, can_edit: _e, ...rest } = STORED;
    expect(readSettings(rest)).toMatchObject({ configured: false, can_edit: false });
  });
});

describe('Save’s state', () => {
  it('is disabled with “No changes to save.” until something changes', () => {
    expect(saveBlocker(draftOf(STORED), STORED)).toBe(NO_CHANGES);
    expect(saveBlocker({ ...draftOf(STORED), gate_policy: 'block' }, STORED)).toBeNull();
  });

  it('is not changed by whitespace around a rule', () => {
    const draft = draftOf(STORED);
    draft.ignore = [{ ...RULE, reason: `  ${RULE.reason} `, expires: '' }];
    expect(isDirty(draft, STORED)).toBe(false);
  });

  it('says every rule needs a reason, before anything else', () => {
    const draft: SettingsDraft = { ...draftOf(STORED), run_keep_count: 0, ignore: [{ code: 'x', reason: '  ' }] };
    expect(saveBlocker(draft, STORED)).toBe(RULE_NEEDS_REASON);
  });

  it.each([
    [{ run_keep_count: 0 }, 'Keep between 1 and 10000 runs per contract.'],
    [{ run_keep_count: 10001 }, 'Keep between 1 and 10000 runs per contract.'],
    [{ run_keep_count: Number.NaN }, 'Keep between 1 and 10000 runs per contract.'],
    [{ run_keep_count: 1.5 }, 'Keep between 1 and 10000 runs per contract.'],
    [{ run_keep_days: 0 }, 'Keep runs for between 1 and 3650 days.'],
    [{ run_keep_days: 3651 }, 'Keep runs for between 1 and 3650 days.'],
  ])('refuses a retention of %j', (change, sentence) => {
    expect(saveBlocker({ ...draftOf(STORED), ...change }, STORED)).toBe(sentence);
  });
});

describe('ruleProblem', () => {
  it.each([
    [{ reason: '' }, RULE_NEEDS_REASON],
    [{ reason: 'why' }, 'Name a code, a pointer or an operation.'],
    [{ reason: 'why', pointer: 'request' }, 'A pointer starts with “/”.'],
    [{ reason: 'why', code: 'x', expires: 'soon' }, 'Write the expiry as YYYY-MM-DD.'],
    [{ reason: 'why', code: 'x', expires: '2026-02-30' }, 'Write the expiry as YYYY-MM-DD.'],
    [{ reason: 'x'.repeat(501), code: 'x' }, 'Keep each field under 500 characters.'],
  ])('names what is wrong with %j', (rule, sentence) => {
    expect(ruleProblem(rule)).toBe(sentence);
  });

  it('accepts a rule with a selector, a reason and an optional expiry', () => {
    expect(ruleProblem({ ...RULE })).toBeNull();
    expect(ruleProblem({ ...RULE, expires: '2027-01-31' })).toBeNull();
    expect(ruleProblem({ reason: 'why', operation: 'GET /pets' })).toBeNull();
  });

  it('describes a rule in one line', () => {
    expect(describeRule(RULE)).toBe('request.header.undeclared — “Added by the gateway.” · no expiry');
    expect(describeRule({ reason: 'Old', operation: 'GET /pets', pointer: '/request/*', expires: '2027-01-01' })).toBe(
      'on GET /pets at /request/* — “Old” · expires 2027-01-01',
    );
  });
});

describe('pickSettingsBody', () => {
  const body = () => ({ ...draftOf(STORED), ignore: [{ ...RULE, expires: '' }] });

  it('tidies the rules and passes the settings on', () => {
    const picked = pickSettingsBody(body());
    expect(picked).toEqual({ ok: true, value: { ...draftOf(STORED), ignore: [RULE] } });
    expect(savedForm(body() as SettingsDraft).ignore).toEqual([RULE]);
  });

  it.each([
    [null, 'Send the settings as a JSON object.'],
    [{ ...body(), extra: 1 }, 'extra is not a setting.'],
    [{ ...body(), gate_policy: undefined }, 'gate_policy is required.'],
    [{ ...body(), default_profile: 'loose' }, 'default_profile must be one of strict, balanced, lenient.'],
    [{ ...body(), default_mode: 'both' }, 'default_mode must be one of provider, consumer.'],
    [{ ...body(), gate_policy: 'ask' }, 'gate_policy must be one of off, warn, block.'],
    // The switch of the MCP tool that started runs is gone with the tool (#8127).
    [{ ...body(), agent_run_start: false }, 'agent_run_start is not a setting.'],
    [{ ...body(), run_keep_days: 1.5 }, 'run_keep_count and run_keep_days must be whole numbers.'],
    [{ ...body(), ignore: 'none' }, 'ignore must be a list of at most 100 rules.'],
    [{ ...body(), ignore: [{ code: 'x' }] }, 'ignore[0] needs a reason.'],
    [{ ...body(), ignore: [{ reason: 'why', code: 'x', colour: 'red' }] }, 'ignore[0].colour is not part of a rule.'],
    [{ ...body(), ignore: [{ reason: 'why' }] }, 'ignore[0]: Name a code, a pointer or an operation.'],
  ])('refuses %j', (raw, error) => {
    expect(pickSettingsBody(raw)).toEqual({ ok: false, error });
  });
});

describe('the words', () => {
  it('writes the retention line from the settings, defaults while unread', () => {
    expect(retentionText(null)).toBe('kept for 180 days or the last 200 per contract');
    expect(retentionText(STORED)).toBe('kept for 180 days or the last 50 per contract');
  });

  it('offers REST only: no command writes workspace settings', () => {
    const surfaces = settingsCommandSurfaces(null);
    expect(surfaces.map((surface) => surface.id)).toEqual(['rest']);
    expect(surfaces[0].text).toContain('PUT /v1/tenants/{tenant}/contracts/settings');
    expect(settingsCommandSurfaces(draftOf(STORED))[0].text).toContain('"gate_policy": "warn"');
  });
});
