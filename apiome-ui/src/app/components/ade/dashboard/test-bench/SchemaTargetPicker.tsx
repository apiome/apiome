'use client';

/**
 * SchemaTargetPicker (IXH-5.3, #5115).
 *
 * The Test Bench's schema selector: one labelled native `<select>` whose optgroups are the
 * three places a schema can come from — **operation bodies** (request/response bodies that
 * resolve to a named type), **component schemas** (the revision's named types), and **registry
 * types** (tenant-visible type-registry primitives). A native grouped select keeps the picker
 * fully keyboard- and screen-reader-accessible with zero custom wiring.
 *
 * Options are value-addressed by the schema reference itself (`project/petstore/1.0.0/Pet`,
 * `registry/std/v0/primitives/email`), so selection state is exactly the coordinate the
 * validate/synthesize calls take.
 */

import { useId } from 'react';
import {
  schemaTargetOptions,
  type BenchSchemaSelection,
  type RegistryTargetOption,
  type SchemaOperationBodyTarget,
  type SchemaTargetType,
} from '@/app/utils/schema-test-bench';

export type { RegistryTargetOption };

export interface SchemaTargetPickerProps {
  /** Builds the full reference for a type key (`(typeKey) => 'catalog/x/latest/' + typeKey`). */
  refForType: (typeKey: string) => string;
  /** The revision's operation-body targets. */
  operationBodies: SchemaOperationBodyTarget[];
  /** The revision's named types. */
  types: SchemaTargetType[];
  /** Tenant-visible registry types, already resolved to references. */
  registryTypes: RegistryTargetOption[];
  /**
   * The bare revision reference when the revision is XML-grammar-backed (adds a
   * "Whole XML document" entry), else `null`.
   */
  xmlDocumentRef?: string | null;
  /** The selected reference, or `''` when nothing is picked yet. */
  selectedRef: string;
  /**
   * The selected row's label. Two rows can share a reference (a schema, and an operation body of
   * that schema); with the label the row that was picked is the one shown as picked.
   */
  selectedLabel?: string;
  /** Called with the new selection (or `null` when cleared). */
  onSelect: (selection: BenchSchemaSelection | null) => void;
  /** Disables the control while targets load. */
  disabled?: boolean;
  /** Why the control is disabled, for its `title`. */
  disabledReason?: string;
  /**
   * The classes of the field, its label and its select. The Test bench's own by default; the
   * Contracts Check page (SCT-9.5) passes its card's, so the picker sits beside Project and Version.
   */
  classNames?: { field: string; label: string; select: string };
}

/** The Test bench's own field classes. */
const BENCH_CLASSES = { field: 'vdlg-field', label: 'vdlg-caps', select: 'vdlg-select' };

/**
 * Render the grouped schema selector.
 *
 * Selection resolution is by reference: the chosen option's `value` *is* the schema reference,
 * and the matching source/label ride along on the emitted {@link BenchSchemaSelection}.
 */
export function SchemaTargetPicker({
  refForType,
  operationBodies,
  types,
  registryTypes,
  xmlDocumentRef = null,
  selectedRef,
  selectedLabel,
  onSelect,
  disabled = false,
  disabledReason,
  classNames = BENCH_CLASSES,
}: SchemaTargetPickerProps) {
  const selectId = useId();

  // Option key → selection, so the change handler recovers source + label from the value.
  const byRef = schemaTargetOptions({ refForType, operationBodies, types, registryTypes, xmlDocumentRef });

  // The select's option values are composite keys (unique per row even when two operation bodies
  // share a type); the selected key is recovered from the selected ref.
  const sameRef = [...byRef.entries()].filter(([, sel]) => sel.ref === selectedRef);
  const selectedKey = (sameRef.find(([, sel]) => sel.label === selectedLabel) ?? sameRef[0])?.[0] ?? '';

  const groups: Array<{ label: string; keys: string[] }> = [
    { label: 'Operation bodies', keys: [...byRef.keys()].filter((k) => k.startsWith('op:')) },
    { label: 'Component schemas', keys: [...byRef.keys()].filter((k) => k.startsWith('type:')) },
    { label: 'Registry types', keys: [...byRef.keys()].filter((k) => k.startsWith('registry:')) },
    { label: 'Documents', keys: [...byRef.keys()].filter((k) => k.startsWith('document:')) },
  ];

  return (
    <div className={classNames.field}>
      <label htmlFor={selectId} className={classNames.label}>
        Schema
      </label>
      <select
        id={selectId}
        data-testid="test-bench-schema-select"
        className={classNames.select}
        value={selectedKey}
        disabled={disabled}
        title={disabled ? disabledReason : undefined}
        onChange={(event) => onSelect(byRef.get(event.target.value) ?? null)}
      >
        <option value="">Select a schema…</option>
        {groups.map((group) =>
          group.keys.length > 0 ? (
            <optgroup key={group.label} label={group.label}>
              {group.keys.map((key) => (
                <option key={key} value={key}>
                  {byRef.get(key)!.label}
                </option>
              ))}
            </optgroup>
          ) : null,
        )}
      </select>
    </div>
  );
}
