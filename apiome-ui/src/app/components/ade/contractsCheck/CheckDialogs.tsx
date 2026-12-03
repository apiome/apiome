'use client';

/**
 * The two dialogs of Check a payload (SCT-6.2, #7404), to
 * `docs/mockups/contract-testing/check.html`:
 *
 * * {@link IgnoreDialog} — ignore one finding **for this check only**: the rule, where it applies
 *   (only at the finding's place, anywhere in its operation or its schema, or everywhere) and a
 *   required reason.
 * * {@link SaveCaseDialog} — keep what was checked as a case of a saved contract: the contract
 *   picker (the project's contracts), the case's name and, for an exchange, whether the spec must
 *   accept or reject it. The workflow trace page (SCT-6.6) saves a whole trace with it. apiome-rest
 *   replaces credentials with placeholders before it stores the case.
 *
 * Each disabled button says why beside it.
 */

import * as React from 'react';
import Link from 'next/link';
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
  Input,
  Segmented,
  SegmentedItem,
} from '@/app/components/ui';
import {
  MAX_CASE_NAME,
  ignoreRule,
  operationName,
  type Finding,
  type IgnoreRule,
  type IgnoreScope,
  type OperationRef,
} from '@lib/contracts-check';
import type { Json } from '@lib/contracts-check-payload';
import type { ContractRow } from '@lib/contracts-overview';
import { NEW_CONTRACT_ROUTE } from '@lib/contracts-list';
import { failed, fetchProjectContracts, saveCase } from './checkApi';

/** The finding an ignore is asked for, with its exchange's operation or — for a payload checked against a schema — its schema. */
export interface IgnoreRequest {
  finding: Finding;
  operation: OperationRef | null;
  /** The schema's name (SCT-9.5); the rule can then apply anywhere in that schema. */
  schema?: string | null;
}

/**
 * Ignore one finding, for this check only.
 *
 * @param props - The finding (or `null` when closed), and what to do with the rule.
 * @returns The dialog.
 */
