'use client';

/**
 * The **Save as template** dialog of an agreement's page — CAG-1.3 (#6977).
 *
 * Saves the agreement's title, parties, terms and legal text as a custom template that only this
 * workspace sees: a name (unique in the workspace), a category, an optional summary for its card,
 * and **Replace party names with placeholders** (on by default) so the template can be used between
 * other organizations — `Acme` becomes `{{provider_name}}` wherever it appears. On success it says
 * so and links to the gallery.
 */

import * as React from 'react';
import Link from 'next/link';
import {
  Alert,
  Button,
  Checkbox,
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
  AGREEMENT_TEMPLATES_ROUTE,
  TEMPLATE_CATEGORIES,
  TEMPLATE_CATEGORY_IDS,
  type AgreementTemplate,
  type TemplateCategory,
} from '@lib/agreement-templates';
import type { Agreement } from '@lib/agreements';
import { saveAsTemplate } from './agreementsApi';

/**
 * The dialog.
 *
 * @param props - `open`, `onOpenChange` and the agreement to save.
 * @returns The dialog.
 */
export function SaveAsTemplateDialog({
  open,
  onOpenChange,
  agreement,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  agreement: Agreement;
}) {
  const [name, setName] = React.useState('');
  const [category, setCategory] = React.useState<TemplateCategory>('api');
  const [summary, setSummary] = React.useState('');
  const [replaceNames, setReplaceNames] = React.useState(true);
  const [tried, setTried] = React.useState(false);
  const [failure, setFailure] = React.useState<string | null>(null);
  const [saved, setSaved] = React.useState<AgreementTemplate | null>(null);
  const [busy, setBusy] = React.useState(false);

  React.useEffect(() => {
    if (open) {
      setName(agreement.title.slice(0, 120));
      setCategory('api');
      setSummary('');
      setReplaceNames(true);
      setTried(false);
      setFailure(null);
      setSaved(null);
      setBusy(false);
    }
  }, [open, agreement]);

  const nameProblem = name.trim() ? undefined : 'Give the template a name.';

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setTried(true);
    if (nameProblem) return;
    setBusy(true);
    setFailure(null);
    const answer = await saveAsTemplate(agreement.id, {
      name: name.trim(),
      category,
      ...(summary.trim() ? { summary: summary.trim() } : {}),
      replace_party_names: replaceNames,
    });
    setBusy(false);
    if (answer.ok) setSaved(answer.template);
    else setFailure(answer.message);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid="agr-save-tpl-dialog">
        <form onSubmit={submit} noValidate className="agr-dialog-form">
          <DialogHeader>
            <DialogTitle>Save as template</DialogTitle>
            <DialogDescription>
              Its terms and legal text become a template only this workspace sees.
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="agr-dialog-body">
            {saved ? (
              <Alert variant="success" data-testid="agr-save-tpl-done">
                Saved “{saved.name}”.{' '}
                <Link className="agr-name" href={AGREEMENT_TEMPLATES_ROUTE}>
                  Open the templates
                </Link>
              </Alert>
            ) : (
              <>
                {failure ? (
                  <Alert variant="danger" data-testid="agr-save-tpl-failure">
                    {failure}
                  </Alert>
                ) : null}
                <FormField
                  label="Template name"
                  htmlFor="agr-save-tpl-name"
                  required
                  error={tried ? nameProblem : undefined}
                >
                  <Input
                    id="agr-save-tpl-name"
                    value={name}
                    maxLength={120}
                    onChange={(event) => setName(event.target.value)}
                    data-testid="agr-save-tpl-name"
                  />
                </FormField>
                <FormField label="Category" htmlFor="agr-save-tpl-category">
                  <Select
                    value={category}
                    onValueChange={(value) => setCategory(value as TemplateCategory)}
                  >
                    <SelectTrigger id="agr-save-tpl-category" data-testid="agr-save-tpl-category">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {TEMPLATE_CATEGORY_IDS.map((id) => (
                        <SelectItem key={id} value={id}>
                          {TEMPLATE_CATEGORIES[id]}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </FormField>
                <FormField
                  label="Summary"
                  htmlFor="agr-save-tpl-summary"
                  helperText="Optional; shown on the template’s card."
                >
                  <Textarea
                    id="agr-save-tpl-summary"
                    rows={2}
                    value={summary}
                    maxLength={1000}
                    onChange={(event) => setSummary(event.target.value)}
                    data-testid="agr-save-tpl-summary"
                  />
                </FormField>
                <label className="agr-check">
                  <Checkbox
                    checked={replaceNames}
                    onCheckedChange={(checked) => setReplaceNames(checked === true)}
                    data-testid="agr-save-tpl-replace"
                  />
                  <span className="agr-choice">
                    <span>Replace party names with placeholders</span>
                    <span className="agr-note">
                      Each party’s name becomes a field to fill in, e.g. {'{{provider_name}}'}.
                    </span>
                  </span>
                </label>
              </>
            )}
          </DialogBody>
          <DialogFooter>
            {saved ? (
              <Button type="button" onClick={() => onOpenChange(false)}>
                Done
              </Button>
            ) : (
              <>
                <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
                  Cancel
                </Button>
                <Button
                  type="submit"
                  disabled={busy}
                  title={busy ? 'Saving the template…' : undefined}
                  data-testid="agr-save-tpl-save"
                >
                  Save template
                </Button>
              </>
            )}
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
