'use client';

/**
 * The **Settings** tab of a contract's page (SCT-6.4, #7406), to
 * `docs/mockups/contract-testing/contract.html`: the contract's name and description, the versions
 * it is checked against, how strictly and how responses are read, its owner team, consumer and
 * labels; its ignore rules, each with a reason and an optional last day; and **Delete contract**.
 *
 * Nothing is saved until **Save changes**, which sends only the settings that differ. A rule whose
 * last day has passed turns amber and says its findings count again. A role that cannot edit sees
 * the same fields read-only.
 */

import * as React from 'react';
import { Plus, Trash2, X } from 'lucide-react';
import { Alert, Button, Input, Textarea } from '@/app/components/ui';
import { POLICY_CHOICES, PROFILES, PROFILE_LABEL, type PolicyChoice } from '@lib/contracts-list';
import {
  EMPTY_RULE,
  MAX_REASON_LENGTH,
  ruleOf,
  ruleProblem,
  ruleText,
  settingsChanges,
  settingsForm,
  settingsProblem,
  today,
  type ContractDetail,
  type RuleDraft,
  type RuleScope,
  type SettingsForm,
} from '@lib/contracts-detail';
import {
  failed,
  fetchConsumers,
  fetchTeams,
  fetchVersions,
  saveSettings,
  type ConsumerChoice,
  type TeamChoice,
  type VersionChoice,
} from './detailApi';

/** Props for {@link SettingsTab}. */
export interface SettingsTabProps {
  contract: ContractDetail;
  /** Whether the viewer may change the settings. */
  canEdit: boolean;
  /** Whether the viewer may delete the contract. */
  canDelete: boolean;
  /** Called with the contract as saved. */
  onSaved: (contract: ContractDetail) => void;
  /** Open the delete confirmation. */
  onDelete: () => void;
}

/**
 * The Settings tab.
 *
 * @param props - The contract, what the viewer may do, and what saving and deleting do.
 * @returns The form, the ignore rules and the delete row.
 */
