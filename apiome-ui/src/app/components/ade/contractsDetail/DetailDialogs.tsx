'use client';

/**
 * The dialogs of a contract's page (SCT-6.4, #7406): **Run against another version…**, **Run live…**
 * (SCT-8.4, #7421) and the two confirmations — **Delete case** and **Delete contract**. Each shows
 * the command that does the same. They hold only what is typed; the page makes the call and says
 * how it went.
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
  Label,
  Switch,
} from '@/app/components/ui';
import { liveCommand, liveTargetBlocker, liveTargetLabel, mutatingBlocker, type LiveOption, type LiveTarget } from '@lib/contracts-live';

/** Props for {@link RunLiveDialog}. */
export interface RunLiveDialogProps {
  open: boolean;
  /** The contract's handle, for the command. */
  slug: string;
  /** The workspace's verification targets: `null` while they load, or why they could not be read. */
  targets: readonly LiveTarget[] | null | { failure: string };
  /** A run is being started. */
  busy: boolean;
  /** Why the last try was refused, in REST's words. */
  error: string | null;
  onClose: () => void;
  /** Start the live run. */
  onRun: (live: LiveOption) => void;
}

/**
 * **Run live…**: send each case's stored request to a verification target and check the answer.
 *
 * The target is chosen from the workspace's targets; one that is turned off, or speaks gRPC, is
 * listed and cannot be chosen. Requests that change data are sent only with the switch on, which a
 * production target, or a target whose policy forbids them, never allows.
 *
 * @param props - The targets to offer and what running does.
 * @returns The dialog.
 */