export function IgnoreDialog({
  request,
  onClose,
  onIgnore,
}: {
  request: IgnoreRequest | null;
  onClose: () => void;
  onIgnore: (rule: IgnoreRule) => void;
}) {
  const [scope, setScope] = React.useState<IgnoreScope>('pointer');
  const [reason, setReason] = React.useState('');
  React.useEffect(() => {
    setScope(request?.finding.exchangePointer ? 'pointer' : 'everywhere');
    setReason('');
  }, [request]);
  const finding = request?.finding ?? null;
  const why = reason.trim() ? null : 'A reason is required.';
  return (
    <Dialog open={request !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent data-testid="ctk-ignore-dialog">
        <DialogHeader>
          <DialogTitle>Ignore a finding</DialogTitle>
          <DialogDescription>For this check only. Saved contracts keep their own ignore rules.</DialogDescription>
        </DialogHeader>
        <DialogBody>
          <div className="ctk-dialog">
            <div className="ppub-field">
              <label className="ppub-field__label" htmlFor="ctk-ignore-rule">
                Rule
              </label>
              <Input id="ctk-ignore-rule" className="ctk-mono" value={finding?.code ?? ''} readOnly />
            </div>
            <div className="ppub-field">
              <label className="ppub-field__label" htmlFor="ctk-ignore-where">
                Where
              </label>
              <select
                id="ctk-ignore-where"
                className="ppub-select"
                value={scope}
                onChange={(event) => setScope(event.target.value as IgnoreScope)}
                data-testid="ctk-ignore-where"
              >
                {finding?.exchangePointer ? <option value="pointer">Only at {finding.exchangePointer}</option> : null}
                {request?.operation ? <option value="operation">Anywhere in {operationName(request.operation)}</option> : null}
                {request?.schema ? <option value="schema">Anywhere in the schema {request.schema}</option> : null}
                <option value="everywhere">Everywhere</option>
              </select>
            </div>
            <div className="ppub-field">
              <label className="ppub-field__label" htmlFor="ctk-ignore-reason">
                Reason
              </label>
              <Input
                id="ctk-ignore-reason"
                value={reason}
                maxLength={500}
                placeholder="Why this finding does not matter"
                onChange={(event) => setReason(event.target.value)}
                data-testid="ctk-ignore-reason"
              />
            </div>
          </div>
        </DialogBody>
        <DialogFooter>
          {why ? (
            <span className="ctk-why ctk-why--start" id="ctk-ignore-why" data-testid="ctk-ignore-why">
              {why}
            </span>
          ) : null}
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button
            disabled={why !== null}
            title={why ?? undefined}
            aria-describedby={why ? 'ctk-ignore-why' : undefined}
            onClick={() => finding && onIgnore(ignoreRule(finding, scope, request?.operation ?? null, reason, request?.schema ?? null))}
            data-testid="ctk-ignore-confirm"
          >
            Ignore
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** The case a save is asked for. */
export interface SaveRequest {
  /** The project's handle, for the contract picker. */
  project: string;
  /** What is saved, for the dialog's words: an `exchange`, a `trace`, or a `payload` for a schema (SCT-9.8). */
  what: 'exchange' | 'trace' | 'payload';
  /** The name the case starts with. */
  name: string;
  /** Whether the spec must accept it; `null` when there is no choice (a trace is always valid). */
  expect: 'valid' | 'invalid' | null;
  /** The case to store. */
  build: (name: string, expect: 'valid' | 'invalid') => Json;
  /** The revision's message. */
  message: string;
}

/** The dialog's lead, by what is saved. */
const SAVE_LEAD: Record<SaveRequest['what'], string> = {
  exchange: 'Add this exchange to a contract so it runs again later.',
  trace: 'The whole trace becomes one case, checked step by step.',
  payload: 'Add this payload and its schema to a contract so it runs again when the schema changes.',
};

/**
 * Save what was checked as a case of a contract.
 *
 * @param props - The case (or `null` when closed), and what to say once it is saved.
 * @returns The dialog.
 */
export function SaveCaseDialog({
  request,
  onClose,
  onSaved,
}: {
  request: SaveRequest | null;
  onClose: () => void;
  onSaved: (message: string) => void;
}) {
  const [contracts, setContracts] = React.useState<ContractRow[] | null>(null);
  const [loadError, setLoadError] = React.useState<string | null>(null);
  const [slug, setSlug] = React.useState('');
  const [name, setName] = React.useState('');
  const [expect, setExpect] = React.useState<'valid' | 'invalid'>('valid');
  const [saving, setSaving] = React.useState(false);
  const [saveError, setSaveError] = React.useState<string | null>(null);

  React.useEffect(() => {
    if (!request) return undefined;
    let live = true;
    setContracts(null);
    setLoadError(null);
    setSaveError(null);
    setSlug('');
    setName(request.name.slice(0, MAX_CASE_NAME));
    setExpect(request.expect ?? 'valid');
    void fetchProjectContracts(request.project).then((answer) => {
      if (!live) return;
      if (failed(answer)) setLoadError(answer.failure);
      else {
        setContracts(answer);
        setSlug(answer[0]?.slug ?? '');
      }
    });
    return () => {
      live = false;
    };
  }, [request]);

  const why = loadError
    ? 'The contracts could not be read.'
    : contracts === null
      ? 'Reading the contracts…'
      : contracts.length === 0
        ? 'This project has no contract yet.'
        : !name.trim()
          ? 'Name the case.'
          : null;

  const save = async () => {
    if (!request || why) return;
    setSaving(true);
    setSaveError(null);
    const answer = await saveCase(slug, request.build(name, expect), request.message);
    setSaving(false);
    if (failed(answer)) setSaveError(answer.failure);
    else onSaved(`Saved “${name.trim()}” as a case of ${contracts?.find((item) => item.slug === slug)?.name ?? slug}.`);
  };

  return (
    <Dialog open={request !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent data-testid="ctk-save-dialog">
        <DialogHeader>
          <DialogTitle>Save as a contract case</DialogTitle>
          <DialogDescription>
            {SAVE_LEAD[request?.what ?? 'exchange']}
          </DialogDescription>
        </DialogHeader>
        <DialogBody>
          <div className="ctk-dialog">
            {loadError ? (
              <Alert variant="warn" data-testid="ctk-save-load-error">
                {loadError}
              </Alert>
            ) : null}
            <div className="ppub-field">
              <label className="ppub-field__label" htmlFor="ctk-save-contract">
                Contract
              </label>
              <select
                id="ctk-save-contract"
                className="ppub-select"
                value={slug}
                disabled={!contracts || contracts.length === 0}
                onChange={(event) => setSlug(event.target.value)}
                data-testid="ctk-save-contract"
              >
                {contracts === null ? <option value="">Loading…</option> : null}
                {contracts?.length === 0 ? <option value="">No contract for this project</option> : null}
                {(contracts ?? []).map((item) => (
                  <option key={item.id} value={item.slug}>
                    {item.name}
                  </option>
                ))}
              </select>
              {contracts?.length === 0 ? (
                <p className="ppub-hint" data-testid="ctk-save-none">
                  <Link className="ctl-explainer__link" href={`${NEW_CONTRACT_ROUTE}?project=${encodeURIComponent(request?.project ?? '')}`}>
                    Create a contract
                  </Link>{' '}
                  for this project first, then check {request?.what === 'trace' ? 'the trace' : 'the payload'} again.
                </p>
              ) : null}
            </div>
            <div className="ppub-field">
              <label className="ppub-field__label" htmlFor="ctk-save-name">
                Case name
              </label>
              <Input
                id="ctk-save-name"
                value={name}
                maxLength={MAX_CASE_NAME}
                onChange={(event) => setName(event.target.value)}
                data-testid="ctk-save-name"
              />
            </div>
            {request?.expect ? (
              <div className="ppub-field">
                <span className="ppub-field__label" id="ctk-save-expect-label">
                  Expect
                </span>
                <Segmented
                  size="sm"
                  aria-labelledby="ctk-save-expect-label"
                  value={expect}
                  onValueChange={(value) => setExpect(value === 'invalid' ? 'invalid' : 'valid')}
                >
                  <SegmentedItem value="valid">Valid</SegmentedItem>
                  <SegmentedItem value="invalid" title="The spec must reject this payload">
                    Invalid
                  </SegmentedItem>
                </Segmented>
              </div>
            ) : null}
            <Alert role="note" variant="info">
              <strong>Before it is stored:</strong>{' '}
              {request?.what === 'payload' ? 'secrets in the payload are' : 'credential headers and cookies are'} replaced with a placeholder. The
              case lists what was replaced.
            </Alert>
            {saveError ? (
              <Alert variant="warn" role="alert" data-testid="ctk-save-error">
                {saveError}
              </Alert>
            ) : null}
          </div>
        </DialogBody>
        <DialogFooter>
          {why ? (
            <span className="ctk-why ctk-why--start" id="ctk-save-why" data-testid="ctk-save-why">
              {why}
            </span>
          ) : null}
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button
            disabled={why !== null || saving}
            title={why ?? undefined}
            aria-describedby={why ? 'ctk-save-why' : undefined}
            onClick={() => void save()}
            data-testid="ctk-save-confirm"
          >
            {saving ? 'Saving…' : 'Save case'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
