'use client';

/**
 * What a schema case holds, in the case editor (SCT-9.8, #7483): the schema and the payload.
 *
 * The payload test here is the one the Test bench and **Check a payload → Against → A schema** mount
 * (`useSchemaPayloadTest` and its parts, SCT-9.5), so the same payload gets the same result in all
 * three. The version is the one the contract's policy names, and **Check it** judges under the
 * contract's own strictness, reading and ignore rules, as a run does. Checking saves nothing.
 *
 * The form is the editor's: this component hands every change up and keeps only the picker's data and
 * the result. Mount it with the case it starts from (the editor's fresh `key` per open does that).
 */

import * as React from 'react';
import { ScanSearch } from 'lucide-react';
import { Button, ErrorBanner } from '@/app/components/ui';
import type { IgnoreRule, Mode, Profile } from '@lib/contracts-check';
import type { PayloadForm } from '@lib/contracts-schema-case';
import { schemaTargetOptions } from '@/app/utils/schema-test-bench';
import { BenchFindingsList } from '../dashboard/test-bench/BenchFindingsList';
import { BenchGeneratedPanel } from '../dashboard/test-bench/BenchGeneratedPanel';
import { BenchPayloadEditor, type BenchPayloadEditorHandle } from '../dashboard/test-bench/BenchPayloadEditor';
import { SchemaTargetPicker } from '../dashboard/test-bench/SchemaTargetPicker';
import { useSchemaPayloadTest } from '../dashboard/test-bench/useSchemaPayloadTest';

/** The classes of the editor's fields, so the schema picker sits beside Name and Tags. */
const FIELD_CLASSES = { field: 'ppub-field', label: 'ppub-field__label', select: 'ppub-select' };

/** The height of the payload editor in the drawer, in pixels. */
const EDITOR_HEIGHT = 220;

/** What a case is checked against and how: the contract's own settings. */
export interface CaseCheckTarget {
  /** The contract's project, by handle; `''` when it was deleted. */
  project: string;
  /** The version its policy names; `''` while it is not known, or when there is none. */
  version: string;
  profile: Profile;
  mode: Mode;
  ignore: readonly IgnoreRule[];
}

/** Props for {@link SchemaCaseFields}. */
export interface SchemaCaseFieldsProps {
  form: PayloadForm;
  onChange: (patch: Partial<PayloadForm>) => void;
  /** Whether the schema must reject the payload (a negative case). */
  negative: boolean;
  target: CaseCheckTarget;
}

/**
 * The schema and the payload of a case, with **Generate payloads** and **Check it**.
 *
 * @param props - The form, what a change does, and what the case is checked against.
 * @returns The fields.
 */
