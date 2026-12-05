'use client';

/**
 * The **Renew now** dialog of an agreement's Renewal tab — CAG-2.3 (#6983).
 *
 * A manual renewal copies the agreement — title, parties, terms, legal text and data sharing — into
 * a successor draft for the next period; the draft is negotiated and signed like any agreement, and
 * the original stays in effect until its own end date. The dialog says what is copied, takes an
 * optional reason, and on success hands the new draft to the caller (which opens it).
 */

import * as React from 'react';
import {
  Alert,
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  FormField,
  Textarea,
} from '@/app/components/ui';
import { MAX_REASON, periodText, type RenewalState } from '@lib/agreement-renewal';
import type { Agreement } from '@lib/agreements';
import { renewAgreementNow } from './agreementsApi';

/**
 * The dialog.
 *
 * @param props - `open` / `onOpenChange`; the renewal `state` (for the next period); `onRenewed`,
 *   called with the successor draft.
 * @returns The dialog.
 */
export function RenewDialog({
  open,
  onOpenChange,
  state,
  onRenewed,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  state: RenewalState;
  onRenewed: (successor: Agreement) => void;
}) {
  const [reason, setReason] = React.useState('');
  const [failure, setFailure] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);

  React.useEffect(() => {
    if (open) {
      setReason('');
      setFailure(null);
      setBusy(false);
    }
  }, [open]);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setFailure(null);
    const answer = await renewAgreementNow(state.agreement_id, reason.trim() || undefined);
    setBusy(false);
    if (!answer.ok) {
      setFailure(answer.message);
      return;
    }
    onRenewed(answer.agreement);
    onOpenChange(false);
  };

  const period = state.next_period
    ? periodText(state.next_period.start, state.next_period.end)
    : null;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid="agr-renew-dialog">
        <form onSubmit={submit} noValidate className="agr-dialog-form">
          <DialogHeader>
            <DialogTitle>Renew agreement</DialogTitle>
            <DialogDescription>
              {period
                ? `A draft for ${period} is created from this agreement, to negotiate and sign again.`
                : 'A draft is created from this agreement, to negotiate and sign again. Set its dates on the draft.'}
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="agr-dialog-body">
            {failure ? (
              <Alert variant="danger" data-testid="agr-renew-failure">
                {failure}
              </Alert>
            ) : null}
            <p className="agr-note">
              The draft copies the title, parties, terms, legal text and data sharing. This
              agreement stays in effect until it ends.
            </p>
            <FormField
              label="Reason"
              htmlFor="agr-renew-reason"
              helperText="Optional: what the renegotiation is about."
            >
              <Textarea
                id="agr-renew-reason"
                rows={3}
                value={reason}
                maxLength={MAX_REASON}
                onChange={(event) => setReason(event.target.value)}
                data-testid="agr-renew-reason"
              />
            </FormField>
          </DialogBody>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={busy}
              title={busy ? 'Creating the renewal draft…' : undefined}
              data-testid="agr-renew-confirm"
            >
              Create renewal draft
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
