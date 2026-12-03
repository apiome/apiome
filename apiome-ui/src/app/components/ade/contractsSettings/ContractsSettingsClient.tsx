'use client';

/**
 * The Contracts settings — `/ade/dashboard/contracts/settings` (SCT-6.8, #7410).
 *
 * Built to `docs/mockups/contract-testing/settings.html`: workspace defaults for checks, contracts,
 * runs and the publish gate, kept once instead of on every contract. **Defaults** (strictness and how
 * responses are read), **Run history** (how many runs per contract and for how many days), **Ignore
 * everywhere** (findings every contract and check skips — each needs a reason), **When a version would
 * break a contract** (off / warn / block) and **Agents** (may an AI agent start a run).
 *
 * States: loading draws skeleton cards; a failed read is one banner with **Try again** and nothing is
 * editable; **Save changes** is disabled with the reason beside it ("No changes to save.", "Every
 * ignore rule needs a reason."); a caller without `contracts:delete` sees every control read-only
 * under a neutral note.
 */

import * as React from 'react';
import { Button, CommandBlock, ErrorBanner, Skeleton } from '@/app/components/ui';
import { Input } from '@/app/components/ui/Input';
import { RadioGroup, RadioGroupItem } from '@/app/components/ui/RadioGroup';
import { Switch } from '@/app/components/ui/Switch';
import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { ContractTestingTabs } from '@/app/components/ade/contractsOverview/ContractTestingTabs';
import { CONTRACTS_CRUMBS } from '@lib/contracts-overview';
import {
  GATE_OPTIONS,
  KEEP_COUNT_RANGE,
  KEEP_DAYS_RANGE,
  MODE_OPTIONS,
  PROFILE_OPTIONS,
  READ_ONLY_NOTE,
  describeRule,
  draftOf,
  ruleProblem,
  saveBlocker,
  settingsCommandSurfaces,
  type ContractsSettings,
  type GatePolicy,
  type SettingsDraft,
  type SettingsIgnoreRule,
  type SettingsMode,
  type SettingsProfile,
} from '@lib/contracts-settings';
import { failed, fetchSettings, saveSettings } from './settingsApi';

/** An empty rule being written. */
const BLANK_RULE: SettingsIgnoreRule = { code: '', operation: '', pointer: '', reason: '', expires: '' };

/** Parse a number field; a blank or half-typed value is `NaN`, which Save refuses. */
function numberOf(text: string): number {
  return text.trim() === '' ? Number.NaN : Number(text);
}

/**
 * The Contracts Settings page.
 *
 * @returns The page.
 */
