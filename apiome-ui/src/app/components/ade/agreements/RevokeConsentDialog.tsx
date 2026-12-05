'use client';

/**
 * **Revoke consent** — CAG-2.5 (#6985), Consent Revocation & Data Recall.
 *
 * A confirm (Radix `AlertDialog`) that says what revoking sets off before it happens: the revocation
 * is kept in the consent log with the mandatory **Reason for revoking**; the consumer parties are
 * sent a data recall notice with a **Deletion deadline** (30 days by default); and, when the grant is
 * the class's last active consent, the class's sharing is suspended and the agreement becomes
 * **Partially active** (or **Terminated** when nothing valid is left). Opened from a grant's dialog
 * and from `/ade/dashboard/agreements/[id]/consent/revoke?grant=<id>`.
 */

import * as React from 'react';
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/app/components/ui/AlertDialog';
import { Alert, Button, FormField, Input, Textarea } from '@/app/components/ui';
import { consentClassLine } from '@lib/agreement-consent';
import {
  DEFAULT_DEADLINE_DAYS,
  MAX_DEADLINE_DAYS,
  MAX_TEXT,
  checkRevokeForm,
  deadlineFromNow,
  type ConsentRevocation,
  type RevokeForm,
} from '@lib/agreement-recall';
import { revokeConsentGrant } from './agreementsApi';

/** What the dialog needs to know about the grant it revokes. */
export interface RevokeTarget {
  id: string;
  granting_party: string;
  project_slug: string;
  version_label: string;
  class_name: string;
}

/**
 * The dialog.
 *
 * @param props - The agreement's id and its consumer parties; the grant to revoke (`grant`, `null`
 *   when closed); `onOpenChange`; `onRevoked`, called with REST's answer after the revocation.
 * @returns The dialog.
 */
export function RevokeConsentDialog({
  agreementId,
  consumers,
  grant,
  onOpenChange,
  onRevoked,
}: {
  agreementId: string;
  consumers: readonly string[];
  grant: RevokeTarget | null;
  onOpenChange: (open: boolean) => void;
  onRevoked: (revocation: ConsentRevocation) => void;
}) {
  const [form, setForm] = React.useState<RevokeForm>({
    reason: '',
    days: String(DEFAULT_DEADLINE_DAYS),
  });
  const [tried, setTried] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [failure, setFailure] = React.useState<string | null>(null);
  // The time the deadline preview counts from, taken when the dialog opens (not during render).
  const [openedAt, setOpenedAt] = React.useState(() => Date.now());

  React.useEffect(() => {
    setForm({ reason: '', days: String(DEFAULT_DEADLINE_DAYS) });
    setTried(false);
    setFailure(null);
    setOpenedAt(Date.now());
  }, [grant?.id]);

  const problems = checkRevokeForm(form);
  const due = deadlineFromNow(Number(form.days), openedAt);
  const recipients = consumers.length ? consumers.join(', ') : 'the consumer parties';

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setTried(true);
    if (!grant || Object.keys(problems).length) return;
    setBusy(true);
    setFailure(null);
    const answer = await revokeConsentGrant(
      agreementId,
      grant.id,
      form.reason.trim(),
      Number(form.days),
    );
    setBusy(false);
    if (!answer.ok) {
      setFailure(answer.message);
      return;
    }
    onRevoked(answer.revocation);
  };

  return (
    <AlertDialog open={grant !== null} onOpenChange={onOpenChange}>
      <AlertDialogContent size="default" data-testid="agr-revoke-dialog">
        <form onSubmit={submit} noValidate className="agr-dialog-form">
          <AlertDialogHeader>
            <AlertDialogTitle>Revoke consent?</AlertDialogTitle>
            <AlertDialogDescription>
              {grant
                ? `${grant.granting_party}'s consent to share ${consentClassLine(grant)}.`
                : 'Reading the grant…'}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <div className="agr-dialog-body agk-revoke">
            <ul className="agk-revoke__effects" data-testid="agr-revoke-effects">
              <li>
                The revocation is kept in the consent log with your reason. It cannot be undone.
              </li>
              <li>
                A data recall notice asks {recipients} to delete or return the data shared under
                this consent and confirm it by the deadline.
              </li>
              <li>
                If no other active consent covers the class, its sharing is suspended and the
                agreement becomes Partially active.
              </li>
            </ul>
            {failure ? (
              <Alert variant="danger" data-testid="agr-revoke-failure">
                {failure}
              </Alert>
            ) : null}
            <FormField
              label="Reason for revoking"
              htmlFor="agr-revoke-reason"
              required
              helperText="Kept in the consent log, the recall notice and the exported audit trail."
              error={tried ? problems.reason : undefined}
            >
              <Textarea
                id="agr-revoke-reason"
                rows={3}
                maxLength={MAX_TEXT}
                value={form.reason}
                onChange={(event) => setForm((prev) => ({ ...prev, reason: event.target.value }))}
                data-testid="agr-revoke-reason"
              />
            </FormField>
            <FormField
              label="Deletion deadline (days)"
              htmlFor="agr-revoke-days"
              required
              helperText={`Due ${due}. Not confirmed by then, the recall is escalated to the workspace administrators.`}
              error={tried ? problems.days : undefined}
            >
              <Input
                id="agr-revoke-days"
                type="number"
                inputMode="numeric"
                min={1}
                max={MAX_DEADLINE_DAYS}
                className="agk-revoke__days"
                value={form.days}
                onChange={(event) => setForm((prev) => ({ ...prev, days: event.target.value }))}
                data-testid="agr-revoke-days"
              />
            </FormField>
          </div>
          <AlertDialogFooter>
            <AlertDialogCancel type="button">Keep consent</AlertDialogCancel>
            <Button
              type="submit"
              variant="danger"
              disabled={busy || !grant}
              title={busy ? 'Revoking the consent…' : undefined}
              data-testid="agr-revoke-confirm"
            >
              Revoke and send recall
            </Button>
          </AlertDialogFooter>
        </form>
      </AlertDialogContent>
    </AlertDialog>
  );
}
