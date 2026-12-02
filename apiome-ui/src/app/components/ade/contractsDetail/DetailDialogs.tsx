'use client';

/**
 * The dialogs of a contract's page (SCT-6.4, #7406): **Run against another version…** and the two
 * confirmations — **Delete case** and **Delete contract**. Each shows the command that does the
 * same. They hold only what is typed; the page makes the call and says how it went.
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
} from '@/app/components/ui';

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
          <Button variant="outline" disabled={busy} onClick={onClose}>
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
          <Button variant="outline" disabled={busy} onClick={onClose}>
            Cancel
          </Button>
          <Button variant="danger" disabled={busy} onClick={() => onConfirm(request)} data-testid="ctd-delete-confirm">
            {busy ? 'Deleting…' : contract ? 'Delete contract' : 'Delete case'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
