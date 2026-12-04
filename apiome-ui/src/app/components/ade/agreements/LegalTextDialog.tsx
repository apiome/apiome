'use client';

/**
 * The **Edit legal text** dialog of an agreement's Preview — CAG-1.3 (#6977).
 *
 * One text area holding the agreement's legal text, paragraphs separated by a blank line; a draft
 * made from a template starts with the template's. **Save text** writes it against the version the
 * page read, so a save over someone else's edit is refused (`412`) and says to reload; an emptied
 * text area clears it. Only a draft is edited (the Preview shows the button for drafts only).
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
import { MAX_LEGAL_TEXT } from '@lib/agreement-templates';
import type { Agreement } from '@lib/agreements';
import { saveAgreementLegalText } from './agreementsApi';

/**
 * The dialog.
 *
 * @param props - `open`, `onOpenChange`, the agreement, and `onSaved` with the agreement at its
 *   new version.
 * @returns The dialog.
 */
export function LegalTextDialog({
  open,
  onOpenChange,
  agreement,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  agreement: Agreement;
  onSaved: (agreement: Agreement) => void;
}) {
  const [text, setText] = React.useState('');
  const [failure, setFailure] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);

  React.useEffect(() => {
    if (open) {
      setText(agreement.legal_text ?? '');
      setFailure(null);
      setBusy(false);
    }
  }, [open, agreement]);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setFailure(null);
    const answer = await saveAgreementLegalText(agreement.id, text, agreement.version);
    setBusy(false);
    if (answer.ok) {
      onSaved(answer.agreement);
      onOpenChange(false);
    } else if (answer.status === 412) {
      setFailure('Someone else changed this agreement. Close this dialog and reload the page.');
    } else {
      setFailure(answer.message);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="lg" data-testid="agr-legal-dialog">
        <form onSubmit={submit} noValidate className="agr-dialog-form">
          <DialogHeader>
            <DialogTitle>Edit legal text</DialogTitle>
            <DialogDescription>
              Separate paragraphs with a blank line. Saving writes a new version.
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="agr-dialog-body">
            {failure ? (
              <Alert variant="danger" data-testid="agr-legal-failure">
                {failure}
              </Alert>
            ) : null}
            <FormField label="Legal text" htmlFor="agr-legal-text">
              <Textarea
                id="agr-legal-text"
                className="agr-legal-text"
                rows={16}
                value={text}
                maxLength={MAX_LEGAL_TEXT}
                onChange={(event) => setText(event.target.value)}
                data-testid="agr-legal-text"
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
              title={busy ? 'Saving the legal text…' : undefined}
              data-testid="agr-legal-save"
            >
              Save text
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
