'use client';

/**
 * A consumer party's step on a data recall notice — CAG-2.5 (#6985): **Acknowledge recall** or
 * **Confirm deletion**. The consumer parties are names on the agreement, not users, so whoever
 * records the step chooses which consumer party it is for; confirming the deletion takes an
 * optional link to the evidence (a deletion certificate, a ticket) and also acknowledges the recall
 * when nobody had.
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
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Textarea,
} from '@/app/components/ui';
import {
  MAX_TEXT,
  checkRecallStep,
  formatRecallDay,
  toRecallStepBody,
  type RecallNotice,
  type RecallStep,
  type RecallStepForm,
} from '@lib/agreement-recall';
import { recordRecallStep } from './agreementsApi';

/** The dialog's words for each step. */
const STEP_WORDS: Readonly<Record<RecallStep, { title: string; action: string; lead: string }>> = {
  acknowledge: {
    title: 'Acknowledge recall',
    action: 'Record acknowledgement',
    lead: 'The consumer party received the recall and will delete or return the data.',
  },
  confirm: {
    title: 'Confirm deletion',
    action: 'Confirm deletion',
    lead: 'The consumer party deleted or returned every copy of the data shared under the revoked consent.',
  },
};

/**
 * The dialog.
 *
 * @param props - The agreement's id and consumer parties; the notice and step (`null` when
 *   closed); `onOpenChange`; `onDone`, called with the notice after the step.
 * @returns The dialog.
 */
export function RecallStepDialog({
  agreementId,
  consumers,
  target,
  onOpenChange,
  onDone,
}: {
  agreementId: string;
  consumers: readonly string[];
  target: { notice: RecallNotice; step: RecallStep } | null;
  onOpenChange: (open: boolean) => void;
  onDone: (notice: RecallNotice) => void;
}) {
  const [form, setForm] = React.useState<RecallStepForm>({ party: '', note: '', evidence: '' });
  const [tried, setTried] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [failure, setFailure] = React.useState<string | null>(null);

  React.useEffect(() => {
    const preset =
      target?.notice.acknowledged_party ?? (consumers.length === 1 ? consumers[0] : '');
    setForm({ party: preset ?? '', note: '', evidence: '' });
    setTried(false);
    setFailure(null);
  }, [target, consumers]);

  const step = target?.step ?? 'acknowledge';
  const words = STEP_WORDS[step];
  const problems = checkRecallStep(form, consumers);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setTried(true);
    if (!target || Object.keys(problems).length) return;
    setBusy(true);
    setFailure(null);
    const answer = await recordRecallStep(
      agreementId,
      target.notice,
      step,
      toRecallStepBody(step, form),
    );
    setBusy(false);
    if (!answer.ok) {
      setFailure(answer.message);
      return;
    }
    onDone(answer.notice);
  };

  return (
    <Dialog open={target !== null} onOpenChange={onOpenChange}>
      <DialogContent data-testid="agr-recall-step-dialog">
        <form onSubmit={submit} noValidate className="agr-dialog-form">
          <DialogHeader>
            <DialogTitle>{words.title}</DialogTitle>
            <DialogDescription>
              {target
                ? `${target.notice.class_name} data shared under ${target.notice.granting_party}'s consent · due ${formatRecallDay(target.notice.deadline_at)}`
                : ''}
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="agr-dialog-body">
            <p className="agr-note">{words.lead}</p>
            {failure ? (
              <Alert variant="danger" data-testid="agr-recall-step-failure">
                {failure}
              </Alert>
            ) : null}
            <FormField
              label="Consumer party"
              htmlFor="agr-recall-party"
              required
              helperText="Who this is recorded for. You are kept in the audit trail as the person who recorded it."
              error={tried ? problems.party : undefined}
            >
              <Select
                value={form.party}
                onValueChange={(party) => setForm((prev) => ({ ...prev, party }))}
              >
                <SelectTrigger id="agr-recall-party" data-testid="agr-recall-party">
                  <SelectValue placeholder="Choose a consumer party" />
                </SelectTrigger>
                <SelectContent>
                  {consumers.map((name) => (
                    <SelectItem key={name} value={name}>
                      {name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </FormField>
            {step === 'confirm' ? (
              <FormField
                label="Evidence link"
                htmlFor="agr-recall-evidence"
                helperText="Optional: a deletion certificate or a ticket, http or https."
                error={tried ? problems.evidence : undefined}
              >
                <Input
                  id="agr-recall-evidence"
                  type="url"
                  maxLength={2048}
                  value={form.evidence}
                  onChange={(event) =>
                    setForm((prev) => ({ ...prev, evidence: event.target.value }))
                  }
                  data-testid="agr-recall-evidence"
                />
              </FormField>
            ) : null}
            <FormField
              label="Note"
              htmlFor="agr-recall-note"
              helperText="Optional. Kept with the step."
              error={tried ? problems.note : undefined}
            >
              <Textarea
                id="agr-recall-note"
                rows={2}
                maxLength={MAX_TEXT}
                value={form.note}
                onChange={(event) => setForm((prev) => ({ ...prev, note: event.target.value }))}
                data-testid="agr-recall-note"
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
              title={busy ? 'Recording…' : undefined}
              data-testid="agr-recall-step-submit"
            >
              {words.action}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
