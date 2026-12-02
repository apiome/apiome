'use client';

/**
 * **Check a payload** in the spec viewer (SCT-6.7, #7409): pick one of the version's operations and open
 * the Contracts Check page with the project, version and operation set. Nothing is drawn for a
 * document without operations.
 */

import * as React from 'react';
import Link from 'next/link';
import { ScanSearch } from 'lucide-react';

import { Button } from '@/app/components/ui/Button';
import { checkRoute, operationsOf } from '@lib/contracts-check';

export interface SpecCheckPickerProps {
  /** The spec, as JSON text. */
  spec: string;
  /** The project's handle (or id). */
  project: string;
  /** The version label. */
  version: string;
}

/**
 * Render the picker. See {@link SpecCheckPickerProps}.
 *
 * @returns The operation box and the link, or `null`.
 */
export default function SpecCheckPicker({ spec, project, version }: SpecCheckPickerProps) {
  const id = React.useId();
  const [picked, setPicked] = React.useState('');
  const operations = React.useMemo(() => {
    try {
      return operationsOf(JSON.parse(spec));
    } catch {
      return [];
    }
  }, [spec]);
  if (operations.length === 0) return null;
  // A pick from the version viewed before is not one of this version's operations.
  const operation = operations.some((item) => item.value === picked) ? picked : '';
  return (
    <div className="ver-spec__check" data-testid="spec-check">
      <label htmlFor={id} className="vdlg-caps">
        Operation
      </label>
      <select
        id={id}
        className="vdlg-select ver-spec__check-operation"
        value={operation}
        onChange={(event) => setPicked(event.target.value)}
        data-testid="spec-check-operation"
      >
        <option value="">Detect from the request</option>
        {operations.map((item) => (
          <option key={`${item.method} ${item.path}`} value={item.value}>
            {item.label}
          </option>
        ))}
      </select>
      <Button variant="outline" size="sm" asChild>
        <Link href={checkRoute({ project, version, operation })} data-testid="spec-check-link">
          <ScanSearch aria-hidden />
          Check a payload
        </Link>
      </Button>
    </div>
  );
}
