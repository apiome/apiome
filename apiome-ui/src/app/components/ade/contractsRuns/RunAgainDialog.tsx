'use client';

/**
 * **Run again** on a run's page (SCT-6.5, #7407): the contract's current revision against this run's
 * version or another one, with the contract's strictness or an override. It shows the command that does
 * the same; it holds only what is picked, and the page makes the call.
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
} from '@/app/components/ui';
import { RUN_AGAIN_PROFILES, runAgainCommand, type RunAgainProfile } from '@lib/contracts-runs';
import type { VersionChoice } from './runsApi';

/** Props for {@link RunAgainDialog}. */
export interface RunAgainDialogProps {
  open: boolean;
  /** The contract's handle, for the command. */
  slug: string;
  /** The version this run checked (`''` when it is gone). */
  current: string;
  /** The strictness this run used (`strict`, `balanced` or `lenient`). */
  profile: string;
  /** The project's versions, drafts included (empty until read). */
  versions: readonly VersionChoice[];
  /** A run is being started. */
  busy: boolean;
  /** Why the last start was refused, or `null`. */
  error: string | null;
  onClose: () => void;
  onRun: (version: string, profile: RunAgainProfile) => void;
}

/** How each strictness choice reads. */
const PROFILE_LABEL: Record<RunAgainProfile, string> = {
  '': 'The contract’s',
  strict: 'Strict',
  balanced: 'Balanced',
  lenient: 'Lenient',
};

/**
 * The dialog.
 *
 * @param props - This run's version and strictness, the versions to offer and what running does.
 * @returns The dialog, or nothing while closed.
 */
export function RunAgainDialog({ open, slug, current, profile, versions, busy, error, onClose, onRun }: RunAgainDialogProps) {
  const [version, setVersion] = React.useState(current);
  const [strictness, setStrictness] = React.useState<RunAgainProfile>('');
  React.useEffect(() => {
    if (open) {
      setVersion(current);
      setStrictness('');
    }
  }, [open, current]);
  if (!open) return null;
  const others = versions.filter((item) => item.label !== current);
  return (
    <Dialog open onOpenChange={(next) => !next && !busy && onClose()}>
      <DialogContent size="sm" data-testid="crn-again-dialog">
        <DialogHeader>
          <DialogTitle>Run again</DialogTitle>
          <DialogDescription>The contract’s current cases, against this or another version.</DialogDescription>
        </DialogHeader>
        <DialogBody>
          <div className="ctc-dialog">
            {error ? (
              <Alert variant="warn" role="alert" data-testid="crn-again-error">
                {error}
              </Alert>
            ) : null}
            <div className="ppub-field">
              <label className="ppub-field__label" htmlFor="crn-again-version">
                Version
              </label>
              <select
                id="crn-again-version"
                className="ppub-select"
                value={version}
                onChange={(event) => setVersion(event.target.value)}
                data-testid="crn-again-version"
              >
                {current ? <option value={current}>{current} — this run</option> : <option value="">The version the policy names</option>}
                {others.map((item) => (
                  <option key={item.id} value={item.label}>
                    {item.label}
                    {item.published ? '' : ' — draft'}
                  </option>
                ))}
              </select>
            </div>
            <div className="ppub-field">
              <label className="ppub-field__label" htmlFor="crn-again-profile">
                Strictness
              </label>
              <select
                id="crn-again-profile"
                className="ppub-select"
                value={strictness}
                onChange={(event) => setStrictness(event.target.value as RunAgainProfile)}
                data-testid="crn-again-profile"
              >
                {RUN_AGAIN_PROFILES.map((choice) => (
                  <option key={choice || 'own'} value={choice}>
                    {PROFILE_LABEL[choice]}
                    {choice === '' ? ` (${profile})` : ''}
                  </option>
                ))}
              </select>
            </div>
            <CommandBlock
              title="Command"
              headingLevel={3}
              surfaces={[{ id: 'apiome', label: 'apiome', text: runAgainCommand(slug, version, strictness) }]}
              data-testid="crn-again-command"
            />
          </div>
        </DialogBody>
        <DialogFooter>
          <Button variant="outline" disabled={busy} title={busy ? 'Wait for the current action to finish' : undefined} onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={busy} title={busy ? 'Wait for the current action to finish' : undefined} onClick={() => onRun(version, strictness)} data-testid="crn-again-run">
            {busy ? 'Starting…' : 'Run'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
