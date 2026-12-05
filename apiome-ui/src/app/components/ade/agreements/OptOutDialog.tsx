'use client';

/**
 * The **Opt out** dialog of an agreement's Renewal tab — CAG-2.3 (#6983).
 *
 * Records, on a provider's or consumer's behalf, that they do not want the agreement renewed
 * automatically: the scheduled renewal is closed (or, before one is scheduled, the end date is
 * marked so it never is) and the agreement ends on its end date. The people on the agreement are
 * emailed. Observers cannot opt out, so only providers and consumers are offered.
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
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Textarea,
} from '@/app/components/ui';
import { MAX_REASON, formatRenewalDay, type RenewalState } from '@lib/agreement-renewal';
import { optOutOfRenewal } from './agreementsApi';

/**
 * The dialog.
 *
 * @param props - `open` / `onOpenChange`; the renewal `state` (parties, end date); `onOptedOut`,
 *   called with the state after the opt-out.
 * @returns The dialog.
 */
export function OptOutDialog({
  open,
  onOpenChange,
  state,
  onOptedOut,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  state: RenewalState;
  onOptedOut: (next: RenewalState) => void;
}) {
  const [party, setParty] = React.useState('');
  const [reason, setReason] = React.useState('');
  const [tried, setTried] = React.useState(false);
  const [failure, setFailure] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);

  React.useEffect(() => {
    if (open) {
      setParty('');
      setReason('');
      setTried(false);
      setFailure(null);
      setBusy(false);
    }
  }, [open]);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setTried(true);
    if (!party) return;
    setBusy(true);
    setFailure(null);
    const answer = await optOutOfRenewal(state.agreement_id, party, reason.trim() || undefined);
    setBusy(false);
    if (!answer.ok) {
      setFailure(answer.message);
      return;
    }
    onOptedOut(answer.state);
    onOpenChange(false);
  };

  const until = state.current?.status === 'scheduled' ? state.current.opt_out_until : null;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid="agr-opt-out-dialog">
        <form onSubmit={submit} noValidate className="agr-dialog-form">
          <DialogHeader>
            <DialogTitle>Opt out of renewal</DialogTitle>
            <DialogDescription>
              {`The agreement is not renewed and ends on ${formatRenewalDay(state.effective_end)}. Everyone on it is emailed.`}
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="agr-dialog-body">
            {failure ? (
              <Alert variant="danger" data-testid="agr-opt-out-failure">
                {failure}
              </Alert>
            ) : null}
            {until ? (
              <p className="agr-note" data-testid="agr-opt-out-until">
                {`The window to opt out closes after ${formatRenewalDay(until)}.`}
              </p>
            ) : null}
            <FormField
              label="Party opting out"
              htmlFor="agr-opt-out-party"
              required
              error={tried && !party ? 'Choose the party opting out.' : undefined}
            >
              <Select value={party} onValueChange={setParty}>
                <SelectTrigger id="agr-opt-out-party" data-testid="agr-opt-out-party">
                  <SelectValue placeholder="Choose a provider or consumer" />
                </SelectTrigger>
                <SelectContent>
                  {state.opt_out_parties.map((name) => (
                    <SelectItem key={name} value={name}>
                      {name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </FormField>
            <FormField label="Reason" htmlFor="agr-opt-out-reason" helperText="Optional.">
              <Textarea
                id="agr-opt-out-reason"
                rows={3}
                value={reason}
                maxLength={MAX_REASON}
                onChange={(event) => setReason(event.target.value)}
                data-testid="agr-opt-out-reason"
              />
            </FormField>
          </DialogBody>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button
              type="submit"
              variant="danger"
              disabled={busy}
              title={busy ? 'Recording the opt-out…' : undefined}
              data-testid="agr-opt-out-confirm"
            >
              Opt out
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
