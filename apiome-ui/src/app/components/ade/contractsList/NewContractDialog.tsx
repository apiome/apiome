'use client';

/**
 * **New contract** (SCT-6.3, #7405) — the list's dialog, deep-linkable at
 * `/ade/dashboard/contracts/contracts/new` (`?project=` picks the project, as the Check page's save
 * dialog sends it).
 *
 * Built to `docs/mockups/contract-testing/contracts.html`: name (the handle follows it until it is
 * changed), project, the version policy as three sentences (*the version I pick* opens the project's
 * versions, drafts included), strictness, reading, owner team and an optional consumer of the
 * project; then the first cases — none (add them from the Check page), pasted (raw HTTP, curl,
 * exchange JSON or a HAR, read with the Check page's reader), uploaded (every entry of a HAR or of
 * exchange files), or reviewed after the contract exists: the spec's examples, a HAR, or calls the
 * mock recorded ({@link import('../contracts/ContractFromSourceDialog')}). **Create contract** stays
 * disabled with the reason beside it until the form can be sent; REST's refusal shows in the dialog.
 */

import * as React from 'react';
import { FileUp, Plus } from 'lucide-react';
import {
  Alert,
  Button,
  CommandBlock,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Input,
  Textarea,
} from '@/app/components/ui';
import { count, readPaste, readUpload, type UploadedFile } from '@lib/contracts-check-payload';
import {
  FIRST_CASES,
  MAX_NAME_LENGTH,
  POLICY_CHOICES,
  PROFILES,
  PROFILE_LABEL,
  emptyNewContract,
  newContractBody,
  newContractProblem,
  pushFileCommand,
  slugify,
  type CreatedContract,
  type FirstCases,
  type NewContractForm,
} from '@lib/contracts-list';
import {
  createContract,
  failed,
  fetchConsumers,
  fetchProjects,
  fetchVersions,
  type ConsumerChoice,
  type ProjectChoice,
  type TeamChoice,
  type VersionChoice,
} from './listApi';
import { failed as settingsFailed, fetchSettings } from '../contractsSettings/settingsApi';

/** What the dialog hands back once the contract exists. */
export interface NewContractResult {
  created: CreatedContract;
  /** The project's handle (the review dialog offers its capture sessions). */
  project: string;
  /** A review source to open next, or `null`. */
  review: 'examples' | 'har' | 'capture' | null;
}

/**
 * One choice of a radio group drawn as a card: the sentence, and what it means.
 *
 * @param props - The group's name, the choice, whether it is chosen, and what choosing does.
 * @returns The card.
 */
function Choice({
  name,
  value,
  title,
  description,
  checked,
  onChoose,
  children,
}: {
  name: string;
  value: string;
  title: string;
  description: string;
  checked: boolean;
  onChoose: (value: string) => void;
  children?: React.ReactNode;
}) {
  return (
    <label className={checked ? 'ctc-opt ctc-opt--on' : 'ctc-opt'} data-testid={`ctc-${name}-${value}`}>
      <input type="radio" name={name} value={value} checked={checked} onChange={() => onChoose(value)} />
      <span className="ctc-opt__text">
        <span className="ctc-opt__title">{title}</span>
        <span className="ctc-opt__desc">{description}</span>
        {children}
      </span>
    </label>
  );
}

/**
 * The **New contract** dialog.
 *
 * @param props - Whether it is open, the project to start on, the teams (`null` while loading, a
 *   string when they cannot be read), how to close, and what to do with the created contract.
 * @returns The dialog.
 */
