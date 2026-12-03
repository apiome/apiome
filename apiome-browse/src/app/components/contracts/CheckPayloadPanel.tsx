'use client';

/**
 * **Check a payload** on a published version — SCT-7.5 (#7416), SCT-9.11 (#7486).
 *
 * A reader without an account types or pastes the request, the response or both of an operation, or a
 * bare payload for one of the version's schemas, and sees whether it fits the published spec. The check runs in apiome-rest, which stores nothing and limits how often
 * and how much; nothing typed here goes into the address or browser storage.
 */

import { useId, useState } from 'react';
import {
  checkPublicPayload,
  initialForm,
  operationExchange,
  schemaPayload,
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
  /** The operation the panel belongs to; left out, only schemas can be checked against. */
  operation?: { method: string; path: string };
  /** The names of the version's schemas; with none, only the operation can be checked against. */
  schemas: readonly string[];
}

/** What a payload is checked against. */
type Against = 'operation' | 'schema';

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
 * Render the panel of one operation, or of the version's schemas.
 *
 * @param props - The version, the operation and the schemas (see {@link CheckPayloadPanelProps}).
 * @returns The form and, once checked, its result.
 */
export function CheckPayloadPanel({ coords, restApiBaseUrl, spec, operation, schemas }: CheckPayloadPanelProps) {
  const id = useId();
  const { method, path } = operation ?? { method: '', path: '' };
  const [against, setAgainst] = useState<Against>(operation ? 'operation' : 'schema');
  const [schema, setSchema] = useState('');
  const [payload, setPayload] = useState('');
  const [form, setForm] = useState<ExchangeForm>(() => initialForm(method));
  const [state, setState] = useState<PanelState>({ phase: 'idle' });
  const checking = state.phase === 'checking';

  /** Change a field; the result shown belongs to what was sent, so it goes. */
  const change = (field: keyof ExchangeForm, value: string) => {
    setForm((current) => ({ ...current, [field]: value }));
    setState({ phase: 'idle' });
  };

  /** What the form sends, or every reason it sends nothing. */
  const readForm = () => {
    if (against === 'schema') {
      const made = schemaPayload(schema, payload);
      return { input: made.payload && { payload: made.payload }, problems: made.problems };
    }
    const made = operationExchange(form, path);
    return { input: made.exchange && { exchange: made.exchange }, problems: made.problems };
  };

  const check = async () => {
    const { input, problems } = readForm();
    if (!input) {
      setState({ phase: 'refused', problems });
      return;
    }
    setState({ phase: 'checking' });
    const outcome = await checkPublicPayload(restApiBaseUrl, coords, input);
    setState(outcome.ok ? { phase: 'done', entry: outcome.entry } : { phase: 'refused', problems: [outcome.message] });
  };

  const choice = (value: Against, label: string) => (
    <label className="cpl-choice">
      <input
        type="radio"
        name={`${id}-against`}
        checked={against === value}
        disabled={checking}
        onChange={() => {
          setAgainst(value);
          setState({ phase: 'idle' });
        }}
      />
      {label}
    </label>
  );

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

  const schemaFields = (
    <>
      <div className="cpl-field">
        <label htmlFor={`${id}-schema`}>Schema</label>
        <select
          id={`${id}-schema`}
          className="cpl-input"
          value={schema}
          disabled={checking}
          onChange={(event) => {
            setSchema(event.target.value);
            setState({ phase: 'idle' });
          }}
        >
          <option value="">Choose a schema</option>
          {schemas.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </div>
      <div className="cpl-field">
        <label htmlFor={`${id}-payload`}>Payload (JSON)</label>
        <textarea
          id={`${id}-payload`}
          className="cpl-input"
          rows={9}
          value={payload}
          placeholder="{ }"
          onChange={(event) => {
            setPayload(event.target.value);
            setState({ phase: 'idle' });
          }}
          readOnly={checking}
          autoComplete="off"
          spellCheck={false}
        />
      </div>
    </>
  );

  const operationFields = (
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
  );

  return (
    <form
      className="cpl-panel"
      aria-label={operation ? `Check a payload against ${method.toUpperCase()} ${path}` : 'Check a payload against a schema'}
      data-testid="check-payload-panel"
      onSubmit={(event) => {
        event.preventDefault();
        void check();
      }}
    >
      <p className="cpl-hint">
        {against === 'schema'
          ? 'See whether a payload on its own fits one of this version’s schemas.'
          : 'See whether a request, a response or both fit this version; leave a side empty to skip it.'}{' '}
        Nothing is sent to the API, and nothing you type is stored. Use sample values instead of real credentials.
      </p>
      {operation && schemas.length > 0 && (
        <fieldset className="cpl-choices">
          <legend className="cpl-caps">Against</legend>
          {choice('operation', 'This operation')}
          {choice('schema', 'A schema')}
        </fieldset>
      )}
      {against === 'schema' ? schemaFields : operationFields}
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