export function SettingsTab({ contract, canEdit, canDelete, onSaved, onDelete }: SettingsTabProps) {
  const [form, setForm] = React.useState<SettingsForm>(() => settingsForm(contract));
  const [teams, setTeams] = React.useState<TeamChoice[] | null>(null);
  const [consumers, setConsumers] = React.useState<ConsumerChoice[]>([]);
  const [versions, setVersions] = React.useState<VersionChoice[] | null>(null);
  const [draft, setDraft] = React.useState<RuleDraft | null>(null);
  const [saving, setSaving] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [saved, setSaved] = React.useState(false);
  const day = today();

  // The form follows the contract as saved (also after someone else's save was reloaded).
  React.useEffect(() => {
    setForm(settingsForm(contract));
  }, [contract]);

  const projectId = contract.project?.id;
  const projectSlug = contract.project?.slug;
  React.useEffect(() => {
    if (!canEdit) return;
    let live = true;
    void fetchTeams().then((answer) => live && setTeams(failed(answer) ? [] : answer));
    if (projectSlug) void fetchConsumers(projectSlug).then((answer) => live && setConsumers(failed(answer) ? [] : answer));
    if (projectId) void fetchVersions(projectId).then((answer) => live && setVersions(failed(answer) ? [] : answer));
    return () => {
      live = false;
    };
  }, [canEdit, projectId, projectSlug]);

  const edit = (patch: Partial<SettingsForm>) => {
    setForm((current) => ({ ...current, ...patch }));
    setSaved(false);
    setError(null);
  };
  const problem = settingsProblem(form);
  const changes = settingsChanges(contract, form);
  const why = problem ?? (changes === null ? 'No changes to save.' : null);
  const draftWhy = draft ? ruleProblem(draft, day) : null;

  const save = async () => {
    if (why || !changes) return;
    setSaving(true);
    setError(null);
    const answer = await saveSettings(contract.slug, changes);
    setSaving(false);
    if (failed(answer)) {
      setError(answer.failure);
      return;
    }
    setSaved(true);
    onSaved(answer);
  };

  const ownerKnown = (teams ?? []).some((team) => team.id === form.owner);
  const consumerKnown = consumers.some((consumer) => consumer.id === form.consumer);
  const versionKnown = (versions ?? []).some((version) => version.label === form.version);

  return (
    <div className="ctd-settings" data-testid="ctd-settings">
      {!canEdit ? (
        <Alert variant="info" role="note" data-testid="ctd-settings-readonly">
          You can view this contract. Ask a workspace admin to edit it.
        </Alert>
      ) : null}

      <section className="ppub-card" aria-labelledby="ctd-settings-h">
        <h2 className="ppub-card__title" id="ctd-settings-h">
          This contract
        </h2>
        <fieldset className="ctd-fieldset ppub-grid" disabled={!canEdit}>
          <div className="ppub-field">
            <label className="ppub-field__label" htmlFor="ctd-set-name">
              Name
            </label>
            <Input id="ctd-set-name" value={form.name} maxLength={200} onChange={(event) => edit({ name: event.target.value })} data-testid="ctd-set-name" />
            <p className="ppub-hint">
              Handle <span className="ppx__mono">{contract.slug}</span> — a handle never changes.
            </p>
          </div>
          <div className="ppub-field">
            <label className="ppub-field__label" htmlFor="ctd-set-policy">
              Check it against
            </label>
            <select
              id="ctd-set-policy"
              className="ppub-select"
              value={form.policy}
              onChange={(event) => edit({ policy: event.target.value as PolicyChoice })}
              data-testid="ctd-set-policy"
            >
              {POLICY_CHOICES.map((choice) => (
                <option key={choice.id} value={choice.id}>
                  {choice.title}
                </option>
              ))}
            </select>
            {form.policy === 'pinned' ? (
              <select
                className="ppub-select"
                aria-label="Version"
                value={form.version}
                onChange={(event) => edit({ version: event.target.value })}
                data-testid="ctd-set-version"
              >
                <option value="">{versions === null ? 'Loading…' : 'Choose a version'}</option>
                {form.version && !versionKnown ? <option value={form.version}>{form.version}</option> : null}
                {(versions ?? []).map((version) => (
                  <option key={version.id} value={version.label}>
                    {version.published ? version.label : `${version.label} — draft`}
                  </option>
                ))}
              </select>
            ) : (
              <p className="ppub-hint">{POLICY_CHOICES.find((choice) => choice.id === form.policy)?.description}</p>
            )}
          </div>
          <div className="ppub-field">
            <label className="ppub-field__label" htmlFor="ctd-set-profile">
              Strictness
            </label>
            <select id="ctd-set-profile" className="ppub-select" value={form.profile} onChange={(event) => edit({ profile: event.target.value })} data-testid="ctd-set-profile">
              {PROFILES.map((profile) => (
                <option key={profile} value={profile}>
                  {PROFILE_LABEL[profile]}
                </option>
              ))}
            </select>
          </div>
          <div className="ppub-field">
            <label className="ppub-field__label" htmlFor="ctd-set-mode">
              Read responses as
            </label>
            <select id="ctd-set-mode" className="ppub-select" value={form.mode} onChange={(event) => edit({ mode: event.target.value })} data-testid="ctd-set-mode">
              <option value="provider">Provider</option>
              <option value="consumer">Consumer</option>
            </select>
          </div>
          <div className="ppub-field">
            <label className="ppub-field__label" htmlFor="ctd-set-owner">
              Owner team
            </label>
            <select id="ctd-set-owner" className="ppub-select" value={form.owner} onChange={(event) => edit({ owner: event.target.value })} data-testid="ctd-set-owner">
              <option value="">No owner</option>
              {form.owner && !ownerKnown ? <option value={form.owner}>{contract.owner_team?.name ?? contract.owner_team?.slug ?? form.owner}</option> : null}
              {(teams ?? []).map((team) => (
                <option key={team.id} value={team.id}>
                  {team.name}
                </option>
              ))}
            </select>
          </div>
          <div className="ppub-field">
            <label className="ppub-field__label" htmlFor="ctd-set-consumer">
              Consumer
            </label>
            <select
              id="ctd-set-consumer"
              className="ppub-select"
              value={form.consumer}
              onChange={(event) => edit({ consumer: event.target.value })}
              data-testid="ctd-set-consumer"
            >
              <option value="">No consumer</option>
              {form.consumer && !consumerKnown ? <option value={form.consumer}>{contract.consumer?.name ?? contract.consumer?.slug ?? form.consumer}</option> : null}
              {consumers.map((consumer) => (
                <option key={consumer.id} value={consumer.id}>
                  {consumer.name}
                </option>
              ))}
            </select>
            <p className="ppub-hint">The registered consumer of the project whose calls these are.</p>
          </div>
          <div className="ppub-field">
            <label className="ppub-field__label" htmlFor="ctd-set-labels">
              Labels
            </label>
            <Input id="ctd-set-labels" value={form.labels} placeholder="mobile, partner" onChange={(event) => edit({ labels: event.target.value })} data-testid="ctd-set-labels" />
            <p className="ppub-hint">Separate labels with commas.</p>
          </div>
          <div className="ppub-field">
            <label className="ppub-field__label" htmlFor="ctd-set-description">
              Description
            </label>
            <Textarea
              id="ctd-set-description"
              value={form.description}
              maxLength={5000}
              onChange={(event) => edit({ description: event.target.value })}
              data-testid="ctd-set-description"
            />
          </div>
        </fieldset>
      </section>

      <section className="ppub-card" aria-labelledby="ctd-ignore-h" data-testid="ctd-ignore">
        <div className="ppub-card__head">
          <h2 className="ppub-card__title" id="ctd-ignore-h">
            Ignore rules
          </h2>
          {canEdit && !draft ? (
            <Button size="sm" variant="outline" onClick={() => setDraft({ ...EMPTY_RULE })} data-testid="ctd-rule-add">
              <Plus aria-hidden />
              Add a rule
            </Button>
          ) : null}
        </div>
        {form.ignore.length === 0 && !draft ? (
          <p className="ppub-hint" data-testid="ctd-ignore-empty">
            No rules. Every finding counts.
          </p>
        ) : (
          <ul className="ctd-rules">
            {form.ignore.map((rule, index) => {
              const shown = ruleText(rule, day);
              return (
                <li key={index} className={shown.expired ? 'ctd-rule ctd-rule--expired' : 'ctd-rule'} data-testid={`ctd-rule-${index}`}>
                  <span>
                    <span className="ppx__mono">{shown.code}</span> {shown.where} — “{shown.reason}” ·{' '}
                    {shown.expired ? <b>{shown.expiry}</b> : shown.expiry}
                  </span>
                  {canEdit ? (
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={`Remove the rule for ${shown.code} ${shown.where}`}
                      onClick={() => edit({ ignore: form.ignore.filter((_, at) => at !== index) })}
                      data-testid={`ctd-rule-remove-${index}`}
                    >
                      <X aria-hidden />
                    </Button>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
        {draft ? (
          <RuleForm
            draft={draft}
            why={draftWhy}
            onChange={setDraft}
            onCancel={() => setDraft(null)}
            onAdd={() => {
              if (draftWhy) return;
              edit({ ignore: [...form.ignore, ruleOf(draft)] });
              setDraft(null);
            }}
          />
        ) : null}
        <p className="ppub-hint">Every rule needs a reason. Ignored findings stay in reports, marked “ignored”.</p>
      </section>

      {canDelete ? (
        <section className="ppub-card ctd-danger" aria-label="Delete">
          <div>
            <p className="ctd-danger__title">Delete this contract</p>
            <p className="ppub-hint">It stops running. Cases, revisions and runs are kept until you restore it.</p>
          </div>
          <Button variant="danger" size="sm" onClick={onDelete} data-testid="ctd-settings-delete">
            <Trash2 aria-hidden />
            Delete contract
          </Button>
        </section>
      ) : null}

      {error ? (
        <Alert variant="warn" role="alert" data-testid="ctd-settings-error">
          {error}
        </Alert>
      ) : null}

      {canEdit ? (
        <div className="ctd-save">
          <span className="ctk-why" id="ctd-settings-why" role="status" data-testid="ctd-settings-why">
            {saved && changes === null ? 'Saved.' : why}
          </span>
          <Button
            disabled={why !== null || saving}
            title={why ?? undefined}
            aria-describedby="ctd-settings-why"
            onClick={() => void save()}
            data-testid="ctd-settings-save"
          >
            {saving ? 'Saving…' : 'Save changes'}
          </Button>
        </div>
      ) : null}
    </div>
  );
}

/** How each scope of a new rule reads. */
const SCOPE_LABEL: Record<RuleScope, string> = {
  everywhere: 'Everywhere',
  operation: 'In one operation',
  pointer: 'At one place',
};

/**
 * The **Add a rule** form.
 *
 * @param props - The rule as typed, why it cannot be added yet, and what the buttons do.
 * @returns The form.
 */
function RuleForm({
  draft,
  why,
  onChange,
  onCancel,
  onAdd,
}: {
  draft: RuleDraft;
  why: string | null;
  onChange: (draft: RuleDraft) => void;
  onCancel: () => void;
  onAdd: () => void;
}) {
  return (
    <div className="ctd-rule-form" role="group" aria-label="New ignore rule" data-testid="ctd-rule-form">
      <div className="ppub-grid">
        <div className="ppub-field">
          <label className="ppub-field__label" htmlFor="ctd-rule-code">
            Rule code
          </label>
          <Input
            id="ctd-rule-code"
            className="ctk-mono"
            value={draft.code}
            placeholder="response.header.undeclared"
            spellCheck={false}
            onChange={(event) => onChange({ ...draft, code: event.target.value })}
            data-testid="ctd-rule-code"
          />
          <p className="ppub-hint">The code a finding shows. Leave it empty to ignore every finding of an operation or a place.</p>
        </div>
        <div className="ppub-field">
          <label className="ppub-field__label" htmlFor="ctd-rule-scope">
            Where
          </label>
          <select
            id="ctd-rule-scope"
            className="ppub-select"
            value={draft.scope}
            onChange={(event) => onChange({ ...draft, scope: event.target.value as RuleScope, where: '' })}
            data-testid="ctd-rule-scope"
          >
            {(Object.keys(SCOPE_LABEL) as RuleScope[]).map((scope) => (
              <option key={scope} value={scope}>
                {SCOPE_LABEL[scope]}
              </option>
            ))}
          </select>
          {draft.scope !== 'everywhere' ? (
            <Input
              className="ctk-mono"
              aria-label={draft.scope === 'operation' ? 'Operation' : 'Place'}
              value={draft.where}
              placeholder={draft.scope === 'operation' ? 'GET /payments/{paymentId}' : '/response/headers/*'}
              spellCheck={false}
              onChange={(event) => onChange({ ...draft, where: event.target.value })}
              data-testid="ctd-rule-where"
            />
          ) : null}
        </div>
        <div className="ppub-field">
          <label className="ppub-field__label" htmlFor="ctd-rule-reason">
            Reason
          </label>
          <Input
            id="ctd-rule-reason"
            value={draft.reason}
            maxLength={MAX_REASON_LENGTH}
            placeholder="CDN adds X-Cache"
            onChange={(event) => onChange({ ...draft, reason: event.target.value })}
            data-testid="ctd-rule-reason"
          />
        </div>
        <div className="ppub-field">
          <label className="ppub-field__label" htmlFor="ctd-rule-expires">
            Last day
          </label>
          <Input
            id="ctd-rule-expires"
            type="date"
            value={draft.expires}
            onChange={(event) => onChange({ ...draft, expires: event.target.value })}
            data-testid="ctd-rule-expires"
          />
          <p className="ppub-hint">After this day the rule stops ignoring. Leave it empty for a rule that never expires.</p>
        </div>
      </div>
      <div className="ctd-save">
        {why ? (
          <span className="ctk-why" id="ctd-rule-why" data-testid="ctd-rule-why">
            {why}
          </span>
        ) : null}
        <Button size="sm" variant="outline" onClick={onCancel}>
          Cancel
        </Button>
        <Button size="sm" disabled={why !== null} title={why ?? undefined} aria-describedby={why ? 'ctd-rule-why' : undefined} onClick={onAdd} data-testid="ctd-rule-save">
          Add rule
        </Button>
      </div>
    </div>
  );
}

export default SettingsTab;