export function NewContractDialog({
  open,
  initialProject,
  teams,
  onClose,
  onCreated,
}: {
  open: boolean;
  initialProject: string;
  teams: TeamChoice[] | string | null;
  onClose: () => void;
  onCreated: (result: NewContractResult) => void;
}) {
  const [form, setForm] = React.useState<NewContractForm>(() => emptyNewContract(initialProject));
  const [projects, setProjects] = React.useState<ProjectChoice[] | string | null>(null);
  const [versions, setVersions] = React.useState<VersionChoice[] | string | null>(null);
  const [consumers, setConsumers] = React.useState<ConsumerChoice[] | string | null>(null);
  const [editingSlug, setEditingSlug] = React.useState(false);
  const [saving, setSaving] = React.useState(false);
  const [refusal, setRefusal] = React.useState<string | null>(null);
  const [fileProblem, setFileProblem] = React.useState<string | null>(null);

  React.useEffect(() => {
    if (!open) return;
    setForm(emptyNewContract(initialProject));
    setEditingSlug(false);
    setRefusal(null);
    setFileProblem(null);
    let live = true;
    void fetchProjects().then((answer) => {
      if (live) setProjects(failed(answer) ? answer.failure : answer);
    });
    // The workspace's defaults (Contracts settings, SCT-6.8) fill the strictness and reading, unless the
    // person has already chosen another by the time they arrive.
    void fetchSettings().then((answer) => {
      if (!live || settingsFailed(answer)) return;
      setForm((current) => ({
        ...current,
        profile: current.profile === 'balanced' ? answer.default_profile : current.profile,
        mode: current.mode === 'provider' ? answer.default_mode : current.mode,
      }));
    });
    return () => {
      live = false;
    };
  }, [open, initialProject]);

  const project = Array.isArray(projects) ? projects.find((item) => item.slug === form.project) ?? null : null;
  const projectId = project?.id ?? null;
  React.useEffect(() => {
    setVersions(null);
    setConsumers(null);
    if (!projectId || !project) return;
    let live = true;
    void fetchVersions(projectId).then((answer) => {
      if (live) setVersions(failed(answer) ? answer.failure : answer);
    });
    void fetchConsumers(project.slug).then((answer) => {
      if (live) setConsumers(failed(answer) ? answer.failure : answer);
    });
    return () => {
      live = false;
    };
    // The project's id names it; its object is rebuilt on every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);

  const update = (patch: Partial<NewContractForm>) => setForm((current) => ({ ...current, ...patch }));
  const setName = (name: string) =>
    setForm((current) => ({ ...current, name, slug: current.slugEdited ? current.slug : slugify(name) }));

  const readFiles = async (list: FileList | null) => {
    const chosen = Array.from(list ?? []);
    setFileProblem(null);
    if (chosen.length === 0) return;
    const files: UploadedFile[] = await Promise.all(chosen.map(async (file) => ({ name: file.name, text: await file.text() })));
    const { problem } = readUpload(files);
    if (problem) setFileProblem(problem);
    update({ files: problem ? [] : files });
  };

  const why = newContractProblem(form);
  const review = FIRST_CASES.find((item) => item.id === form.firstCases)?.review ? (form.firstCases as NewContractResult['review']) : null;

  const create = async () => {
    if (why || saving) return;
    setSaving(true);
    setRefusal(null);
    const answer = await createContract(newContractBody(form));
    setSaving(false);
    if (failed(answer)) {
      setRefusal(answer.failure);
      return;
    }
    onCreated({ created: answer, project: form.project, review });
  };

  const pasted = form.firstCases === 'paste' && form.pasted.trim() ? readPaste(form.pasted) : null;
  const uploaded = form.firstCases === 'upload' && form.files.length ? readUpload(form.files).upload : null;
  const teamList = Array.isArray(teams) ? teams : [];
  const consumerList = Array.isArray(consumers) ? consumers : [];

  return (
    <Dialog open={open} onOpenChange={(next) => !next && !saving && onClose()}>
      <DialogContent size="lg" data-testid="ctc-new-dialog">
        <DialogHeader>
          <DialogTitle>New contract</DialogTitle>
          <DialogDescription>Name the exchanges you rely on and the versions they must hold.</DialogDescription>
        </DialogHeader>
        <DialogBody>
          <div className="ctc-dialog">
            <div className="ppub-grid">
              <div className="ppub-field">
                <label className="ppub-field__label" htmlFor="ctc-new-name">
                  Name
                </label>
                <Input
                  id="ctc-new-name"
                  value={form.name}
                  maxLength={MAX_NAME_LENGTH}
                  placeholder="Mobile checkout"
                  onChange={(event) => setName(event.target.value)}
                  data-testid="ctc-new-name"
                />
                {editingSlug ? (
                  <Input
                    aria-label="Handle"
                    className="ppx__mono"
                    value={form.slug}
                    maxLength={128}
                    onChange={(event) => update({ slug: event.target.value.toLowerCase(), slugEdited: true })}
                    data-testid="ctc-new-slug"
                  />
                ) : (
                  <p className="ppub-hint" data-testid="ctc-new-handle">
                    Handle: <span className="ppx__mono">{form.slug || '—'}</span>{' '}
                    <button type="button" className="ctc-link" onClick={() => setEditingSlug(true)} data-testid="ctc-new-slug-edit">
                      Change
                    </button>
                  </p>
                )}
              </div>
              <div className="ppub-field">
                <label className="ppub-field__label" htmlFor="ctc-new-project">
                  Project
                </label>
                <select
                  id="ctc-new-project"
                  className="ppub-select"
                  value={form.project}
                  disabled={!Array.isArray(projects)}
                  onChange={(event) => update({ project: event.target.value, version: '', consumer: '' })}
                  data-testid="ctc-new-project"
                >
                  <option value="">{projects === null ? 'Loading…' : 'Choose a project'}</option>
                  {(Array.isArray(projects) ? projects : []).map((item) => (
                    <option key={item.id} value={item.slug}>
                      {item.name}
                    </option>
                  ))}
                </select>
                {typeof projects === 'string' ? (
                  <p className="ppub-hint ppub-hint--danger" role="alert">
                    {projects}
                  </p>
                ) : null}
              </div>
            </div>

            <fieldset className="ctc-fieldset">
              <legend className="ppub-field__label">Check it against</legend>
              <div className="ctc-opts" data-testid="ctc-new-policy">
                {POLICY_CHOICES.map((choice) => (
                  <Choice
                    key={choice.id}
                    name="policy"
                    value={choice.id}
                    title={choice.title}
                    description={choice.description}
                    checked={form.policy === choice.id}
                    onChoose={(value) => update({ policy: value as NewContractForm['policy'] })}
                  >
                    {choice.id === 'pinned' && form.policy === 'pinned' ? (
                      <select
                        className="ppub-select ctc-opt__control"
                        aria-label="Version"
                        value={form.version}
                        disabled={!Array.isArray(versions)}
                        onChange={(event) => update({ version: event.target.value })}
                        data-testid="ctc-new-version"
                      >
                        <option value="">
                          {!form.project ? 'Choose a project first' : versions === null ? 'Loading…' : 'Choose a version'}
                        </option>
                        {(Array.isArray(versions) ? versions : []).map((item) => (
                          <option key={item.id} value={item.label}>
                            {item.published ? item.label : `${item.label} (draft)`}
                          </option>
                        ))}
                      </select>
                    ) : null}
                  </Choice>
                ))}
              </div>
            </fieldset>

            <div className="ctc-grid3">
              <div className="ppub-field">
                <label className="ppub-field__label" htmlFor="ctc-new-profile">
                  Strictness
                </label>
                <select
                  id="ctc-new-profile"
                  className="ppub-select"
                  value={form.profile}
                  onChange={(event) => update({ profile: event.target.value as NewContractForm['profile'] })}
                  data-testid="ctc-new-profile"
                >
                  {PROFILES.map((profile) => (
                    <option key={profile} value={profile}>
                      {PROFILE_LABEL[profile]}
                    </option>
                  ))}
                </select>
              </div>
              <div className="ppub-field">
                <label className="ppub-field__label" htmlFor="ctc-new-mode">
                  Read responses as
                </label>
                <select
                  id="ctc-new-mode"
                  className="ppub-select"
                  value={form.mode}
                  onChange={(event) => update({ mode: event.target.value === 'consumer' ? 'consumer' : 'provider' })}
                  data-testid="ctc-new-mode"
                >
                  <option value="provider">Provider</option>
                  <option value="consumer">Consumer</option>
                </select>
              </div>
              <div className="ppub-field">
                <label className="ppub-field__label" htmlFor="ctc-new-owner">
                  Owner team
                </label>
                <select
                  id="ctc-new-owner"
                  className="ppub-select"
                  value={form.owner}
                  onChange={(event) => update({ owner: event.target.value })}
                  data-testid="ctc-new-owner"
                >
                  <option value="">No owner</option>
                  {teamList.map((team) => (
                    <option key={team.id} value={team.id}>
                      {team.name}
                    </option>
                  ))}
                </select>
                {typeof teams === 'string' ? <p className="ppub-hint">The teams could not be read: {teams}</p> : null}
              </div>
            </div>

            {form.project && consumerList.length > 0 ? (
              <div className="ppub-field">
                <label className="ppub-field__label" htmlFor="ctc-new-consumer">
                  Consumer <span className="ppx__muted">(optional)</span>
                </label>
                <select
                  id="ctc-new-consumer"
                  className="ppub-select"
                  value={form.consumer}
                  onChange={(event) => update({ consumer: event.target.value })}
                  data-testid="ctc-new-consumer"
                >
                  <option value="">No consumer</option>
                  {consumerList.map((consumer) => (
                    <option key={consumer.id} value={consumer.id}>
                      {consumer.name}
                    </option>
                  ))}
                </select>
                <p className="ppub-hint">The registered consumer whose calls these are.</p>
              </div>
            ) : null}

            <fieldset className="ctc-fieldset">
              <legend className="ppub-field__label">First cases</legend>
              <div className="ctc-grid3" data-testid="ctc-new-first">
                {FIRST_CASES.map((choice) => (
                  <Choice
                    key={choice.id}
                    name="first"
                    value={choice.id}
                    title={choice.title}
                    description={choice.description}
                    checked={form.firstCases === choice.id}
                    onChoose={(value) => update({ firstCases: value as FirstCases })}
                  />
                ))}
              </div>
            </fieldset>

            {form.firstCases === 'paste' ? (
              <div className="ppub-field">
                <label className="ppub-field__label" htmlFor="ctc-new-paste">
                  Paste
                </label>
                <Textarea
                  id="ctc-new-paste"
                  className="ppub-paste ppx__mono"
                  value={form.pasted}
                  placeholder={'curl https://api.acme.dev/v3/payments -H "Idempotency-Key: 4f1c"'}
                  onChange={(event) => update({ pasted: event.target.value })}
                  data-testid="ctc-new-paste"
                />
                {pasted ? (
                  <p className={pasted.problem ? 'ppub-hint ppub-hint--danger' : 'ppub-hint'} data-testid="ctc-new-paste-note">
                    {pasted.problem ?? pasted.note}
                  </p>
                ) : null}
              </div>
            ) : null}

            {form.firstCases === 'upload' ? (
              <div className="ppub-field">
                <label className="ppub-drop">
                  <FileUp className="ppub-drop__glyph" aria-hidden />
                  <span className="ppub-drop__title">Choose a HAR or exchange files</span>
                  <span className="ppub-drop__hint">Every entry becomes a case. To pick some, choose Review a HAR.</span>
                  <input
                    className="sr-only"
                    type="file"
                    multiple
                    accept=".har,.json,application/json"
                    aria-label="HAR or exchange files"
                    onChange={(event) => void readFiles(event.target.files)}
                    data-testid="ctc-new-file"
                  />
                </label>
                {fileProblem ? (
                  <p className="ppub-hint ppub-hint--danger" role="alert" data-testid="ctc-new-file-problem">
                    {fileProblem}
                  </p>
                ) : uploaded ? (
                  <p className="ppub-hint" data-testid="ctc-new-file-note">
                    {uploaded.label}: {count(uploaded.entries.length, uploaded.kind === 'har' ? 'entry' : 'exchange')}
                  </p>
                ) : null}
              </div>
            ) : null}

            {review ? (
              <Alert role="note" variant="info" data-testid="ctc-new-review-note">
                The contract is created first, with no cases. Then you review the candidate cases and keep the ones you want; nothing is
                added before you choose.
              </Alert>
            ) : form.firstCases === 'empty' ? (
              <p className="ppub-hint">After it is created, check a payload and use Save as a contract case.</p>
            ) : null}

            <CommandBlock
              title="The same from a file"
              headingLevel={3}
              surfaces={[{ id: 'apiome', label: 'apiome', text: pushFileCommand(form.slug) }]}
              data-testid="ctc-new-command"
            />

            {refusal ? (
              <Alert variant="warn" role="alert" data-testid="ctc-new-error">
                {refusal}
              </Alert>
            ) : null}
          </div>
        </DialogBody>
        <DialogFooter>
          {why ? (
            <span className="ctk-why ctk-why--start" id="ctc-new-why" data-testid="ctc-new-why">
              {why}
            </span>
          ) : null}
          <Button variant="outline" disabled={saving} title={saving ? 'Wait for your changes to save' : undefined} onClick={onClose}>
            Cancel
          </Button>
          <Button
            disabled={why !== null || saving}
            title={why ?? undefined}
            aria-describedby={why ? 'ctc-new-why' : undefined}
            onClick={() => void create()}
            data-testid="ctc-new-create"
          >
            <Plus aria-hidden />
            {saving ? 'Creating…' : 'Create contract'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