export function RunLiveDialog({ open, slug, targets, busy, error, onClose, onRun }: RunLiveDialogProps) {
  const [slugChosen, setSlugChosen] = React.useState('');
  const [allowMutating, setAllowMutating] = React.useState(false);
  React.useEffect(() => {
    if (open) {
      setSlugChosen('');
      setAllowMutating(false);
    }
  }, [open]);
  if (!open) return null;
  const list = Array.isArray(targets) ? (targets as readonly LiveTarget[]) : [];
  const readFailure = targets && !Array.isArray(targets) ? (targets as { failure: string }).failure : null;
  const target = list.find((item) => item.slug === slugChosen) ?? null;
  const mutatingWhy = mutatingBlocker(target);
  const mutating = allowMutating && mutatingWhy === null;
  const why = targets === null ? 'Reading the targets…' : !target ? 'Choose the target to send the requests to.' : null;
  return (
    <Dialog open onOpenChange={(next) => !next && !busy && onClose()}>
      <DialogContent size="sm" data-testid="ctd-live-dialog">
        <DialogHeader>
          <DialogTitle>Run live</DialogTitle>
          <DialogDescription>
            Each case’s request is sent to the target. What it answers is checked against the version and against the response the case stores.
          </DialogDescription>
        </DialogHeader>
        <DialogBody>
          <div className="ctc-dialog">
            {error ? (
              <Alert variant="warn" role="alert" data-testid="ctd-live-error">
                {error}
              </Alert>
            ) : null}
            <div className="ppub-field">
              <label className="ppub-field__label" htmlFor="ctd-live-target">
                Target
              </label>
              <select
                id="ctd-live-target"
                className="ppub-select"
                value={slugChosen}
                onChange={(event) => {
                  setSlugChosen(event.target.value);
                  setAllowMutating(false);
                }}
                data-testid="ctd-live-target"
              >
                <option value="">{targets === null ? 'Loading targets…' : list.length ? 'Choose a target' : 'No target yet'}</option>
                {list.map((item) => (
                  <option key={item.slug} value={item.slug} disabled={liveTargetBlocker(item) !== null}>
                    {liveTargetLabel(item)}
                  </option>
                ))}
              </select>
              {readFailure ? (
                <p className="ppub-hint ppub-hint--danger" data-testid="ctd-live-targets-error">
                  {readFailure}
                </p>
              ) : targets !== null && list.length === 0 ? (
                <p className="ppub-hint" data-testid="ctd-live-none">
                  A verification target is a deployment, or the hosted mock, that Apiome may send requests to. Add one with{' '}
                  <code>POST /v1/tenants/&#123;tenant&#125;/verification-targets</code>.
                </p>
              ) : (
                <p className="ppub-hint">Requests go through the target’s own network policy and sign in with its credential.</p>
              )}
            </div>
            <div className="ppub-switch">
              <div>
                <Label htmlFor="ctd-live-mutating">Also send requests that change data</Label>
                <p className="ppub-hint" id="ctd-live-mutating-hint">
                  {target && mutatingWhy ? mutatingWhy : 'POST, PUT, PATCH and DELETE are sent. Off, those cases are refused and read Unchecked.'}
                </p>
              </div>
              <Switch
                id="ctd-live-mutating"
                checked={mutating}
                disabled={mutatingWhy !== null}
                aria-describedby="ctd-live-mutating-hint"
                onCheckedChange={(next: boolean) => setAllowMutating(next)}
              />
            </div>
            <p className="ppub-hint" data-testid="ctd-live-apart">
              A live run is kept in the contract’s runs, marked Live. It does not change the contract’s status or any gate.
            </p>
            <CommandBlock
              title="Command"
              headingLevel={3}
              surfaces={[{ id: 'apiome', label: 'apiome', text: liveCommand(slug, slugChosen, mutating) }]}
              data-testid="ctd-live-command"
            />
          </div>
        </DialogBody>
        <DialogFooter>
          {why ? (
            <span className="ctk-why ctk-why--start" id="ctd-live-why">
              {why}
            </span>
          ) : null}
          <Button variant="outline" disabled={busy} title={busy ? 'Wait for the current action to finish' : undefined} onClick={onClose}>
            Cancel
          </Button>
          <Button
            disabled={why !== null || busy}
            title={why ?? undefined}
            aria-describedby={why ? 'ctd-live-why' : undefined}
            onClick={() => target && onRun({ target: target.slug, allow_mutating: mutating })}
            data-testid="ctd-live-confirm"
          >
            {busy ? 'Starting…' : 'Run live'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** Props for {@link RunAgainstDialog}. */
export interface RunAgainstDialogProps {
  open: boolean;
  /** The contract's handle, for the command. */
  slug: string;
  /** The project's version labels, newest first (drafts included), to pick from. */
  versions: readonly string[];
  /** A run is being started. */
  busy: boolean;
  onClose: () => void;
  /** Start the run against the typed version. */
  onRun: (version: string) => void;
}

/**
 * **Run against another version…**: one run against a version the policy does not name.
 *
 * @param props - The versions to offer and what running does.
 * @returns The dialog.
 */
export function RunAgainstDialog({ open, slug, versions, busy, onClose, onRun }: RunAgainstDialogProps) {
  const [version, setVersion] = React.useState('');
  React.useEffect(() => {
    if (open) setVersion('');
  }, [open]);
  if (!open) return null;
  const why = version.trim() ? null : 'Type the version to run against.';
  return (
    <Dialog open onOpenChange={(next) => !next && !busy && onClose()}>
      <DialogContent size="sm" data-testid="ctd-run-dialog">
        <DialogHeader>
          <DialogTitle>Run against another version</DialogTitle>
          <DialogDescription>Every enabled case is checked against the version you name.</DialogDescription>
        </DialogHeader>
        <DialogBody>
          <div className="ctc-dialog">
            <div className="ppub-field">
              <label className="ppub-field__label" htmlFor="ctd-run-version">
                Version
              </label>
              <Input
                id="ctd-run-version"
                list="ctd-run-versions"
                value={version}
                maxLength={255}
                placeholder="3.1.0"
                autoComplete="off"
                onChange={(event) => setVersion(event.target.value)}
                data-testid="ctd-run-version"
              />
              <datalist id="ctd-run-versions">
                {versions.map((label) => (
                  <option key={label} value={label} />
                ))}
              </datalist>
              <p className="ppub-hint">A version label of the project, drafts included.</p>
            </div>
            <CommandBlock
              title="Command"
              headingLevel={3}
              surfaces={[{ id: 'apiome', label: 'apiome', text: `apiome contract test --contract ${slug} --version ${version.trim() || '<version>'}` }]}
              data-testid="ctd-run-command"
            />
          </div>
        </DialogBody>
        <DialogFooter>
          {why ? (
            <span className="ctk-why ctk-why--start" id="ctd-run-why">
              {why}
            </span>
          ) : null}
          <Button variant="outline" disabled={busy} title={busy ? 'Wait for the current action to finish' : undefined} onClick={onClose}>
            Cancel
          </Button>
          <Button
            disabled={why !== null || busy}
            title={why ?? undefined}
            aria-describedby={why ? 'ctd-run-why' : undefined}
            onClick={() => onRun(version.trim())}
            data-testid="ctd-run-confirm"
          >
            {busy ? 'Starting…' : 'Run'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** What a delete confirmation asks about. */
export interface DeleteRequest {
  /** `case`: one case of the contract; `contract`: the contract itself. */
  kind: 'case' | 'contract';
  /** The case's id (`kind: 'case'`). */
  id?: string;
  /** The name of what is deleted. */
  name: string;
}

/** Props for {@link DeleteDialog}. */
export interface DeleteDialogProps {
  request: DeleteRequest | null;
  /** The contract's handle, for the command. */
  slug: string;
  busy: boolean;
  /** Why the delete was refused, or `null`. */
  error: string | null;
  onClose: () => void;
  onConfirm: (request: DeleteRequest) => void;
}

/**
 * Confirm deleting a case or the contract.
 *
 * @param props - What is deleted and what confirming does.
 * @returns The dialog.
 */
export function DeleteDialog({ request, slug, busy, error, onClose, onConfirm }: DeleteDialogProps) {
  if (!request) return null;
  const contract = request.kind === 'contract';
  return (
    <Dialog open onOpenChange={(next) => !next && !busy && onClose()}>
      <DialogContent size="sm" data-testid="ctd-delete-dialog">
        <DialogHeader>
          <DialogTitle>{contract ? `Delete ${request.name}?` : `Delete the case “${request.name}”?`}</DialogTitle>
          <DialogDescription>
            {contract ? 'It moves to the Deleted view with its cases, revisions and runs.' : 'The cases are saved as a new revision.'}
          </DialogDescription>
        </DialogHeader>
        <DialogBody>
          <div className="ctc-dialog">
            <p className="ctc-dialog__lead" data-testid="ctd-delete-lead">
              {contract
                ? `${request.name} stops running. You can restore it from the Deleted view of All contracts.`
                : 'Runs stop checking it. Earlier revisions keep the case, so you can read it there.'}
            </p>
            {contract ? (
              <CommandBlock
                title="Command"
                headingLevel={3}
                surfaces={[{ id: 'apiome', label: 'apiome', text: `apiome contract delete ${slug}        # apiome contract restore ${slug}` }]}
                data-testid="ctd-delete-command"
              />
            ) : null}
            {error ? (
              <Alert variant="warn" role="alert" data-testid="ctd-delete-error">
                {error}
              </Alert>
            ) : null}
          </div>
        </DialogBody>
        <DialogFooter>
          <Button variant="outline" disabled={busy} title={busy ? 'Wait for the current action to finish' : undefined} onClick={onClose}>
            Cancel
          </Button>
          <Button variant="danger" disabled={busy} title={busy ? 'Wait for the current action to finish' : undefined} onClick={() => onConfirm(request)} data-testid="ctd-delete-confirm">
            {busy ? 'Deleting…' : contract ? 'Delete contract' : 'Delete case'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
