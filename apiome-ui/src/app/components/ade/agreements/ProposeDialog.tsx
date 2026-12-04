'use client';

/**
 * The **Propose changes** dialog of the Negotiate tab — CAG-1.4 (#6978): the current terms beside
 * the proposed ones, a summary saying what changes and why, and **Send proposal**. Sending writes
 * the proposal as the agreement's next version, so every party is asked to approve again — the
 * dialog says so before anything is sent.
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
import { MAX_SUMMARY, diffAgreement } from '@lib/agreement-negotiation';
import type { Agreement, AgreementTerm } from '@lib/agreements';
import { AgreementDiffView } from './AgreementDiffView';
import { proposeTerms } from './agreementsApi';

/**
 * The dialog.
 *
 * @param props - `agreement` as the page read it; `terms`, the proposed list (`null` closes the
 *   dialog); `onOpenChange`; `onProposed` with the agreement at its new version; `onStale` when
 *   someone else changed the agreement first.
 * @returns The dialog.
 */
export function ProposeDialog({
  agreement,
  terms,
  onOpenChange,
  onProposed,
  onStale,
}: {
  agreement: Agreement;
  terms: AgreementTerm[] | null;
  onOpenChange: (open: boolean) => void;
  onProposed: (agreement: Agreement) => void;
  onStale: () => void;
}) {
  const open = terms !== null;
  const [summary, setSummary] = React.useState('');
  const [failure, setFailure] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);

  React.useEffect(() => {
    if (open) {
      setSummary('');
      setFailure(null);
      setBusy(false);
    }
  }, [open]);

  const diff = React.useMemo(
    () =>
      diffAgreement(agreement, {
        ...agreement,
        terms: terms ?? agreement.terms,
      }),
    [agreement, terms],
  );

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!terms) return;
    setBusy(true);
    setFailure(null);
    const answer = await proposeTerms(agreement.id, terms, agreement.version, summary);
    setBusy(false);
    if (answer.ok) {
      onProposed(answer.agreement);
      onOpenChange(false);
    } else if (answer.status === 412) {
      onStale();
      onOpenChange(false);
    } else {
      setFailure(answer.message);
    }
  };

  const nothing = !diff.changed;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="lg" data-testid="agn-propose-dialog">
        <form onSubmit={submit} noValidate className="agr-dialog-form">
          <DialogHeader>
            <DialogTitle>Propose changes</DialogTitle>
            <DialogDescription>
              Sending writes version {agreement.version + 1}. Approvals of version{' '}
              {agreement.version} do not carry over: every party approves again.
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="agr-dialog-body">
            {failure ? (
              <Alert variant="danger" data-testid="agn-propose-failure">
                {failure}
              </Alert>
            ) : null}
            <AgreementDiffView
              diff={diff}
              beforeLabel={`Current (version ${agreement.version})`}
              afterLabel="Proposed"
              caption="Current terms compared with the proposed terms"
              idPrefix="agn-propose-diff"
            />
            <FormField
              label="Summary"
              htmlFor="agn-propose-summary"
              helperText="What changes and why. The other participants read it in the email and the history."
            >
              <Textarea
                id="agn-propose-summary"
                rows={3}
                value={summary}
                maxLength={MAX_SUMMARY}
                onChange={(event) => setSummary(event.target.value)}
                data-testid="agn-propose-summary"
              />
            </FormField>
          </DialogBody>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={busy || nothing}
              title={
                nothing
                  ? 'The proposal is the same as the current terms.'
                  : busy
                    ? 'Sending the proposal…'
                    : undefined
              }
              data-testid="agn-propose-send"
            >
              Send proposal
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
