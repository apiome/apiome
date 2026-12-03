'use client';

/**
 * **Check a payload** in the spec viewer (SCT-6.7, #7409): pick one of the version's operations or one
 * of its schemas (SCT-9.9, #7484) and open the Contracts Check page filled in. Nothing is drawn for a
 * document with neither.
 */

import * as React from 'react';
import Link from 'next/link';
import { ScanSearch } from 'lucide-react';

import { Button } from '@/app/components/ui/Button';
import { checkRoute, operationsOf, schemaNamesOf, type SpecOperation } from '@lib/contracts-check';

export interface SpecCheckPickerProps {
  /** The spec, as JSON text. */
  spec: string;
  /** The project's handle (or id). */
  project: string;
  /** The version label. */
  version: string;
}

/** The option of a schema: no operationId or `METHOD /path` starts like this. */
const SCHEMA_PREFIX = '#schema:';

/**
 * Render the picker. See {@link SpecCheckPickerProps}.
 *
 * @returns The box and the link, or `null`.
 */
export default function SpecCheckPicker({ spec, project, version }: SpecCheckPickerProps) {
  const id = React.useId();
  const [picked, setPicked] = React.useState('');
  const { operations, schemas } = React.useMemo((): { operations: SpecOperation[]; schemas: string[] } => {
    try {
      const document: unknown = JSON.parse(spec);
      return { operations: operationsOf(document), schemas: schemaNamesOf(document) };
    } catch {
      return { operations: [], schemas: [] };
    }
  }, [spec]);
  if (operations.length === 0 && schemas.length === 0) return null;
  // A pick from the version viewed before is not one of this version's operations or schemas.
  const operation = operations.some((item) => item.value === picked) ? picked : '';
  const schema = schemas.find((name) => picked === `${SCHEMA_PREFIX}${name}`) ?? '';
  return (
    <div className="ver-spec__check" data-testid="spec-check">
      <label htmlFor={id} className="vdlg-caps">
        Check against
      </label>
      <select
        id={id}
        className="vdlg-select ver-spec__check-operation"
        value={schema ? picked : operation}
        onChange={(event) => setPicked(event.target.value)}
        data-testid="spec-check-operation"
      >
        <option value="">{operations.length > 0 ? 'Detect from the request' : 'Choose a schema on the next page'}</option>
        {operations.length > 0 ? (
          <optgroup label="Operations">
            {operations.map((item) => (
              <option key={`${item.method} ${item.path}`} value={item.value}>
                {item.label}
              </option>
            ))}
          </optgroup>
        ) : null}
        {schemas.length > 0 ? (
          <optgroup label="Schemas">
            {schemas.map((name) => (
              <option key={name} value={`${SCHEMA_PREFIX}${name}`}>
                {name}
              </option>
            ))}
          </optgroup>
        ) : null}
      </select>
      <Button variant="outline" size="sm" asChild>
        <Link
          href={checkRoute(
            schema || operations.length === 0 ? { project, version, against: 'schema', schema } : { project, version, operation },
          )}
          data-testid="spec-check-link"
        >
          <ScanSearch aria-hidden />
          Check a payload
        </Link>
      </Button>
    </div>
  );
}
