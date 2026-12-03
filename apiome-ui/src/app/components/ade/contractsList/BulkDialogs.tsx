'use client';

/**
 * The dialogs of the **Contracts** list's bulk bar (SCT-6.3, #7405): **Run against…**, **Label** and
 * **Delete**. Each names the chosen contracts, shows the same action as an `apiome contract`
 * command, and runs the action one contract at a time; what one contract refuses is listed by name
 * and the others still go through.
 */

import * as React from 'react';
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
  Segmented,
  SegmentedItem,
} from '@/app/components/ui';
import { count } from '@lib/contracts-check-payload';
import { bulkCommand, labelProblem, labelsAfter, namesSentence, type ListRow } from '@lib/contracts-list';
import { deleteContract, failed, runContract, saveLabels, type CallFailure } from './listApi';

/** A bulk dialog's request: the action and the chosen contracts. */
export interface BulkRequest {
  action: 'run' | 'label' | 'delete';
  rows: ListRow[];
}

/** What a finished bulk action reports to the page. */
export interface BulkOutcome {
  /** The sentence for the notice. */
  notice: string;
  /** Whether the list should be read again. */
  changed: boolean;
}

/**
 * Run one write per contract, in table order.
 *
 * @param rows - The chosen contracts.
 * @param write - The write for one contract.
 * @returns How many went through, and `Name: why` for each refusal.
 */
async function each(rows: readonly ListRow[], write: (row: ListRow) => Promise<true | CallFailure | null>) {
  let done = 0;
  const problems: string[] = [];
  for (const row of rows) {
    const answer = await write(row);
    if (answer === null) continue;
    if (failed(answer)) problems.push(`${row.name}: ${answer.failure}`);
    else done += 1;
  }
  return { done, problems };
}

/**
 * The bulk bar's dialogs.
 *
 * @param props - The request (`null` when closed), how to close, and what to do when an action
 *   finished.
 * @returns The open dialog.
 */
