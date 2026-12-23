'use client';

/**
 * The **Add clause** / **Edit clause** dialog of the SLA terms editor — CAG-1.2 (#6976).
 *
 * A `Select` for what the clause measures and its metric, a number input for the target, a
 * `Select` for the measurement window and a radio group for the breach consequence (with the
 * credit's percentage when it is a service credit), then the optional wording: a heading,
 * exclusions, what is measured and a description. The summary line under the form is built from
 * the fields as they are typed, and every field says what is wrong with it before **Save clause**
 * is pressed ({@link checkTerm}); REST checks the save again.
 */

import * as React from 'react';
import {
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
  RadioGroup,
  RadioGroupItem,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Textarea,
} from '@/app/components/ui';
import {
  BREACH_TYPES,
  BREACH_TYPE_IDS,
  TERM_TYPES,
  TERM_TYPE_IDS,
  WINDOWS,
  WINDOW_IDS,
  checkTerm,
  cleanTerm,
  newTerm,
  summarizeTerm,
  type AgreementTerm,
  type BreachType,
  type TermType,
  type TermWindow,
} from '@lib/agreements';

/** The dialog's fields as typed: numbers stay text until they are read. */
interface Draft {
  term: AgreementTerm;
  target: string;
  credit: string;
}

/**
 * The draft a dialog starts from.
 *
 * @param term - The clause being edited, or `null` for a new one.
 * @returns The draft.
 */
function startDraft(term: AgreementTerm | null): Draft {
  const start = term ?? newTerm('uptime');
  const breach = start.breach_consequence;
  return {
    term: start,
    target: String(start.target),
    credit: breach.type === 'credit' ? String(breach.credit_percent) : '10',
  };
}

/**
 * Read a typed number: blank and non-numbers are `NaN`, so {@link checkTerm} names them.
 *
 * @param text - The field's text.
 * @returns The number.
 */
function readNumber(text: string): number {
  return text.trim() === '' ? Number.NaN : Number(text);
}

/**
 * The clause a draft describes.
 *
 * @param draft - The draft.
 * @returns The clause, with the typed numbers read.
 */
function draftTerm(draft: Draft): AgreementTerm {
  const breachType = draft.term.breach_consequence.type;
  return {
    ...draft.term,
    target: readNumber(draft.target),
    breach_consequence:
      breachType === 'credit'
        ? { type: 'credit', credit_percent: readNumber(draft.credit) }
        : { type: breachType },
  };
}

/**
 * The clause dialog.
 *
 * @param props - `open` and `onOpenChange`; the clause being edited (`null` adds one); `onSave`
 *   with the finished clause; `busy` while the save runs.
 * @returns The dialog.
 */
