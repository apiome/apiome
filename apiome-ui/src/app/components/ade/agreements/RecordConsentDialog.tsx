'use client';

/**
 * The **Record consent** dialog of an agreement's Consent tab — CAG-2.2 (#6982).
 *
 * Records one consent grant for a class the agreement shares: the shared class, who granted it (an
 * organization or a data subject, with an optional outside reference such as a CRM id), how it was
 * collected, the day it was granted (today when left empty), an optional expiry, links to the
 * evidence (one per line) and a note. The form is checked before it is sent
 * (`checkConsentForm`); REST checks the rest. A grant is never edited afterwards — the log is
 * append-only — so the dialog says so.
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
  COLLECTION_METHODS,
  COLLECTION_METHOD_IDS,
  PARTY_KINDS,
  PARTY_KIND_IDS,
  checkConsentForm,
  consentClassLine,
  toConsentBody,
  type CollectionMethod,
  type ConsentClass,
  type ConsentForm,
  type ConsentGrantDetail,
  type GrantingPartyKind,
} from '@lib/agreement-consent';
import { recordConsentGrant } from './agreementsApi';

/** Today as `YYYY-MM-DD` in UTC — the day every consent date counts from. */
export function utcToday(): string {
  return new Date().toISOString().slice(0, 10);
}

/**
 * An empty form, on the first available class.
 *
 * @param classes - The agreement's shared classes.
 * @param preset - A class to start on (e.g. the one being renewed).
 * @returns The form.
 */
function emptyForm(classes: readonly ConsentClass[], preset?: string | null): ConsentForm {
  const ids = classes.map((row) => row.class_schema_id).filter(Boolean) as string[];
  return {
    classSchemaId: preset && ids.includes(preset) ? preset : (ids[0] ?? ''),
    party: '',
    kind: 'organization',
    reference: '',
    method: 'explicit_opt_in',
    grantedOn: '',
    expiresOn: '',
    evidence: '',
    note: '',
  };
}

/**
 * The dialog.
 *
 * @param props - `open` / `onOpenChange`; the agreement's id; its shared `classes`; an optional
 *   `preset` class; `onRecorded`, called with the new grant.
 * @returns The dialog.
 */
