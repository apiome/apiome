'use client';

/**
 * **Keep it current from CI** — the fourth source of **Generate a pact from a mock** (PFX-9.6,
 * #7324), built to `docs/mockups/pacts/pact-from-mock.html` (`data-opt-panel="ci"`):
 *
 * * {@link CiPanel} — the pipeline line to add (`apiome pact record … --publish -- npm test`), the
 *   policy of the chosen mock and consumer (**Publish when**, **If the pact got looser**, saved as
 *   soon as it changes), the *Last run* line, and the pacts held for review;
 * * {@link HeldPacts} — every pact of the workspace waiting for review (the landing's status strip
 *   links here), each opening {@link HeldDialog};
 * * {@link HeldDialog} — what the pact no longer expects first, its JSON second; **Publish pact**
 *   publishes exactly that document, **Discard** keeps it, marked discarded.
 *
 * The panel owns its reads and writes; the page passes the names and reports nothing back but the
 * policy, for **The same, from anywhere**.
 */

import * as React from 'react';
import { Equal, Info, Minus, Plus } from 'lucide-react';
import {
  Alert,
  Badge,
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Input,
  Label,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from '@/app/components/ui';
import { changeLines, looserNote, type ChangeLine } from '@lib/pact-from-mock';
import {
  IF_LOOSER,
  IF_LOOSER_HINT,
  IF_LOOSER_LABEL,
  MAX_NOTE_CHARS,
  PUBLISH_WHEN,
  PUBLISH_WHEN_LABEL,
  heldPrevious,
  heldSummary,
  lastRunLine,
  pipelineLine,
  type HeldList,
  type HeldPact,
  type HeldPactDetail,
  type IfLooser,
  type PublishWhen,
  type RecordingSetting,
} from '@lib/pact-recording';
import {
  approveHeldPact,
  discardHeldPact,
  fetchHeldPact,
  fetchHeldPacts,
  fetchRecordingSetting,
  saveRecordingSetting,
} from './recordingApi';

/** The glyph of each kind of change (as in the generation review). */
const GLYPH: Record<
  ChangeLine['kind'],
  React.ComponentType<{ className?: string; 'aria-hidden'?: boolean }>
> = {
  new: Plus,
  changed: Plus,
  gone: Minus,
  same: Equal,
  note: Info,
};

/** What {@link CiPanel} shows and does. */
export interface CiPanelProps {
  project: string;
  version: string;
  consumer: string;
  /** Why the policy cannot be read yet (no mock or no valid consumer), or `null`. */
  notReady: string | null;
  /** Whether the viewer may publish (`pacts:create`): approving needs it. */
  canPublish: boolean;
  /** Whether the viewer may discard (`pacts:edit`). */
  canEdit: boolean;
  /** The policy as chosen, for **The same, from anywhere**. */
  onPolicy: (publishWhen: PublishWhen, ifLooser: IfLooser) => void;
}

/**
 * **Keep it current from CI** — the pipeline line, the policy, the last run and the held pacts.
 *
 * @param props - The names and permissions.
 * @returns The panel.
 */
export function CiPanel({
  project,
  version,
  consumer,
  notReady,
  canPublish,
  canEdit,
  onPolicy,
}: CiPanelProps) {
  const [setting, setSetting] = React.useState<RecordingSetting | null>(null);
  const [problem, setProblem] = React.useState<string | null>(null);
  const [saving, setSaving] = React.useState(false);
  const [saved, setSaved] = React.useState<string | null>(null);
  const [held, setHeld] = React.useState<HeldList | null>(null);
  const [heldProblem, setHeldProblem] = React.useState<string | null>(null);

  const loadHeld = React.useCallback(() => {
    void fetchHeldPacts().then((answer) => {
      if ('error' in answer) setHeldProblem(answer.error);
      else {
        setHeld(answer);
        setHeldProblem(null);
      }
    });
  }, []);

  React.useEffect(() => loadHeld(), [loadHeld]);

  React.useEffect(() => {
    setSetting(null);
    setProblem(null);
    setSaved(null);
    if (notReady) return;
    let live = true;
    void fetchRecordingSetting({ project, version, consumer }).then((answer) => {
      if (!live) return;
      if ('error' in answer) setProblem(answer.error);
      else setSetting(answer);
    });
    return () => {
      live = false;
    };
  }, [project, version, consumer, notReady]);

  React.useEffect(() => {
    if (setting) onPolicy(setting.publishWhen, setting.ifLooser);
  }, [setting, onPolicy]);

  /** Save one choice; the other is kept. */
  const save = async (next: { publishWhen?: PublishWhen; ifLooser?: IfLooser }) => {
    if (!setting) return;
    setSaving(true);
    setSaved(null);
    const answer = await saveRecordingSetting({
      project,
      version,
      consumer,
      publish_when: next.publishWhen ?? setting.publishWhen,
      if_looser: next.ifLooser ?? setting.ifLooser,
    });
    setSaving(false);
    if ('error' in answer) setProblem(answer.error);
    else {
      setSetting(answer);
      setProblem(null);
      setSaved('Saved. The next CI run uses it.');
    }
  };

  const locked = !setting || saving || !setting.canEdit;
  const why = notReady ?? problem;
  return (
    <div className="pfm-record" data-testid="pfm-ci">
      <div className="pfm-record__head">
        <span className="pfm-record__title">Add two lines to the consumer’s pipeline</span>
      </div>
      <pre
        className="pfm-code"
        aria-label="Pipeline step"
        tabIndex={0}
        data-testid="pfm-ci-snippet"
      >
        {`- run: ${pipelineLine({ project, version, consumer })}`}
      </pre>
      <p className="ppub-hint">
        Every run records the tests’ calls to the mock and hands the pact to the policy below. Set
        <span className="ppx__mono"> PACT_BROKER_BASE_URL</span> and
        <span className="ppx__mono"> PACT_BROKER_TOKEN</span> in the pipeline.
      </p>
      <div className="pfm-traffic">
        <div className="ppub-field">
          <Label htmlFor="pfm-ci-when">Publish when</Label>
          <select
            id="pfm-ci-when"
            className="ppub-select"
            value={setting?.publishWhen ?? 'tests-pass'}
            disabled={locked}
            onChange={(event) => void save({ publishWhen: event.target.value as PublishWhen })}
          >
            {PUBLISH_WHEN.map((value) => (
              <option key={value} value={value}>
                {PUBLISH_WHEN_LABEL[value]}
              </option>
            ))}
          </select>
        </div>
        <div className="ppub-field">
          <Label htmlFor="pfm-ci-looser">If the pact got looser</Label>
          <select
            id="pfm-ci-looser"
            className="ppub-select"
            value={setting?.ifLooser ?? 'publish-notify'}
            disabled={locked}
            aria-describedby="pfm-ci-looser-hint"
            onChange={(event) => void save({ ifLooser: event.target.value as IfLooser })}
          >
            {IF_LOOSER.map((value) => (
              <option key={value} value={value}>
                {IF_LOOSER_LABEL[value]}
              </option>
            ))}
          </select>
        </div>
      </div>
      <p className="ppub-hint" id="pfm-ci-looser-hint">
        {IF_LOOSER_HINT[setting?.ifLooser ?? 'publish-notify']}
      </p>
      <p
        className={why ? 'ppub-hint ppub-hint--danger' : 'ppub-hint'}
        role="status"
        data-testid="pfm-ci-line"
      >
        {why ??
          (!setting
            ? 'Reading the policy…'
            : !setting.canEdit
              ? `${lastRunLine(setting.lastRun)} Your role cannot change the policy: it needs the Pacts edit permission.`
              : saved
                ? `${saved} ${lastRunLine(setting.lastRun)}`
                : `${lastRunLine(setting.lastRun)}${setting.saved ? '' : ' The defaults apply until you change them.'}`)}
      </p>
      <HeldPacts
        list={held}
        problem={heldProblem}
        canPublish={canPublish}
        canEdit={canEdit}
        onChanged={loadHeld}
      />
    </div>
  );
}

/** What {@link HeldPacts} shows and does. */
export interface HeldPactsProps {
  list: HeldList | null;
  problem: string | null;
  canPublish: boolean;
  canEdit: boolean;
  /** Read the list again (after a decision). */
  onChanged: () => void;
}

/**
 * **Held for review** — every pact of the workspace waiting for a decision.
 *
 * @param props - The list and permissions.
 * @returns The section.
 */
export function HeldPacts({ list, problem, canPublish, canEdit, onChanged }: HeldPactsProps) {
  const [open, setOpen] = React.useState<HeldPact | null>(null);
  const [done, setDone] = React.useState<string | null>(null);
  const rows = list?.held ?? [];
  return (
    <section className="pfm-held" aria-labelledby="pfm-held-title" data-testid="pfm-held">
      <div className="pfm-record__head">
        <h3 className="pfm-record__title" id="pfm-held-title">
          Held for review
        </h3>
        {list && list.heldCount ? <Badge variant="warn">{list.heldCount}</Badge> : null}
      </div>
      {done ? (
        <Alert variant="ok" data-testid="pfm-held-done">
          {done}
        </Alert>
      ) : null}
      {problem ? (
        <p className="ppub-hint ppub-hint--danger" role="alert">
          {problem}
        </p>
      ) : !list ? (
        <p className="ppub-hint">Reading the held pacts…</p>
      ) : !rows.length ? (
        <p className="ppub-hint" data-testid="pfm-held-empty">
          Nothing is held. A pact is held when it got looser under a Hold for review policy.
        </p>
      ) : (
        <ul className="pfm-held__list">
          {rows.map((row) => (
            <li key={row.id} className="pfm-held__row" data-testid="pfm-held-row">
              <span className="pfm-held__what">
                <b>
                  {row.consumer} → {row.provider}
                </b>{' '}
                <span className="ppx__mono">{row.consumerVersion}</span>
                {row.branch ? <span className="ppub-hint"> on {row.branch}</span> : null}
                <span className="ppub-hint">
                  {' '}
                  · mock {row.project}/{row.version} · {heldSummary(row)}
                </span>
              </span>
              <Button size="sm" variant="outline" onClick={() => setOpen(row)}>
                Review
              </Button>
            </li>
          ))}
        </ul>
      )}
      {list && list.heldCount > rows.length ? (
        <p className="ppub-hint">
          Showing the newest {rows.length} of {list.heldCount}.
        </p>
      ) : null}
      <HeldDialog
        held={open}
        canPublish={canPublish}
        canEdit={canEdit}
        onClose={() => setOpen(null)}
        onDecided={(sentence) => {
          setOpen(null);
          setDone(sentence);
          onChanged();
        }}
      />
    </section>
  );
}

/** What {@link HeldDialog} shows and does. */
export interface HeldDialogProps {
  /** The pact to review; `null` closes the dialog. */
  held: HeldPact | null;
  canPublish: boolean;
  canEdit: boolean;
  onClose: () => void;
  /** After a decision, with the sentence to show. */
  onDecided: (sentence: string) => void;
}

/**
 * The review of one held pact: what it no longer expects, its JSON, and the decision.
 *
 * @param props - The pact and permissions.
 * @returns The dialog.
 */
export function HeldDialog({ held, canPublish, canEdit, onClose, onDecided }: HeldDialogProps) {
  const [detail, setDetail] = React.useState<HeldPactDetail | null>(null);
  const [problem, setProblem] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState<'approve' | 'discard' | null>(null);
  const [note, setNote] = React.useState('');

  React.useEffect(() => {
    setDetail(null);
    setProblem(null);
    setNote('');
    if (!held) return;
    let live = true;
    void fetchHeldPact(held.id).then((answer) => {
      if (!live) return;
      if ('error' in answer) setProblem(answer.error);
      else setDetail(answer);
    });
    return () => {
      live = false;
    };
  }, [held]);

  const decide = async (which: 'approve' | 'discard') => {
    if (!held) return;
    setBusy(which);
    const answer =
      which === 'approve' ? await approveHeldPact(held.id) : await discardHeldPact(held.id, note);
    setBusy(null);
    if ('error' in answer) {
      setProblem(answer.error);
      return;
    }
    onDecided(
      which === 'approve'
        ? `Published ${held.consumer} ${held.consumerVersion}’s pact with ${held.provider}, exactly as recorded.`
        : `Discarded ${held.consumer} ${held.consumerVersion}’s pact with ${held.provider}. It is kept, marked discarded.`,
    );
  };

  const lines = held ? changeLines(heldPrevious(held)) : [];
  const looser = held ? looserNote(heldPrevious(held)) : null;
  return (
    <Dialog open={Boolean(held)} onOpenChange={(next) => !next && onClose()}>
      {held ? (
        <DialogContent size="lg" data-testid="pfm-held-review">
          <DialogHeader>
            <DialogTitle>Review the held pact</DialogTitle>
            <DialogDescription>
              {held.consumer} {held.consumerVersion} → {held.provider} · {held.interactions}{' '}
              {held.interactions === 1 ? 'interaction' : 'interactions'} · recorded against{' '}
              <span className="ppx__mono">
                {held.project}/{held.version}
              </span>
              {held.heldBy ? ` by ${held.heldBy}` : ''}
            </DialogDescription>
          </DialogHeader>
          <DialogBody>
            <Tabs defaultValue="changes">
              <TabsList aria-label="What to review">
                <TabsTrigger value="changes">Changes since the last pact</TabsTrigger>
                <TabsTrigger value="json">Pact JSON</TabsTrigger>
              </TabsList>
              <TabsContent value="changes" className="ppub-panel">
                <ul className="pfm-changes" data-testid="pfm-held-changes">
                  {lines.map((line, index) => {
                    const Glyph = GLYPH[line.kind];
                    return (
                      <li key={index} className={`pfm-change pfm-change--${line.kind}`}>
                        <Glyph aria-hidden className="pfm-change__glyph" />
                        <span>
                          {line.lead ? <b>{line.lead}</b> : null} {line.text}
                        </span>
                      </li>
                    );
                  })}
                </ul>
                {looser ? <Alert variant="warn">{looser}</Alert> : null}
              </TabsContent>
              <TabsContent value="json" className="ppub-panel">
                <pre
                  className="pfm-code pfm-code--tall"
                  aria-label="Pact"
                  tabIndex={0}
                  data-testid="pfm-held-json"
                >
                  {detail ? JSON.stringify(detail.pact, null, 2) : 'Reading the pact…'}
                </pre>
              </TabsContent>
            </Tabs>
            <div className="ppub-field">
              <Label htmlFor="pfm-held-note">Why discard it (optional)</Label>
              <Input
                id="pfm-held-note"
                value={note}
                maxLength={MAX_NOTE_CHARS}
                placeholder="The field moved to the v2 endpoint"
                disabled={!canEdit}
                onChange={(event) => setNote(event.target.value)}
              />
            </div>
            {!canPublish ? (
              <Alert variant="warn">
                Your role cannot publish pacts: publishing needs the Pacts create permission.
              </Alert>
            ) : null}
            {problem ? (
              <Alert variant="danger" data-testid="pfm-held-problem">
                {problem}
              </Alert>
            ) : null}
          </DialogBody>
          <DialogFooter>
            <Button variant="ghost" onClick={onClose}>
              Keep it held
            </Button>
            <Button
              variant="outline"
              disabled={!canEdit || busy !== null}
              title={canEdit ? undefined : 'Discarding needs the Pacts edit permission'}
              onClick={() => void decide('discard')}
              data-testid="pfm-held-discard"
            >
              {busy === 'discard' ? 'Discarding…' : 'Discard'}
            </Button>
            <Button
              disabled={!canPublish || busy !== null || !detail}
              title={!canPublish ? 'Your role cannot publish pacts' : busy !== null ? 'Wait for the current action to finish' : !detail ? 'Wait for the pact to load' : undefined}
              onClick={() => void decide('approve')}
              data-testid="pfm-held-approve"
            >
              {busy === 'approve' ? 'Publishing…' : 'Publish pact'}
            </Button>
          </DialogFooter>
        </DialogContent>
      ) : null}
    </Dialog>
  );
}
