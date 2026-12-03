'use client';

/**
 * The case editor of a contract's page (SCT-6.4, #7406), to
 * `docs/mockups/contract-testing/contract.html`: the Check page's request-and-response form in a
 * drawer, plus what a stored case carries — its name, the operation picked by hand, whether the
 * spec must accept it (**Valid**) or reject it (**Invalid**), its tags and the list of what was
 * redacted before it was stored.
 *
 * A new case is asked what it holds first: **A request or response**, or **A payload for a schema**
 * (SCT-9.8), which swaps the operation and the form for a schema and one payload
 * ({@link SchemaCaseFields}). A stored case keeps its kind.
 *
 * It sends only what changed, so renaming a case never sends its exchange. An exchange the form
 * cannot hold exactly (another protocol, a binary body), a payload kept as bytes and a workflow trace
 * are shown as they are stored, read-only; their name, expectation and tags can still be edited. Mount it with a fresh
 * `key` per open so it starts from the case as stored.
 */

import * as React from 'react';
import {
  Alert,
  Button,
  Drawer,
  DrawerBody,
  DrawerContent,
  DrawerDescription,
  DrawerFooter,
  DrawerHeader,
  DrawerTitle,
  Input,
  Segmented,
  SegmentedItem,
} from '@/app/components/ui';
import { operationProblem, type SpecOperation } from '@lib/contracts-check';
import { count, type Json } from '@lib/contracts-check-payload';
import {
  MAX_CASE_NAME,
  NEW_CASE_KIND_LABEL,
  caseChanges,
  caseEditing,
  newCaseBody,
  type CaseForm,
  type ContractCase,
  type NewCaseKind,
} from '@lib/contracts-detail';
import { FormSource } from '../contractsCheck/PayloadPanels';
import { SchemaCaseFields, type CaseCheckTarget } from './SchemaCaseFields';

/** What **Save case** hands the page. */
export type CaseSaveRequest =
  | { kind: 'new'; name: string; body: Json }
  | { kind: 'edit'; id: string; name: string; changes: Json };

/** Props for {@link CaseEditor}. */
export interface CaseEditorProps {
  open: boolean;
  onClose: () => void;
  /** The case to edit, or `null` for a new one. */
  item: ContractCase | null;
  /** The line under the title, e.g. `Case 1 of 14 · last verdict on 3.1.0: Failed · 2 errors`. */
  subtitle: string;
  /** The bound version's operations; `null` while they are not known. */
  operations: SpecOperation[] | null;
  /** What a schema case is checked against: the bound version and the contract's settings. */
  target: CaseCheckTarget;
  /** Whether the viewer may edit. */
  canEdit: boolean;
  /** Put the cursor in the operation box (the **Pick the operation** fix). */
  pickOperation: boolean;
  /** A save is in flight. */
  saving: boolean;
  /** Why the last save was refused, or `null`. */
  error: string | null;
  onSave: (request: CaseSaveRequest) => void;
  onDuplicate: (id: string) => void;
}

const NO_MARKERS = { request: [], response: [] } as const;

/**
 * The case editor.
 *
 * @param props - The case, what the viewer may do, and what saving does.
 * @returns The drawer.
 */