export function SchemaCaseFields({ form, onChange, negative, target }: SchemaCaseFieldsProps) {
  const editorRef = React.useRef<BenchPayloadEditorHandle | null>(null);
  const test = useSchemaPayloadTest({
    surface: 'project',
    artifact: target.project,
    version: target.version,
    active: true,
    profile: target.profile,
    mode: target.mode,
    ignore: target.ignore,
    editorRef,
  });
  const { show, select, selection, targets, refForType } = test;

  // The editor starts with the case's own payload.
  const started = React.useRef(false);
  React.useEffect(() => {
    if (started.current) return;
    started.current = true;
    show(form.payload);
  }, [show, form.payload]);

  // A contract run reads the version's OpenAPI document, so only the schemas in it can be named.
  const named = React.useMemo(() => (targets?.component_schemas ? new Set(targets.component_schemas.map((item) => item.name)) : null), [targets]);
  const types = React.useMemo(() => (targets?.types ?? []).filter((item) => named === null || named.has(item.name)), [targets, named]);
  const bodies = React.useMemo(() => (targets?.operation_bodies ?? []).filter((item) => named === null || named.has(item.type_name)), [targets, named]);

  // The schema the case names is picked once the version's schemas are read.
  React.useEffect(() => {
    if (!form.schema || targets === null || selection?.name === form.schema) return;
    const options = schemaTargetOptions({ refForType, operationBodies: [], types, registryTypes: [], xmlDocumentRef: null });
    const found = [...options.values()].find((option) => option.name === form.schema) ?? null;
    if (found || selection) select(found);
  }, [form.schema, targets, types, selection, refForType, select]);

  const byPointer = form.schema.startsWith('/');
  const absent = targets !== null && form.schema !== '' && !byPointer && !types.some((item) => item.name === form.schema);
  const noSchemas = targets !== null && types.length === 0;
  const waiting = !target.project || !target.version ? 'The version of this contract is not known, so its schemas cannot be listed.' : null;
  const pickWhy = waiting ?? (noSchemas ? `${target.version} has no schemas a contract can name.` : null);
  const checkWhy = !selection
    ? byPointer
      ? 'A schema named by its pointer is checked by a run.'
      : 'Choose a schema first.'
    : form.payload.trim() === ''
      ? 'Type a payload first.'
      : null;

  return (
    <div className="ctd-payload" data-testid="ctd-payload">
      <SchemaTargetPicker
        refForType={refForType}
        operationBodies={bodies}
        types={types}
        registryTypes={[]}
        selectedRef={selection?.ref ?? ''}
        selectedLabel={selection?.label}
        onSelect={(picked) => {
          select(picked);
          onChange({ schema: picked?.name ?? '' });
        }}
        disabled={pickWhy !== null || test.targetsLoading}
        disabledReason={pickWhy ?? 'Wait for the schemas to load.'}
        classNames={FIELD_CLASSES}
      />
      {test.targetsError ? (
        <ErrorBanner
          title="Could not list this version’s schemas."
          description={test.targetsError}
          onRetry={test.retryTargets}
          retryLabel="Try again"
          data-testid="ctd-payload-targets-error"
        />
      ) : null}
      {absent ? (
        <p className="ppub-hint ppub-hint--danger" role="status" data-testid="ctd-payload-absent">
          Schema not in {target.version}: {form.schema}. A run fails this case until it names a schema the version has.
        </p>
      ) : byPointer ? (
        <p className="ppub-hint ctk-mono" data-testid="ctd-payload-pointer">
          {form.schema}
        </p>
      ) : (
        <p className="ppub-hint" data-testid="ctd-payload-hint">
          {pickWhy ?? `The schemas of ${target.version}, the version this contract’s policy names.`}
        </p>
      )}

      <div className="ppub-field">
        <span className="ppub-field__label">Payload</span>
        <BenchPayloadEditor
          ref={editorRef}
          value={test.payloadText}
          onChange={(payload) => {
            test.edit(payload);
            onChange({ payload });
          }}
          markers={test.markers}
          synthetic={test.synthetic}
          height={EDITOR_HEIGHT}
        />
      </div>

      <BenchGeneratedPanel
        result={test.synthesis}
        generating={test.generating}
        enabled={Boolean(selection)}
        disabledReason="Choose a schema first."
        onGenerate={() => void test.generate()}
        onLoadInstance={(instance) => {
          test.loadInstance(instance);
          onChange({ payload: JSON.stringify(instance.instance ?? null, null, 2) });
        }}
      />

      <div className="ctk-schema__row">
        <Button
          size="sm"
          variant="outline"
          disabled={checkWhy !== null || test.validating}
          title={checkWhy ?? undefined}
          onClick={() => void test.validate()}
          data-testid="ctd-payload-check"
        >
          <ScanSearch aria-hidden />
          {test.validating ? 'Checking…' : 'Check it'}
        </Button>
        <span className="ppub-hint">{checkWhy ?? 'Checks the payload as a run does. Nothing is saved.'}</span>
      </div>
      {test.validation && !test.validating ? (
        <div data-testid="ctd-payload-result">
          {negative ? <p className="ppub-hint">This case expects the schema to reject the payload: a run passes when it does.</p> : null}
          <BenchFindingsList result={test.validation} onSelectFinding={test.reveal} ignore={target.ignore} />
        </div>
      ) : null}
      <span className="sr-only" role="status">
        {test.status}
      </span>
    </div>
  );
}

export default SchemaCaseFields;