export function RecordConsentDialog({
  open,
  onOpenChange,
  agreementId,
  classes,
  preset,
  onRecorded,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  agreementId: string;
  classes: readonly ConsentClass[];
  preset?: string | null;
  onRecorded: (grant: ConsentGrantDetail) => void;
}) {
  const [form, setForm] = React.useState<ConsentForm>(() => emptyForm(classes, preset));
  const [tried, setTried] = React.useState(false);
  const [failure, setFailure] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);

  React.useEffect(() => {
    if (open) {
      setForm(emptyForm(classes, preset));
      setTried(false);
      setFailure(null);
      setBusy(false);
    }
  }, [open, classes, preset]);

  const today = utcToday();
  const problems = checkConsentForm(form, today);
  const shown = tried ? problems : {};
  const set = <K extends keyof ConsentForm>(key: K, value: ConsentForm[K]) =>
    setForm((before) => ({ ...before, [key]: value }));

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setTried(true);
    if (Object.keys(problems).length) return;
    setBusy(true);
    setFailure(null);
    const answer = await recordConsentGrant(agreementId, toConsentBody(form, today));
    setBusy(false);
    if (!answer.ok) {
      setFailure(answer.message);
      return;
    }
    onRecorded(answer.grant);
    onOpenChange(false);
  };

  const choosable = classes.filter((row) => row.class_schema_id);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid="agr-consent-record-dialog">
        <form onSubmit={submit} noValidate className="agr-dialog-form">
          <DialogHeader>
            <DialogTitle>Record consent</DialogTitle>
            <DialogDescription>
              The grant joins the consent log as it is: it is never edited, only revoked.
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="agr-dialog-body">
            {failure ? (
              <Alert variant="danger" data-testid="agr-consent-record-failure">
                {failure}
              </Alert>
            ) : null}
            <FormField
              label="Shared class"
              htmlFor="agr-consent-class"
              required
              error={shown.classSchemaId}
            >
              <Select
                value={form.classSchemaId}
                onValueChange={(value) => set('classSchemaId', value)}
              >
                <SelectTrigger id="agr-consent-class" data-testid="agr-consent-class">
                  <SelectValue placeholder="Choose a class" />
                </SelectTrigger>
                <SelectContent>
                  {choosable.map((row) => (
                    <SelectItem key={row.class_schema_id!} value={row.class_schema_id!}>
                      {consentClassLine(row)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </FormField>
            <div className="agr-dialog-grid">
              <FormField
                label="Granting party"
                htmlFor="agr-consent-party"
                required
                error={shown.party}
              >
                <Input
                  id="agr-consent-party"
                  value={form.party}
                  maxLength={255}
                  onChange={(event) => set('party', event.target.value)}
                  data-testid="agr-consent-party"
                />
              </FormField>
              <FormField label="Party type" htmlFor="agr-consent-kind">
                <Select
                  value={form.kind}
                  onValueChange={(value) => set('kind', value as GrantingPartyKind)}
                >
                  <SelectTrigger id="agr-consent-kind" data-testid="agr-consent-kind">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {PARTY_KIND_IDS.map((id) => (
                      <SelectItem key={id} value={id}>
                        {PARTY_KINDS[id]}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </FormField>
              <FormField
                label="Reference"
                htmlFor="agr-consent-reference"
                helperText="Optional, e.g. a CRM or customer id."
              >
                <Input
                  id="agr-consent-reference"
                  value={form.reference}
                  maxLength={255}
                  onChange={(event) => set('reference', event.target.value)}
                  data-testid="agr-consent-reference"
                />
              </FormField>
              <FormField label="Collection method" htmlFor="agr-consent-method">
                <Select
                  value={form.method}
                  onValueChange={(value) => set('method', value as CollectionMethod)}
                >
                  <SelectTrigger id="agr-consent-method" data-testid="agr-consent-method">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {COLLECTION_METHOD_IDS.map((id) => (
                      <SelectItem key={id} value={id}>
                        {COLLECTION_METHODS[id]}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </FormField>
              <FormField
                label="Granted on"
                htmlFor="agr-consent-granted"
                helperText="Today when left empty."
                error={shown.grantedOn}
              >
                <Input
                  id="agr-consent-granted"
                  type="date"
                  value={form.grantedOn}
                  max={today}
                  onChange={(event) => set('grantedOn', event.target.value)}
                  data-testid="agr-consent-granted"
                />
              </FormField>
              <FormField
                label="Expires on"
                htmlFor="agr-consent-expires"
                helperText="Never when left empty."
                error={shown.expiresOn}
              >
                <Input
                  id="agr-consent-expires"
                  type="date"
                  value={form.expiresOn}
                  onChange={(event) => set('expiresOn', event.target.value)}
                  data-testid="agr-consent-expires"
                />
              </FormField>
            </div>
            <FormField
              label="Evidence links"
              htmlFor="agr-consent-evidence"
              helperText="One link per line: a signed form, a confirming email. Up to 10."
              error={shown.evidence}
            >
              <Textarea
                id="agr-consent-evidence"
                rows={3}
                value={form.evidence}
                onChange={(event) => set('evidence', event.target.value)}
                data-testid="agr-consent-evidence"
              />
            </FormField>
            <FormField label="Note" htmlFor="agr-consent-note" helperText="Optional.">
              <Textarea
                id="agr-consent-note"
                rows={2}
                value={form.note}
                maxLength={1000}
                onChange={(event) => set('note', event.target.value)}
                data-testid="agr-consent-note"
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
              title={busy ? 'Recording the consent…' : undefined}
              data-testid="agr-consent-record-save"
            >
              Record consent
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