export function CaseEditor(props: CaseEditorProps) {
  const { item, canEdit, operations } = props;
  const start = React.useMemo(() => caseEditing(item), [item]);
  const [form, setForm] = React.useState<CaseForm>(start.form);
  const operationRef = React.useRef<HTMLInputElement | null>(null);
  const formed = start.formed && canEdit;
  const onSchema = form.kind === 'schema';

  const save = item ? caseChanges(item, form, formed) : newCaseBody(form);
  const operationWhy = onSchema ? null : operationProblem(form.operation, operations);
  const why = !save.ok ? save.problems[0] : operationWhy ? operationWhy : save.body === null ? 'No changes to save.' : null;
  const stored = item?.kind === 'trace' ? item.trace : item?.kind === 'schema' ? (item.payload ?? null) : (item?.exchange ?? null);

  const submit = () => {
    if (!save.ok || save.body === null || why) return;
    if (item) props.onSave({ kind: 'edit', id: item.id, name: form.name.trim(), changes: save.body });
    else props.onSave({ kind: 'new', name: form.name.trim(), body: save.body });
  };

  return (
    <Drawer open={props.open} onOpenChange={(open) => !open && props.onClose()}>
      <DrawerContent
        size="lg"
        data-testid="ctd-editor"
        onOpenAutoFocus={(event) => {
          if (!props.pickOperation) return;
          event.preventDefault();
          operationRef.current?.focus();
        }}
      >
        <DrawerHeader>
          <DrawerTitle>{item ? item.name : 'New case'}</DrawerTitle>
          <DrawerDescription data-testid="ctd-editor-subtitle">{props.subtitle}</DrawerDescription>
        </DrawerHeader>
        <DrawerBody className="ctd-editor">
          {!canEdit ? (
            <Alert variant="info" role="note" data-testid="ctd-editor-readonly">
              You can view this case. Ask a workspace admin to edit it.
            </Alert>
          ) : null}
          {item === null ? (
            <div className="ppub-field">
              <span className="ppub-field__label" id="ctd-case-kind">
                What does the case hold?
              </span>
              <Segmented
                size="sm"
                aria-labelledby="ctd-case-kind"
                value={form.kind}
                onValueChange={(value) => setForm({ ...form, kind: value === 'schema' ? 'schema' : 'exchange' })}
              >
                {(Object.keys(NEW_CASE_KIND_LABEL) as NewCaseKind[]).map((kind) => (
                  <SegmentedItem key={kind} value={kind} data-testid={`ctd-kind-${kind}`}>
                    {NEW_CASE_KIND_LABEL[kind]}
                  </SegmentedItem>
                ))}
              </Segmented>
              <p className="ppub-hint">
                {onSchema ? 'One payload, checked against one schema. No method, path or status.' : 'What was sent to an operation, what it answered, or both.'}
              </p>
            </div>
          ) : null}
          <div className="ppub-grid">
            <div className="ppub-field">
              <label className="ppub-field__label" htmlFor="ctd-case-name">
                Name
              </label>
              <Input
                id="ctd-case-name"
                value={form.name}
                maxLength={MAX_CASE_NAME}
                readOnly={!canEdit}
                placeholder={onSchema ? 'An order with one line' : 'Create a card payment'}
                onChange={(event) => setForm({ ...form, name: event.target.value })}
                data-testid="ctd-case-name"
              />
            </div>
            {onSchema ? null : (
              <div className="ppub-field">
                <label className="ppub-field__label" htmlFor="ctd-case-operation">
                  Operation
                </label>
                <Input
                  id="ctd-case-operation"
                  ref={operationRef}
                  type="search"
                  list="ctd-case-operations"
                  value={form.operation}
                  readOnly={!canEdit || item?.kind === 'trace'}
                  placeholder="Detect from the request"
                  autoComplete="off"
                  spellCheck={false}
                  aria-describedby="ctd-case-operation-hint"
                  aria-invalid={operationWhy ? true : undefined}
                  onChange={(event) => setForm({ ...form, operation: event.target.value })}
                  data-testid="ctd-case-operation"
                />
                <datalist id="ctd-case-operations">
                  {(operations ?? []).map((operation) => (
                    <option key={`${operation.method} ${operation.path}`} value={operation.value} label={operation.label} />
                  ))}
                </datalist>
                <p className={operationWhy ? 'ppub-hint ppub-hint--danger' : 'ppub-hint'} id="ctd-case-operation-hint">
                  {operationWhy ??
                    (item?.kind === 'trace'
                      ? 'A workflow trace names its operations step by step.'
                      : operations === null
                        ? 'An operationId, or a method and path such as GET /pets/{id}. Leave it empty to detect it.'
                        : `Type to search ${count(operations.length, 'operation')}. Leave it empty to detect it from the request.`)}
                </p>
              </div>
            )}
            <div className="ppub-field">
              <span className="ppub-field__label" id="ctd-case-expect">
                Expect
              </span>
              <Segmented
                size="sm"
                aria-labelledby="ctd-case-expect"
                value={form.expect}
                onValueChange={(value) => canEdit && setForm({ ...form, expect: value === 'invalid' ? 'invalid' : 'valid' })}
              >
                <SegmentedItem value="valid" disabled={!canEdit || item?.kind === 'trace'} data-testid="ctd-expect-valid">
                  Valid
                </SegmentedItem>
                <SegmentedItem value="invalid" disabled={!canEdit || item?.kind === 'trace'} data-testid="ctd-expect-invalid">
                  Invalid
                </SegmentedItem>
              </Segmented>
              <p className="ppub-hint">
                {form.expect === 'invalid'
                  ? `The ${onSchema ? 'schema' : 'spec'} must reject this payload: a run passes when it does.`
                  : `The ${onSchema ? 'schema' : 'spec'} must accept this payload.`}
              </p>
            </div>
            <div className="ppub-field">
              <label className="ppub-field__label" htmlFor="ctd-case-tags">
                Tags
              </label>
              <Input
                id="ctd-case-tags"
                value={form.tags}
                readOnly={!canEdit}
                placeholder="card, happy-path"
                onChange={(event) => setForm({ ...form, tags: event.target.value })}
                data-testid="ctd-case-tags"
              />
              <p className="ppub-hint">Separate tags with commas.</p>
            </div>
          </div>

          {formed && onSchema ? (
            <SchemaCaseFields
              form={form}
              onChange={(patch) => setForm((before) => ({ ...before, ...patch }))}
              negative={form.expect === 'invalid'}
              target={props.target}
            />
          ) : formed ? (
            <FormSource form={form.exchange} onChange={(patch) => setForm({ ...form, exchange: { ...form.exchange, ...patch } })} markers={NO_MARKERS} />
          ) : (
            <div className="ppub-field" data-testid="ctd-editor-stored">
              <span className="ppub-field__label">
                {item?.kind === 'trace' ? 'Workflow trace' : item?.kind === 'schema' ? 'Payload and schema' : 'Request and response'}
              </span>
              {canEdit ? (
                <p className="ppub-hint">
                  {item?.kind === 'trace'
                    ? 'A trace is edited in its contract file: download the contract, change the trace and import it again.'
                    : item?.kind === 'schema'
                      ? 'This payload is kept as bytes: edit it in its contract file. Its name, expectation and tags can be changed here.'
                      : 'This exchange holds more than the form can: edit it in its contract file. Its name, expectation and tags can be changed here.'}
                </p>
              ) : null}
              <pre className="ctk-pre ctd-editor__stored" tabIndex={0} aria-label="The case as stored">
                {JSON.stringify(stored, null, 2)}
              </pre>
            </div>
          )}

          {item && item.redactions.length > 0 ? (
            <section className="ctd-redactions" aria-labelledby="ctd-redactions-h" data-testid="ctd-redactions">
              <h3 className="ppub-caps" id="ctd-redactions-h">
                Redacted before it was stored
              </h3>
              <ul className="ctd-redactions__list">
                {item.redactions.map((pointer) => (
                  <li key={pointer} className="ppx__mono">
                    {pointer}
                  </li>
                ))}
              </ul>
              <p className="ppub-hint">These values were replaced by placeholders. A placeholder still counts as present when the case is checked.</p>
            </section>
          ) : null}

          {props.error ? (
            <Alert variant="warn" role="alert" data-testid="ctd-editor-error">
              {props.error}
            </Alert>
          ) : null}
        </DrawerBody>
        <DrawerFooter>
          {item && canEdit ? (
            <Button variant="ghost" size="sm" className="ctd-editor__duplicate" disabled={props.saving} title={props.saving ? 'Wait for your changes to save' : undefined} onClick={() => props.onDuplicate(item.id)} data-testid="ctd-editor-duplicate">
              Duplicate
            </Button>
          ) : null}
          {canEdit && why ? (
            <span className="ctk-why" id="ctd-editor-why" data-testid="ctd-editor-why">
              {why}
            </span>
          ) : null}
          <Button variant="outline" size="sm" onClick={props.onClose} data-testid="ctd-editor-cancel">
            {canEdit ? 'Cancel' : 'Close'}
          </Button>
          {canEdit ? (
            <Button
              size="sm"
              disabled={why !== null || props.saving}
              title={why ?? undefined}
              aria-describedby={why ? 'ctd-editor-why' : undefined}
              onClick={submit}
              data-testid="ctd-editor-save"
            >
              {props.saving ? 'Saving…' : 'Save case'}
            </Button>
          ) : null}
        </DrawerFooter>
      </DrawerContent>
    </Drawer>
  );
}

export default CaseEditor;