export function TermDialog({
  open,
  onOpenChange,
  term,
  onSave,
  busy = false,
  saveLabel,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  term: AgreementTerm | null;
  onSave: (term: AgreementTerm) => void;
  busy?: boolean;
  /** The submit button's text when the clause is not saved at once (a proposal, CAG-1.4). */
  saveLabel?: string;
}) {
  const [draft, setDraft] = React.useState<Draft>(() => startDraft(term));
  const [tried, setTried] = React.useState(false);

  React.useEffect(() => {
    if (open) {
      setDraft(startDraft(term));
      setTried(false);
    }
  }, [open, term]);

  const current = draftTerm(draft);
  const problems = checkTerm(current);
  const valid = Object.keys(problems).length === 0;
  const spec = TERM_TYPES[current.type];
  const shown = (field: keyof typeof problems) => (tried ? problems[field] : undefined);

  /** Change fields of the clause. */
  const patch = (fields: Partial<AgreementTerm>) =>
    setDraft((was) => ({ ...was, term: { ...was.term, ...fields } }));

  /** Switch the clause's type: the new type's first metric and example target, the rest kept. */
  const changeType = (type: TermType) => {
    const fresh = newTerm(type);
    setDraft((was) => ({
      ...was,
      term: {
        ...was.term,
        type,
        metric: fresh.metric,
        delete_on_termination: type === 'data_retention' ? true : undefined,
      },
      target: String(fresh.target),
    }));
  };

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    setTried(true);
    if (valid) onSave(cleanTerm(current));
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="lg" data-testid="agr-term-dialog">
        <form onSubmit={submit} noValidate className="agr-dialog-form">
          <DialogHeader>
            <DialogTitle>{term ? 'Edit clause' : 'Add clause'}</DialogTitle>
            <DialogDescription>
              What is measured, the target, the window it is measured over, and what happens on a
              breach.
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="agr-dialog-body">
            <div className="agr-dialog-grid">
              <FormField label="Measures" htmlFor="agr-term-type" required error={shown('type')}>
                <Select
                  value={current.type}
                  onValueChange={(value) => changeType(value as TermType)}
                >
                  <SelectTrigger id="agr-term-type" data-testid="agr-term-type">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {TERM_TYPE_IDS.map((type) => (
                      <SelectItem key={type} value={type}>
                        {TERM_TYPES[type].label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </FormField>
              <FormField label="Metric" htmlFor="agr-term-metric" required error={shown('metric')}>
                <Select
                  value={current.metric}
                  onValueChange={(value) => patch({ metric: value })}
                  disabled={spec.metrics.length === 1}
                >
                  <SelectTrigger id="agr-term-metric" data-testid="agr-term-metric">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {spec.metrics.map((metric) => (
                      <SelectItem key={metric.id} value={metric.id}>
                        {metric.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </FormField>
              <FormField
                label={`${spec.targetLabel} (${spec.unit})`}
                htmlFor="agr-term-target"
                required
                error={shown('target')}
              >
                <Input
                  id="agr-term-target"
                  type="number"
                  inputMode="decimal"
                  step={spec.integer ? 1 : 'any'}
                  min={spec.min.value}
                  max={spec.max?.value}
                  value={draft.target}
                  onChange={(event) => setDraft((was) => ({ ...was, target: event.target.value }))}
                  data-testid="agr-term-target"
                />
              </FormField>
              <FormField
                label="Measurement window"
                htmlFor="agr-term-window"
                required
                error={shown('window')}
              >
                <Select
                  value={current.window}
                  onValueChange={(value) => patch({ window: value as TermWindow })}
                >
                  <SelectTrigger id="agr-term-window" data-testid="agr-term-window">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {WINDOW_IDS.map((window) => (
                      <SelectItem key={window} value={window}>
                        {WINDOWS[window].label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </FormField>
            </div>

            <fieldset className="agr-fieldset" data-testid="agr-term-breach">
              <legend className="agr-legend">On a breach</legend>
              <RadioGroup
                aria-label="On a breach"
                value={current.breach_consequence.type}
                onValueChange={(value) =>
                  patch({
                    breach_consequence: {
                      type: value as BreachType,
                    } as AgreementTerm['breach_consequence'],
                  })
                }
              >
                {BREACH_TYPE_IDS.map((type) => (
                  <RadioGroupItem
                    key={type}
                    name="agr-term-breach"
                    value={type}
                    label={
                      <span className="agr-choice">
                        <span>{BREACH_TYPES[type].label}</span>
                        <span className="agr-note">{BREACH_TYPES[type].hint}</span>
                      </span>
                    }
                    data-testid={`agr-term-breach-${type}`}
                  />
                ))}
              </RadioGroup>
              {current.breach_consequence.type === 'credit' ? (
                <FormField
                  label="Credit (% of the period’s fees)"
                  htmlFor="agr-term-credit"
                  error={shown('breach')}
                >
                  <Input
                    id="agr-term-credit"
                    type="number"
                    inputMode="decimal"
                    step="any"
                    min={0}
                    max={100}
                    value={draft.credit}
                    onChange={(event) =>
                      setDraft((was) => ({ ...was, credit: event.target.value }))
                    }
                    data-testid="agr-term-credit"
                  />
                </FormField>
              ) : shown('breach') ? (
                <p className="agr-error">{shown('breach')}</p>
              ) : null}
            </fieldset>

            {current.type === 'data_retention' ? (
              <label className="agr-check">
                <Checkbox
                  checked={current.delete_on_termination !== false}
                  onCheckedChange={(checked) => patch({ delete_on_termination: checked === true })}
                  data-testid="agr-term-delete"
                />
                Delete the data when the agreement ends
              </label>
            ) : null}

            <div className="agr-dialog-grid">
              <FormField
                label="Heading"
                htmlFor="agr-term-title"
                helperText={`Optional; “${spec.label}” when left blank.`}
                error={shown('title')}
              >
                <Input
                  id="agr-term-title"
                  value={current.title ?? ''}
                  maxLength={200}
                  onChange={(event) => patch({ title: event.target.value })}
                  data-testid="agr-term-title"
                />
              </FormField>
              <FormField
                label="Exclusions"
                htmlFor="agr-term-exclusions"
                helperText="What does not count, e.g. scheduled maintenance."
                error={shown('exclusions')}
              >
                <Input
                  id="agr-term-exclusions"
                  value={current.exclusions ?? ''}
                  maxLength={1000}
                  onChange={(event) => patch({ exclusions: event.target.value })}
                  data-testid="agr-term-exclusions"
                />
              </FormField>
              <FormField
                label="Measurement"
                htmlFor="agr-term-scope"
                helperText="What is measured, e.g. GET endpoints only."
                error={shown('scope')}
              >
                <Input
                  id="agr-term-scope"
                  value={current.scope ?? ''}
                  maxLength={1000}
                  onChange={(event) => patch({ scope: event.target.value })}
                  data-testid="agr-term-scope"
                />
              </FormField>
            </div>
            <FormField
              label="Description"
              htmlFor="agr-term-description"
              error={shown('description')}
            >
              <Textarea
                id="agr-term-description"
                rows={2}
                value={current.description ?? ''}
                maxLength={2000}
                onChange={(event) => patch({ description: event.target.value })}
                data-testid="agr-term-description"
              />
            </FormField>

            <p className="agr-summary" aria-live="polite" data-testid="agr-term-summary">
              {valid ? summarizeTerm(current) : 'Fill in the clause to see its summary.'}
            </p>
          </DialogBody>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={busy}
              title={busy ? 'Wait for the current change to finish' : undefined}
              data-testid="agr-term-save"
            >
              {saveLabel ?? (term ? 'Save clause' : 'Add clause')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
