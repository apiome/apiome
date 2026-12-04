'use client';

/**
 * The approval checklist at the top of the Negotiate tab — CAG-1.4 (#6978): one row per party
 * saying whether it has approved the current version, who recorded it, and which version it last
 * approved. While the agreement is in review, **Approve for …** records a required party's approval
 * of the version on screen — the signed-in member records it on the party's behalf, and the row
 * shows who did.
 *
 * Providers and consumers must approve; an observer has no obligations and is listed without a box.
 */

import * as React from 'react';
import { CheckCircle2, Circle, Eye } from 'lucide-react';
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
import {
  MAX_NOTE,
  approvalSummary,
  formatWhen,
  partyApprovalLine,
  type ApprovalState,
  type PartyApproval,
} from '@lib/agreement-negotiation';
import { approveForParty } from './agreementsApi';

const ROLE_LABELS: Readonly<Record<PartyApproval['role'], string>> = {
  provider: 'Provider',
  consumer: 'Consumer',
  observer: 'Observer',
};

/**
 * The checklist.
 *
 * @param props - `agreementId`; the approval `state`; `onApproved` with the state after an
 *   approval; `onStale` when a proposal moved the agreement on before the approval landed.
 * @returns The section.
 */
export function ApprovalChecklist({
  agreementId,
  state,
  onApproved,
  onStale,
}: {
  agreementId: string;
  state: ApprovalState;
  onApproved: (state: ApprovalState) => void;
  onStale: () => void;
}) {
  const [approving, setApproving] = React.useState<PartyApproval | null>(null);
  const [note, setNote] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  const [failure, setFailure] = React.useState<string | null>(null);
  const inReview = state.status === 'in_review';

  const open = (row: PartyApproval) => {
    setNote('');
    setFailure(null);
    setApproving(row);
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!approving) return;
    setBusy(true);
    setFailure(null);
    const answer = await approveForParty(agreementId, approving.party, state.version, note);
    setBusy(false);
    if (answer.ok) {
      onApproved(answer.approvals);
      setApproving(null);
    } else if (answer.status === 412) {
      setApproving(null);
      onStale();
    } else {
      setFailure(answer.message);
    }
  };

  return (
    <section className="agn-section" aria-labelledby="agn-approvals-title">
      <h2 id="agn-approvals-title" className="agr-section-title">
        Approvals for version {state.version}
      </h2>
      <p className="agr-note" data-testid="agn-approvals-summary">
        {approvalSummary(state)}
      </p>
      <ul className="agn-checklist" data-testid="agn-checklist">
        {state.parties.map((row, index) => {
          const Icon = !row.required ? Eye : row.approved ? CheckCircle2 : Circle;
          return (
            <li
              key={row.party}
              className="agn-check"
              data-state={!row.required ? 'observer' : row.approved ? 'approved' : 'waiting'}
              data-testid={`agn-check-${index}`}
            >
              <Icon className="agn-check__icon" aria-hidden />
              <div className="agn-check__text">
                <p className="agn-check__party">
                  {row.party} <span className="agn-check__role">{ROLE_LABELS[row.role]}</span>
                </p>
                <p className="agr-note">{partyApprovalLine(row, state.version, formatWhen)}</p>
                {row.approved && row.note ? <p className="agn-check__note">“{row.note}”</p> : null}
              </div>
              {inReview && row.required && !row.approved ? (
                <Button
                  size="sm"
                  variant="soft"
                  onClick={() => open(row)}
                  data-testid={`agn-check-${index}-approve`}
                >
                  Approve for {row.party}
                </Button>
              ) : null}
            </li>
          );
        })}
      </ul>

      <Dialog open={approving !== null} onOpenChange={(next) => (next ? null : setApproving(null))}>
        <DialogContent data-testid="agn-approve-dialog">
          <form onSubmit={submit} noValidate className="agr-dialog-form">
            <DialogHeader>
              <DialogTitle>
                Approve version {state.version} for {approving?.party}
              </DialogTitle>
              <DialogDescription>
                You record this approval on the party’s behalf. Your name is kept with it, and it
                cannot be withdrawn. A later proposal asks every party to approve again.
              </DialogDescription>
            </DialogHeader>
            <DialogBody className="agr-dialog-body">
              {failure ? (
                <Alert variant="danger" data-testid="agn-approve-failure">
                  {failure}
                </Alert>
              ) : null}
              <FormField
                label="Note"
                htmlFor="agn-approve-note"
                helperText="Optional. For example who signed off, or under which condition."
              >
                <Textarea
                  id="agn-approve-note"
                  rows={3}
                  value={note}
                  maxLength={MAX_NOTE}
                  onChange={(event) => setNote(event.target.value)}
                  data-testid="agn-approve-note"
                />
              </FormField>
            </DialogBody>
            <DialogFooter>
              <Button type="button" variant="ghost" onClick={() => setApproving(null)}>
                Cancel
              </Button>
              <Button
                type="submit"
                disabled={busy}
                title={busy ? 'Recording the approval…' : undefined}
                data-testid="agn-approve-confirm"
              >
                Record approval
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </section>
  );
}
