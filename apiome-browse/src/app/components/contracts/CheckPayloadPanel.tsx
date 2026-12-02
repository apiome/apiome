'use client';

/**
 * **Check a payload** on a published operation — SCT-7.5 (#7416).
 *
 * A reader without an account types or pastes the request, the response or both, and sees whether it
 * fits the published spec. The check runs in apiome-rest, which stores nothing and limits how often
 * and how much; nothing typed here goes into the address or browser storage.
 */

import { useId, useState } from 'react';
import {
  checkPublicPayload,
  initialForm,
  operationExchange,
  type PublicVersionCoords,
} from '../../../../lib/contracts/publicCheck';
import type { ExchangeForm } from '../../../../lib/contracts/payload';
import type { ReportEntry } from '../../../../lib/contracts/report';
import { PayloadFindings } from './PayloadFindings';

/** Props for {@link CheckPayloadPanel}. */
interface CheckPayloadPanelProps {
  /** The published version. */
  coords: PublicVersionCoords;
  /** The browser-reachable REST base URL, ending in `/v1`. */
  restApiBaseUrl: string;
  /** The version's loaded document, for spec fragments. */
  spec: unknown;
  /** The operation's HTTP method. */
  method: string;
  /** The operation's path template. */
  path: string;
}

/** What the panel shows under the form. */
type PanelState =
  | { phase: 'idle' }
  | { phase: 'checking' }
  | { phase: 'refused'; problems: string[] }
  | { phase: 'done'; entry: ReportEntry };

/** One text box of the form. */
interface Box {
  field: keyof ExchangeForm;
  label: string;
  placeholder: string;
  rows: number;
}

const REQUEST_BOXES: Box[] = [
  { field: 'requestHeaders', label: 'Request headers', placeholder: 'Content-Type: application/json', rows: 2 },
  { field: 'requestBody', label: 'Request body', placeholder: '{ }', rows: 7 },
];

const RESPONSE_BOXES: Box[] = [
  { field: 'responseHeaders', label: 'Response headers', placeholder: 'Content-Type: application/json', rows: 2 },
  { field: 'responseBody', label: 'Response body', placeholder: '{ }', rows: 7 },
];

/**
 * Render the panel of one operation.
 *
 * @param props - The version and the operation (see {@link CheckPayloadPanelProps}).
 * @returns The form and, once checked, its result.
 */
export function CheckPayloadPanel({ coords, restApiBaseUrl, spec, method, path }: CheckPayloadPanelProps) {
  const id = useId();
  const [form, setForm] = useState<ExchangeForm>(() => initialForm(method));
  const [state, setState] = useState<PanelState>({ phase: 'idle' });
  const checking = state.phase === 'checking';

  /** Change a field; the result shown belongs to what was sent, so it goes. */
  const change = (field: keyof ExchangeForm, value: string) => {
    setForm((current) => ({ ...current, [field]: value }));
    setState({ phase: 'idle' });
  };

  const check = async () => {
    const { exchange, problems } = operationExchange(form, path);
    if (!exchange) {
      setState({ phase: 'refused', problems });
      return;
    }
    setState({ phase: 'checking' });
    const outcome = await checkPublicPayload(restApiBaseUrl, coords, exchange);
    setState(outcome.ok ? { phase: 'done', entry: outcome.entry } : { phase: 'refused', problems: [outcome.message] });
  };

  const input = (field: keyof ExchangeForm, label: string, placeholder: string) => (
    <div className="cpl-field">
      <label htmlFor={`${id}-${field}`}>{label}</label>
      <input
        id={`${id}-${field}`}
        className="cpl-input"
        value={form[field]}
        placeholder={placeholder}
        onChange={(event) => change(field, event.target.value)}
        readOnly={checking}
        autoComplete="off"
        spellCheck={false}
      />
    </div>
  );

  const box = ({ field, label, placeholder, rows }: Box) => (
    <div key={field} className="cpl-field">
      <label htmlFor={`${id}-${field}`}>{label}</label>
      <textarea
        id={`${id}-${field}`}
        className="cpl-input"
        rows={rows}
        value={form[field]}
        placeholder={placeholder}
        onChange={(event) => change(field, event.target.value)}
        readOnly={checking}
        autoComplete="off"
        spellCheck={false}
      />
    </div>
  );

  return (
    <form
      className="cpl-panel"
      aria-label={`Check a payload against ${method.toUpperCase()} ${path}`}
      data-testid="check-payload-panel"
      onSubmit={(event) => {
        event.preventDefault();
        void check();
      }}
    >
      <p className="cpl-hint">
        See whether a request, a response or both fit this version; leave a side empty to skip it. Nothing is sent to
        the API, and nothing you type is stored. Use sample values instead of real credentials.
      </p>
      <div className="cpl-sides">
        <fieldset className="cpl-side">
          <legend className="cpl-caps">Request</legend>
          {input('url', `${method.toUpperCase()} path or URL`, path)}
          {REQUEST_BOXES.map(box)}
        </fieldset>
        <fieldset className="cpl-side">
          <legend className="cpl-caps">Response (optional)</legend>
          {input('status', 'Status', '200')}
          {RESPONSE_BOXES.map(box)}
        </fieldset>
      </div>
      <button type="submit" className="cpl-submit" disabled={checking} title={checking ? 'Checking…' : undefined}>
        {checking ? 'Checking…' : 'Check'}
      </button>
      <div aria-live="polite">
        {state.phase === 'refused' && (
          <ul className="cpl-problems" data-testid="payload-problems">
            {state.problems.map((problem) => (
              <li key={problem}>{problem}</li>
            ))}
          </ul>
        )}
        {state.phase === 'done' && <PayloadFindings entry={state.entry} spec={spec} />}
      </div>
    </form>
  );
}
