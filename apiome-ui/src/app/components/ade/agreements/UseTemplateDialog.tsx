'use client';

/**
 * The **Use template** dialog of the template gallery — CAG-1.3 (#6977).
 *
 * One field per placeholder of the template (`{{provider_name}}` → **Provider name**), required
 * when the placeholder has no default and showing the default otherwise; an optional title in
 * place of the template's; and optional effective dates. **Create draft** creates a draft
 * agreement with every placeholder filled — its terms, parties and legal text all stay editable —
 * and hands it to `onCreated`. A required field left blank is named before anything is sent;
 * REST checks again and the fields it names are marked.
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
} from '@/app/components/ui';
import {
  countOf,
  missingValues,
  variablesToSend,
  type AgreementTemplate,
} from '@lib/agreement-templates';
import type { Agreement } from '@lib/agreements';
import { createFromTemplate } from './agreementsApi';

/**
 * The dialog.
 *
 * @param props - The template to use (`null` closes the dialog), `onOpenChange`, and `onCreated`
 *   with the new draft.
 * @returns The dialog.
 */
export function UseTemplateDialog({
  template,
  onOpenChange,
  onCreated,
}: {
  template: AgreementTemplate | null;
  onOpenChange: (open: boolean) => void;
  onCreated: (agreement: Agreement) => void;
}) {
  const [values, setValues] = React.useState<Record<string, string>>({});
  const [title, setTitle] = React.useState('');
  const [start, setStart] = React.useState('');
  const [end, setEnd] = React.useState('');
  const [flagged, setFlagged] = React.useState<string[]>([]);
  const [failure, setFailure] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);

  React.useEffect(() => {
    setValues({});
    setTitle('');
    setStart('');
    setEnd('');
    setFlagged([]);
    setFailure(null);
    setBusy(false);
  }, [template]);

  if (!template) return null;

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    const missing = missingValues(template, values);
    setFlagged(missing);
    if (missing.length) {
      setFailure('Fill in the fields marked as required.');
      return;
    }
    setFailure(null);
    setBusy(true);
    const answer = await createFromTemplate(template.id, {
      variables: variablesToSend(values),
      ...(title.trim() ? { title: title.trim() } : {}),
      ...(start ? { effective_start: start } : {}),
      ...(end ? { effective_end: end } : {}),
    });
    setBusy(false);
    if (answer.ok) {
      onCreated(answer.agreement);
      return;
    }
    setFlagged(answer.names ?? []);
    setFailure(answer.message);
  };

  return (
    <Dialog open onOpenChange={onOpenChange}>
      <DialogContent size="lg" data-testid="agr-use-dialog">
        <form onSubmit={submit} noValidate className="agr-dialog-form">
          <DialogHeader>
            <DialogTitle>Use “{template.name}”</DialogTitle>
            <DialogDescription>
              The draft starts with {countOf(template.terms.length, 'clause')}
              {template.legal_text ? ' and the legal text' : ''}; everything stays editable.
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="agr-dialog-body">
            {failure ? (
              <Alert variant="danger" data-testid="agr-use-failure">
                {failure}
              </Alert>
            ) : null}
            {template.placeholders.length ? (
              <fieldset className="agr-fieldset" data-testid="agr-use-fields">
                <legend className="agr-legend">Fill in the template</legend>
                <div className="agr-dialog-grid">
                  {template.placeholders.map((placeholder) => {
                    const id = `agr-use-${placeholder.name}`;
                    const fallback = placeholder.default?.trim();
                    return (
                      <FormField
                        key={placeholder.name}
                        label={placeholder.label}
                        htmlFor={id}
                        required={!fallback}
                        helperText={
                          fallback
                            ? `Optional; “${fallback}” when left blank.`
                            : (placeholder.description ?? undefined)
                        }
                        error={flagged.includes(placeholder.name) ? 'Required.' : undefined}
                      >
                        <Input
                          id={id}
                          value={values[placeholder.name] ?? ''}
                          maxLength={500}
                          aria-required={!fallback || undefined}
                          onChange={(event) =>
                            setValues((was) => ({ ...was, [placeholder.name]: event.target.value }))
                          }
                          data-testid={id}
                        />
                      </FormField>
                    );
                  })}
                </div>
              </fieldset>
            ) : null}
            <FormField
              label="Title"
              htmlFor="agr-use-title"
              helperText="Optional; made from the template’s title when left blank."
            >
              <Input
                id="agr-use-title"
                value={title}
                maxLength={200}
                onChange={(event) => setTitle(event.target.value)}
                data-testid="agr-use-title"
              />
            </FormField>
            <div className="agr-dialog-grid">
              <FormField label="In effect from" htmlFor="agr-use-start">
                <Input
                  id="agr-use-start"
                  type="date"
                  value={start}
                  onChange={(event) => setStart(event.target.value)}
                  data-testid="agr-use-start"
                />
              </FormField>
              <FormField label="In effect until" htmlFor="agr-use-end">
                <Input
                  id="agr-use-end"
                  type="date"
                  value={end}
                  min={start || undefined}
                  onChange={(event) => setEnd(event.target.value)}
                  data-testid="agr-use-end"
                />
              </FormField>
            </div>
          </DialogBody>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={busy}
              title={busy ? 'Creating the draft…' : undefined}
              data-testid="agr-use-create"
            >
              Create draft
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