export function BulkDialogs({
  request,
  onClose,
  onDone,
}: {
  request: BulkRequest | null;
  onClose: () => void;
  onDone: (outcome: BulkOutcome) => void;
}) {
  const [version, setVersion] = React.useState('');
  const [label, setLabel] = React.useState('');
  const [labelAction, setLabelAction] = React.useState<'add' | 'remove'>('add');
  const [busy, setBusy] = React.useState(false);
  const [problems, setProblems] = React.useState<string[]>([]);

  React.useEffect(() => {
    setVersion('');
    setLabel('');
    setLabelAction('add');
    setBusy(false);
    setProblems([]);
  }, [request]);

  if (!request) return null;
  const { action, rows } = request;
  const names = namesSentence(rows.map((row) => row.name));
  const slugs = rows.map((row) => row.slug);
  const why = action === 'label' ? labelProblem(label) : null;

  const finish = (done: number, refused: string[], verb: string) => {
    setBusy(false);
    if (refused.length > 0) {
      setProblems(refused);
      if (done > 0) onDone({ notice: `${count(done, 'contract')} ${verb}.`, changed: true });
      return;
    }
    onDone({ notice: `${count(done, 'contract')} ${verb}.`, changed: true });
    onClose();
  };

  const onConfirm = async () => {
    if (why || busy) return;
    setBusy(true);
    setProblems([]);
    if (action === 'run') {
      const { done, problems: refused } = await each(rows, (row) => runContract(row.slug, version));
      finish(done, refused, done === 1 ? 'is running' : 'are running');
    } else if (action === 'label') {
      const text = label.trim();
      const { done, problems: refused } = await each(rows, (row) => {
        const next = labelsAfter(row.labels, text, labelAction);
        return next === null ? Promise.resolve(null) : saveLabels(row.slug, next);
      });
      finish(done, refused, labelAction === 'add' ? `labelled ${text}` : `no longer labelled ${text}`);
    } else {
      const { done, problems: refused } = await each(rows, (row) => deleteContract(row.slug));
      finish(done, refused, 'deleted');
    }
  };

  const title =
    action === 'run'
      ? `Run ${count(rows.length, 'contract')}`
      : action === 'label'
        ? `Label ${count(rows.length, 'contract')}`
        : `Delete ${count(rows.length, 'contract')}?`;
  const description =
    action === 'run'
      ? 'Each contract runs every enabled case.'
      : action === 'label'
        ? 'Labels group contracts; filter the list by one.'
        : 'They move to the Deleted view with their cases and runs.';
  // Labels have no command of their own: they live in the contract file (`labels:`).
  const command = action === 'run' ? bulkCommand('run', slugs, version) : bulkCommand('delete', slugs);

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent size="sm" data-testid={`ctc-${action}-dialog`}>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        <DialogBody>
          <div className="ctc-dialog">
            {action === 'delete' ? (
              <p className="ctc-dialog__lead" data-testid="ctc-delete-names">
                {names} stop running. You can restore them from the Deleted view.
              </p>
            ) : (
              <p className="ctc-dialog__lead">{names}</p>
            )}
            {action === 'run' ? (
              <div className="ppub-field">
                <label className="ppub-field__label" htmlFor="ctc-run-version">
                  Version
                </label>
                <Input
                  id="ctc-run-version"
                  value={version}
                  maxLength={255}
                  placeholder="The one each contract’s policy names"
                  onChange={(event) => setVersion(event.target.value)}
                  data-testid="ctc-run-version"
                />
                <p className="ppub-hint">A version label such as 3.1.0 (drafts included). Leave it empty for each policy’s own.</p>
              </div>
            ) : null}
            {action === 'label' ? (
              <>
                <div className="ppub-field">
                  <span className="ppub-field__label" id="ctc-label-action">
                    Change
                  </span>
                  <Segmented
                    size="sm"
                    aria-labelledby="ctc-label-action"
                    value={labelAction}
                    onValueChange={(value) => setLabelAction(value === 'remove' ? 'remove' : 'add')}
                  >
                    <SegmentedItem value="add">Add a label</SegmentedItem>
                    <SegmentedItem value="remove">Remove a label</SegmentedItem>
                  </Segmented>
                </div>
                <div className="ppub-field">
                  <label className="ppub-field__label" htmlFor="ctc-label-text">
                    Label
                  </label>
                  <Input
                    id="ctc-label-text"
                    value={label}
                    maxLength={100}
                    placeholder="partner"
                    onChange={(event) => setLabel(event.target.value)}
                    data-testid="ctc-label-text"
                  />
                </div>
              </>
            ) : null}
            {action !== 'label' ? (
              <CommandBlock
                title="Command"
                headingLevel={3}
                surfaces={[{ id: 'apiome', label: 'apiome', text: command }]}
                data-testid="ctc-bulk-command"
              />
            ) : null}
            {problems.length > 0 ? (
              <Alert variant="warn" role="alert" data-testid="ctc-bulk-problems">
                <ul className="ctc-problems">
                  {problems.map((problem) => (
                    <li key={problem}>{problem}</li>
                  ))}
                </ul>
              </Alert>
            ) : null}
          </div>
        </DialogBody>
        <DialogFooter>
          {why ? (
            <span className="ctk-why ctk-why--start" id="ctc-bulk-why">
              {why}
            </span>
          ) : null}
          <Button variant="outline" disabled={busy} title={busy ? 'Wait for the current action to finish' : undefined} onClick={onClose}>
            {problems.length > 0 ? 'Close' : 'Cancel'}
          </Button>
          <Button
            variant={action === 'delete' ? 'danger' : 'primary'}
            disabled={why !== null || busy}
            title={why ?? undefined}
            aria-describedby={why ? 'ctc-bulk-why' : undefined}
            onClick={() => void onConfirm()}
            data-testid="ctc-bulk-confirm"
          >
            {busy ? 'Working…' : action === 'run' ? 'Run' : action === 'label' ? 'Save labels' : 'Delete'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