export function ContractsSettingsClient() {
  const [saved, setSaved] = React.useState<ContractsSettings | null>(null);
  const [draft, setDraft] = React.useState<SettingsDraft | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [message, setMessage] = React.useState<{ tone: 'ok' | 'error'; text: string } | null>(null);
  const [adding, setAdding] = React.useState<SettingsIgnoreRule | null>(null);
  const alive = React.useRef(true);
  React.useEffect(() => {
    // Set on every mount: Strict Mode runs the cleanup once and mounts again.
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const load = React.useCallback(async () => {
    setSaved(null);
    setDraft(null);
    setError(null);
    const answer = await fetchSettings();
    if (!alive.current) return;
    if (failed(answer)) setError(answer.failure);
    else {
      setSaved(answer);
      setDraft(draftOf(answer));
    }
  }, []);
  React.useEffect(() => {
    void load();
  }, [load]);

  const readOnly = !saved?.can_edit;
  const blocker = saved && draft ? saveBlocker(draft, saved) : null;
  const change = (patch: Partial<SettingsDraft>) => {
    setDraft((current) => (current ? { ...current, ...patch } : current));
    setMessage(null);
  };

  const save = async () => {
    if (!draft) return;
    setBusy(true);
    setMessage(null);
    const answer = await saveSettings(draft);
    if (!alive.current) return;
    setBusy(false);
    if (failed(answer)) setMessage({ tone: 'error', text: answer.failure });
    else {
      setSaved(answer);
      setDraft(draftOf(answer));
      setMessage({ tone: 'ok', text: 'Saved.' });
    }
  };

  const addProblem = adding ? ruleProblem(adding) : null;
  const addRule = () => {
    if (!draft || !adding || addProblem) return;
    change({ ignore: [...draft.ignore, adding] });
    setAdding(null);
  };
  const editAdding = (patch: Partial<SettingsIgnoreRule>) => setAdding((current) => ({ ...(current ?? BLANK_RULE), ...patch }));

  return (
    <Page>
      <PageHeader
        title="Contracts settings"
        description="Workspace defaults for checks, contracts, runs and the publish gate."
        breadcrumb={[CONTRACTS_CRUMBS[0], CONTRACTS_CRUMBS[1], { label: 'Settings' }]}
        tabs={<ContractTestingTabs active="settings" />}
        primaryAction={
          saved && !readOnly ? (
            <div className="cts-save">
              <span className="ppx__muted" data-testid="cts-save-note">
                {blocker ?? ''}
              </span>
              <Button onClick={() => void save()} disabled={busy || blocker !== null} title={busy ? 'Saving your changes…' : (blocker ?? undefined)} data-testid="cts-save">
                {busy ? 'Saving…' : 'Save changes'}
              </Button>
            </div>
          ) : undefined
        }
      />
      <PageBody>
        <div className="cts" data-testid="contracts-settings">
          {error ? (
            <ErrorBanner title="The settings could not be read" description={error} onRetry={() => void load()} data-testid="cts-error" />
          ) : null}
          {saved && readOnly ? (
            <div className="cts-note" role="note" data-testid="cts-read-only">
              {READ_ONLY_NOTE}
            </div>
          ) : null}
          {message ? (
            <p className={message.tone === 'ok' ? 'ppx__muted' : 'ppx__error'} role={message.tone === 'ok' ? 'status' : 'alert'} data-testid="cts-message">
              {message.text}
            </p>
          ) : null}

          {!error && !draft ? (
            <div className="cts-skeleton" data-testid="cts-loading" aria-busy="true">
              {[0, 1, 2].map((index) => (
                <Skeleton key={index} className="cts-skeleton__card" />
              ))}
            </div>
          ) : null}

          {draft ? (
            <div className="cts-split">
              <div className="cts-main">
                <section className="ppx__panel" aria-labelledby="cts-defaults" data-testid="cts-defaults">
                  <h2 id="cts-defaults" className="ppx__title">
                    Defaults
                  </h2>
                  <p className="ppx__muted">Used by the Check page and by new contracts. A contract can change its own.</p>
                  <div className="cts-choices">
                    <div>
                      <h3 className="cts-sub" id="cts-profile-label">
                        Strictness
                      </h3>
                      <RadioGroup
                        value={draft.default_profile}
                        onValueChange={(value) => change({ default_profile: value as SettingsProfile })}
                        aria-labelledby="cts-profile-label"
                        data-testid="cts-profile"
                      >
                        {PROFILE_OPTIONS.map((option) => (
                          <RadioGroupItem
                            key={option.value}
                            value={option.value}
                            disabled={readOnly || busy}
                            label={
                              <span>
                                <strong>{option.label}</strong> <span className="ppx__muted">{option.description}</span>
                              </span>
                            }
                          />
                        ))}
                      </RadioGroup>
                    </div>
                    <div>
                      <h3 className="cts-sub" id="cts-mode-label">
                        Read responses as
                      </h3>
                      <RadioGroup
                        value={draft.default_mode}
                        onValueChange={(value) => change({ default_mode: value as SettingsMode })}
                        aria-labelledby="cts-mode-label"
                        data-testid="cts-mode"
                      >
                        {MODE_OPTIONS.map((option) => (
                          <RadioGroupItem
                            key={option.value}
                            value={option.value}
                            disabled={readOnly || busy}
                            label={
                              <span>
                                <strong>{option.label}</strong> <span className="ppx__muted">{option.description}</span>
                              </span>
                            }
                          />
                        ))}
                      </RadioGroup>
                    </div>
                  </div>
                </section>

                <section className="ppx__panel" aria-labelledby="cts-history" data-testid="cts-history">
                  <h2 id="cts-history" className="ppx__title">
                    Run history
                  </h2>
                  <p className="ppx__muted">Older runs are removed. The latest run per version is always kept.</p>
                  <div className="cts-keep">
                    <label className="cts-keep__field">
                      <span>Keep the last</span>
                      <Input
                        type="number"
                        inputMode="numeric"
                        min={KEEP_COUNT_RANGE.min}
                        max={KEEP_COUNT_RANGE.max}
                        value={Number.isNaN(draft.run_keep_count) ? '' : draft.run_keep_count}
                        onChange={(event) => change({ run_keep_count: numberOf(event.target.value) })}
                        disabled={readOnly || busy}
                        aria-label="Runs kept per contract"
                        data-testid="cts-keep-count"
                      />
                      <span>runs per contract</span>
                    </label>
                    <label className="cts-keep__field">
                      <span>And at most</span>
                      <Input
                        type="number"
                        inputMode="numeric"
                        min={KEEP_DAYS_RANGE.min}
                        max={KEEP_DAYS_RANGE.max}
                        value={Number.isNaN(draft.run_keep_days) ? '' : draft.run_keep_days}
                        onChange={(event) => change({ run_keep_days: numberOf(event.target.value) })}
                        disabled={readOnly || busy}
                        aria-label="Days runs are kept"
                        data-testid="cts-keep-days"
                      />
                      <span>days</span>
                    </label>
                  </div>
                </section>

                <section className="ppx__panel" aria-labelledby="cts-ignore" data-testid="cts-ignore">
                  <div className="ppx__panel-head">
                    <h2 id="cts-ignore" className="ppx__title">
                      Ignore everywhere
                    </h2>
                    {!readOnly && !adding ? (
                      <Button size="sm" variant="outline" onClick={() => setAdding({ ...BLANK_RULE })} disabled={busy} title={busy ? 'Wait for the current action to finish' : undefined} data-testid="cts-add-rule">
                        Add a rule
                      </Button>
                    ) : null}
                  </div>
                  <p className="ppx__muted">Findings every contract and check skips. Each needs a reason.</p>
                  {draft.ignore.length === 0 ? (
                    <p className="ppx__muted" data-testid="cts-no-rules">
                      No rules. Every finding counts.
                    </p>
                  ) : (
                    <ul className="cts-rules" data-testid="cts-rules">
                      {draft.ignore.map((rule, index) => (
                        <li key={`${index}-${rule.code ?? ''}-${rule.reason}`} className="cts-rule" data-testid="cts-rule">
                          <span className="ppx__mono">{describeRule(rule)}</span>
                          {!readOnly ? (
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => change({ ignore: draft.ignore.filter((_, at) => at !== index) })}
                              disabled={busy}
                              title={busy ? 'Wait for the current action to finish' : undefined}
                              aria-label={`Remove the rule: ${rule.reason}`}
                              data-testid="cts-remove-rule"
                            >
                              Remove
                            </Button>
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  )}
                  {adding ? (
                    <form
                      className="cts-add"
                      onSubmit={(event) => {
                        event.preventDefault();
                        addRule();
                      }}
                      aria-label="Add an ignore rule"
                      data-testid="cts-add-form"
                    >
                      <label className="cts-add__field">
                        <span>Rule code</span>
                        <Input
                          value={adding.code ?? ''}
                          placeholder="request.header.undeclared"
                          onChange={(event) => editAdding({ code: event.target.value })}
                          data-testid="cts-add-code"
                        />
                      </label>
                      <label className="cts-add__field">
                        <span>Operation</span>
                        <Input
                          value={adding.operation ?? ''}
                          placeholder="GET /pets"
                          onChange={(event) => editAdding({ operation: event.target.value })}
                          data-testid="cts-add-operation"
                        />
                      </label>
                      <label className="cts-add__field">
                        <span>Pointer</span>
                        <Input
                          value={adding.pointer ?? ''}
                          placeholder="/request/headers/*"
                          onChange={(event) => editAdding({ pointer: event.target.value })}
                          data-testid="cts-add-pointer"
                        />
                      </label>
                      <label className="cts-add__field cts-add__field--wide">
                        <span>Reason (required)</span>
                        <Input
                          value={adding.reason}
                          placeholder="Added by the gateway"
                          onChange={(event) => editAdding({ reason: event.target.value })}
                          data-testid="cts-add-reason"
                        />
                      </label>
                      <label className="cts-add__field">
                        <span>Expires</span>
                        <Input
                          value={adding.expires ?? ''}
                          placeholder="YYYY-MM-DD, or leave empty"
                          onChange={(event) => editAdding({ expires: event.target.value })}
                          data-testid="cts-add-expires"
                        />
                      </label>
                      <div className="ppx__actions cts-add__actions">
                        <Button type="submit" size="sm" disabled={addProblem !== null} title={addProblem ?? undefined} data-testid="cts-add-confirm">
                          Add rule
                        </Button>
                        <Button type="button" size="sm" variant="ghost" onClick={() => setAdding(null)} data-testid="cts-add-cancel">
                          Cancel
                        </Button>
                        <span className="ppx__muted" data-testid="cts-add-problem">
                          {addProblem ?? ''}
                        </span>
                      </div>
                    </form>
                  ) : null}
                </section>

                <section className="ppx__panel" aria-labelledby="cts-gate" data-testid="cts-gate">
                  <h2 id="cts-gate" className="ppx__title">
                    When a version would break a contract
                  </h2>
                  <p className="ppx__muted">What the Publish dialog does with failing bound contracts.</p>
                  <RadioGroup
                    value={draft.gate_policy}
                    onValueChange={(value) => change({ gate_policy: value as GatePolicy })}
                    aria-labelledby="cts-gate"
                    data-testid="cts-gate-policy"
                  >
                    {GATE_OPTIONS.map((option) => (
                      <RadioGroupItem
                        key={option.value}
                        value={option.value}
                        disabled={readOnly || busy}
                        label={
                          <span>
                            <strong>{option.label}</strong> <span className="ppx__muted">{option.description}</span>
                          </span>
                        }
                      />
                    ))}
                  </RadioGroup>
                </section>

                <section className="ppx__panel" aria-labelledby="cts-agents" data-testid="cts-agents">
                  <h2 id="cts-agents" className="ppx__title">
                    Agents
                  </h2>
                  <div className="pcx-switch-row">
                    <div>
                      <div className="pcx-switch-row__title" id="cts-agent-label">
                        Agents can start contract runs
                      </div>
                      <div className="ppx__muted" id="cts-agent-hint">
                        Checks and reads are always allowed with the right key. Starting a run is audited.
                      </div>
                    </div>
                    <Switch
                      checked={draft.agent_run_start}
                      onCheckedChange={(value) => change({ agent_run_start: value })}
                      disabled={readOnly || busy}
                      aria-labelledby="cts-agent-label"
                      aria-describedby="cts-agent-hint"
                      data-testid="cts-agent-switch"
                    />
                  </div>
                </section>
              </div>
            </div>
          ) : null}

          <CommandBlock
            title="The same, from anywhere"
            headingLevel={2}
            surfaces={settingsCommandSurfaces(null)}
            unsupported={['No apiome contract command writes workspace settings; use this page or the REST request.']}
            data-testid="cts-commands"
          />
        </div>
      </PageBody>
    </Page>
  );
}

export default ContractsSettingsClient;
