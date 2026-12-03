'use client';

/**
 * The cards a check is built on (SCT-6.2, #7404), to `docs/mockups/contract-testing/check.html`:
 * **Against** (project, version, and an operation or — SCT-9.5 — a schema) and the three payload tabs of **Your payload** —
 * {@link FormSource} (a request and a response, typed), {@link PasteSource} (raw HTTP, a curl
 * command or exchange JSON, detected) and {@link UploadSource} (a HAR capture or exchange files,
 * listed, filtered and chosen). They hold no state of their own beyond a filter box: the page owns
 * every payload, and nothing here sends one anywhere.
 */

import * as React from 'react';
import { FileUp, Filter } from 'lucide-react';
import { Badge, Button, Input, MethodChip, Segmented, SegmentedItem, Textarea } from '@/app/components/ui';
import { AGAINST, AGAINST_LABEL, type Against, type BodyMarker, type SpecOperation } from '@lib/contracts-check';
import {
  FORM_METHODS,
  MAX_EXCHANGES,
  MAX_UPLOAD_BYTES,
  PASTE_LABEL,
  contentTypeOf,
  count,
  filterEntries,
  isJsonMediaType,
  lintJson,
  parseHeaders,
  type ExchangeForm,
  type PasteReading,
  type Upload,
  type UploadEntry,
  type UploadedFile,
} from '@lib/contracts-check-payload';
import { BodyEditor } from './BodyEditor';
import type { ProjectChoice, VersionChoice } from './checkApi';
import { WindowedRows } from './WindowedRows';

// --- Against --------------------------------------------------------------------------------------------

/** Props for {@link AgainstCard}. */
export interface AgainstCardProps {
  /** The workspace's projects; `null` while loading. */
  projects: ProjectChoice[] | null;
  /** The chosen project's handle, or `''`. */
  project: string;
  /** The chosen project's versions; `null` while loading or with no project. */
  versions: VersionChoice[] | null;
  /** The chosen version label, or `''`. */
  version: string;
  /** The chosen version's operations; `null` while they are not known. */
  operations: SpecOperation[] | null;
  /** The operation box as typed (`''` detects it from the request). */
  operation: string;
  /** Why the typed operation cannot be used, or `null`. */
  operationProblem: string | null;
  /** Why the operations cannot be listed, or `null`. */
  operationsNote: string | null;
  onProject: (slug: string) => void;
  onVersion: (label: string) => void;
  onOperation: (value: string) => void;
  /** What the payload is checked against (SCT-9.5). */
  against: Against;
  onAgainst: (against: Against) => void;
  /** Why the page chose what it is checked against, or `null` when the user or the address did. */
  againstNote?: string | null;
  /** The schema picker, drawn in the operation's place under **A schema**. */
  schemaPicker?: React.ReactNode;
  /** What belongs under the pickers for the picked schema (its reference, a preview, a failed read). */
  schemaDetail?: React.ReactNode;
}

/**
 * Step 1: what the payload is checked against.
 *
 * @param props - The choices and what is chosen.
 * @returns The card.
 */
export function AgainstCard(props: AgainstCardProps) {
  const { projects, project, versions, version, operations, operation } = props;
  const hintId = React.useId();
  return (
    <section className="ppub-card" aria-labelledby="ctk-against-h" data-testid="ctk-against">
      <h2 className="ppub-card__title" id="ctk-against-h">
        <span className="ppub-step" aria-hidden>
          1
        </span>
        Against
      </h2>
      {/* Its own row, so the control keeps its width in the card's column. */}
      <div>
        <Segmented size="sm" aria-labelledby="ctk-against-h" value={props.against} onValueChange={(value) => props.onAgainst(value as Against)}>
          {AGAINST.map((item) => (
            <SegmentedItem key={item} value={item} data-testid={`ctk-against-${item}`}>
              {AGAINST_LABEL[item]}
            </SegmentedItem>
          ))}
        </Segmented>
      </div>
      {props.againstNote ? (
        <p className="ppub-hint" data-testid="ctk-against-note">
          {props.againstNote}
        </p>
      ) : null}
      <div className="ctk-grid3">
        <div className="ppub-field">
          <label className="ppub-field__label" htmlFor="ctk-project">
            Project
          </label>
          <select
            id="ctk-project"
            className="ppub-select"
            value={project}
            disabled={projects === null}
            onChange={(event) => props.onProject(event.target.value)}
            data-testid="ctk-project"
          >
            <option value="">{projects === null ? 'Loading…' : 'Choose a project'}</option>
            {(projects ?? []).map((item) => (
              <option key={item.id} value={item.slug}>
                {item.name}
              </option>
            ))}
          </select>
        </div>
        <div className="ppub-field">
          <label className="ppub-field__label" htmlFor="ctk-version">
            Version
          </label>
          <select
            id="ctk-version"
            className="ppub-select"
            value={version}
            disabled={!project || versions === null}
            title={!project ? 'Choose a project first' : undefined}
            onChange={(event) => props.onVersion(event.target.value)}
            data-testid="ctk-version"
          >
            <option value="">{!project ? 'Choose a project first' : versions === null ? 'Loading…' : 'Choose a version'}</option>
            {(versions ?? []).map((item) => (
              <option key={item.id} value={item.label}>
                {item.published ? item.label : `${item.label} — draft`}
              </option>
            ))}
          </select>
        </div>
        {props.against === 'schema' ? (
          props.schemaPicker
        ) : (
        <div className="ppub-field">
          <label className="ppub-field__label" htmlFor="ctk-operation">
            Operation
          </label>
          <Input
            id="ctk-operation"
            type="search"
            list="ctk-operations"
            value={operation}
            placeholder="Detect from the request"
            autoComplete="off"
            spellCheck={false}
            aria-describedby={hintId}
            aria-invalid={props.operationProblem ? true : undefined}
            onChange={(event) => props.onOperation(event.target.value)}
            data-testid="ctk-operation"
          />
          <datalist id="ctk-operations">
            {(operations ?? []).map((item) => (
              <option key={`${item.method} ${item.path}`} value={item.value} label={item.label} />
            ))}
          </datalist>
          <p className={props.operationProblem ? 'ppub-hint ppub-hint--danger' : 'ppub-hint'} id={hintId} data-testid="ctk-operation-hint">
            {props.operationProblem ??
              props.operationsNote ??
              (operations === null
                ? 'Type to search. Pick one when you only have a body.'
                : `Type to search ${count(operations.length, 'operation')}. Pick one when you only have a body.`)}
          </p>
        </div>
        )}
      </div>
      {props.against === 'schema' ? props.schemaDetail : null}
    </section>
  );
}

// --- Request and response -------------------------------------------------------------------------------

/** Props for {@link FormSource}. */
export interface FormSourceProps {
  form: ExchangeForm;
  onChange: (patch: Partial<ExchangeForm>) => void;
  /** The marks of the last check's body findings, per side. */
  markers: { request: readonly BodyMarker[]; response: readonly BodyMarker[] };
}

/** The language and lint of one body box, from its headers. */
function bodyReading(body: string, headers: string, side: 'request' | 'response') {
  const contentType = contentTypeOf(parseHeaders(headers, side).pairs);
  const json = contentType ? isJsonMediaType(contentType) : true;
  return { language: json ? ('json' as const) : ('plaintext' as const), lint: json && contentType ? lintJson(body) : null };
}

/**
 * The **Request and response** tab: a structured form.
 *
 * @param props - The form, and how it changes.
 * @returns The two columns.
 */
export function FormSource({ form, onChange, markers }: FormSourceProps) {
  const request = bodyReading(form.requestBody, form.requestHeaders, 'request');
  const response = bodyReading(form.responseBody, form.responseHeaders, 'response');
  return (
    <div className="ppub-grid" data-testid="ctk-form">
      <fieldset className="ctk-side">
        <legend className="ctk-side__legend">Request</legend>
        <div className="ctk-line">
          <select
            className="ppub-select ctk-line__method"
            aria-label="Method"
            value={form.method}
            onChange={(event) => onChange({ method: event.target.value })}
            data-testid="ctk-method"
          >
            {FORM_METHODS.map((method) => (
              <option key={method}>{method}</option>
            ))}
          </select>
          <Input
            className="ctk-mono"
            aria-label="URL"
            placeholder="https://api.example.com/v1/payments"
            value={form.url}
            spellCheck={false}
            onChange={(event) => onChange({ url: event.target.value })}
            data-testid="ctk-url"
          />
        </div>
        <div className="ppub-field">
          <label className="ppub-field__label" htmlFor="ctk-request-headers">
            Headers
          </label>
          <Textarea
            id="ctk-request-headers"
            className="ctk-mono ctk-headers"
            placeholder="Content-Type: application/json"
            value={form.requestHeaders}
            spellCheck={false}
            onChange={(event) => onChange({ requestHeaders: event.target.value })}
            data-testid="ctk-request-headers"
          />
        </div>
        <div className="ppub-field">
          <span className="ppub-field__label" id="ctk-request-body-label">
            Body
          </span>
          <BodyEditor
            labelId="ctk-request-body-label"
            label="Request body"
            value={form.requestBody}
            onChange={(requestBody) => onChange({ requestBody })}
            language={request.language}
            lint={request.lint}
            markers={markers.request}
            data-testid="ctk-request-body"
          />
        </div>
      </fieldset>
      <fieldset className="ctk-side">
        <legend className="ctk-side__legend">Response</legend>
        <div className="ctk-line">
          <Input
            className="ctk-mono ctk-line__status"
            aria-label="Status"
            placeholder="200"
            inputMode="numeric"
            maxLength={3}
            value={form.status}
            aria-describedby="ctk-status-hint"
            onChange={(event) => onChange({ status: event.target.value })}
            data-testid="ctk-status"
          />
          <span className="ppub-hint" id="ctk-status-hint">
            Leave empty to check the request only.
          </span>
        </div>
        <div className="ppub-field">
          <label className="ppub-field__label" htmlFor="ctk-response-headers">
            Headers
          </label>
          <Textarea
            id="ctk-response-headers"
            className="ctk-mono ctk-headers"
            placeholder="Content-Type: application/json"
            value={form.responseHeaders}
            spellCheck={false}
            onChange={(event) => onChange({ responseHeaders: event.target.value })}
            data-testid="ctk-response-headers"
          />
        </div>
        <div className="ppub-field">
          <span className="ppub-field__label" id="ctk-response-body-label">
            Body
          </span>
          <BodyEditor
            labelId="ctk-response-body-label"
            label="Response body"
            value={form.responseBody}
            onChange={(responseBody) => onChange({ responseBody })}
            language={response.language}
            lint={response.lint}
            markers={markers.response}
            data-testid="ctk-response-body"
          />
        </div>
      </fieldset>
    </div>
  );
}

// --- Paste -----------------------------------------------------------------------------------------------

/**
 * The **Paste** tab: one box, and what was detected in it.
 *
 * @param props - The text, how it reads, and how it changes.
 * @returns The box and its detection line.
 */
export function PasteSource({ text, reading, onChange }: { text: string; reading: PasteReading; onChange: (text: string) => void }) {
  return (
    <div className="ppub-field" data-testid="ctk-paste">
      <label className="ppub-field__label" htmlFor="ctk-paste-box">
        Raw HTTP, a curl command, an exchange document or event messages
      </label>
      <Textarea
        id="ctk-paste-box"
        className="ctk-mono ppub-paste"
        placeholder={"curl -X POST https://api.example.com/v1/payments \\\n  -H 'Content-Type: application/json' \\\n  -d '{\"amount\": 1250}'"}
        value={text}
        spellCheck={false}
        aria-describedby="ctk-paste-note"
        onChange={(event) => onChange(event.target.value)}
        data-testid="ctk-paste-box"
      />
      <div className="ctk-detected" id="ctk-paste-note" data-testid="ctk-paste-note">
        {reading.source ? <Badge variant="outline">Detected: {PASTE_LABEL[reading.source]}</Badge> : null}
        <span className={reading.problem && text.trim() ? 'ppub-hint ppub-hint--danger' : 'ppub-hint'}>
          {text.trim() ? [reading.problem, reading.note].filter(Boolean).join(' ') : 'What you paste is detected: raw HTTP, curl, exchange JSON, a HAR capture or event messages.'}
        </span>
      </div>
    </div>
  );
}

// --- Upload ----------------------------------------------------------------------------------------------

/** Props for {@link UploadSource}. */
export interface UploadSourceProps {
  /** The files read into a list, or `null` before an upload. */
  upload: Upload | null;
  /** Why the last files could not be used, or `null`. */
  problem: string | null;
  /** The chosen entries, by index. */
  selected: ReadonlySet<number>;
  /** Why the chosen entries cannot be checked now, or `null`. */
  reason: string | null;
  /** A check is running. */
  busy: boolean;
  onFiles: (files: UploadedFile[]) => void;
  /** Files that were not read at all (too large to be one check), with the reason. */
  onRefused: (problem: string) => void;
  onSelected: (selected: Set<number>) => void;
  onCheck: () => void;
}

/**
 * The **Upload** tab: a drop zone, then the capture's entries — filtered by URL, method or status,
 * ticked, and checked. The list is windowed, so 5,000 entries stay responsive.
 *
 * @param props - The upload, the selection, and what to do with them.
 * @returns The drop zone and, after an upload, the list.
 */
export function UploadSource({ upload, problem, selected, reason, busy, onFiles, onRefused, onSelected, onCheck }: UploadSourceProps) {
  const [filter, setFilter] = React.useState('');
  const [over, setOver] = React.useState(false);
  const input = React.useRef<HTMLInputElement | null>(null);
  const shown = React.useMemo(() => (upload ? filterEntries(upload.entries, filter) : []), [upload, filter]);
  const shownSelected = shown.filter((entry) => selected.has(entry.index)).length;
  const allShown = shown.length > 0 && shownSelected === shown.length;

  // A new upload starts with an empty filter.
  React.useEffect(() => setFilter(''), [upload]);

  const read = async (list: FileList | null) => {
    if (!list || list.length === 0) return;
    // Sizes are known before anything is read: a file too large for one check is never loaded.
    if ([...list].reduce((sum, file) => sum + file.size, 0) > MAX_UPLOAD_BYTES) {
      onRefused('These files are larger than 20 MiB together, the most one check reads.');
      if (input.current) input.current.value = '';
      return;
    }
    onFiles(await Promise.all([...list].map(async (file) => ({ name: file.name, text: await file.text() }))));
    if (input.current) input.current.value = '';
  };

  const toggle = (entry: UploadEntry) => {
    const next = new Set(selected);
    if (next.has(entry.index)) next.delete(entry.index);
    else next.add(entry.index);
    onSelected(next);
  };

  const toggleShown = () => {
    const next = new Set(selected);
    for (const entry of shown) {
      if (allShown) next.delete(entry.index);
      else next.add(entry.index);
    }
    onSelected(next);
  };

  return (
    <div className="ctk-upload" data-testid="ctk-upload">
      <label
        className={over ? 'ppub-drop ctk-drop--over' : 'ppub-drop'}
        onDragOver={(event) => {
          event.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(event) => {
          event.preventDefault();
          setOver(false);
          void read(event.dataTransfer.files);
        }}
      >
        <FileUp className="ppub-drop__glyph" aria-hidden />
        <span className="ppub-drop__title">Drop a HAR or exchange files, or browse</span>
        <span className="ppub-drop__hint">
          Up to {MAX_EXCHANGES.toLocaleString('en-US')} exchanges, 2 MiB per body. Read in this page: nothing is uploaded until you check.
        </span>
        <input
          ref={input}
          className="sr-only"
          type="file"
          multiple
          accept=".har,.json,application/json"
          aria-label="HAR or exchange files"
          onChange={(event) => void read(event.target.files)}
          data-testid="ctk-file"
        />
      </label>
      {problem ? (
        <p className="ppub-hint ppub-hint--danger" role="alert" data-testid="ctk-upload-problem">
          {problem}
        </p>
      ) : null}
      {upload ? (
        <div className="ctk-entries" data-testid="ctk-entries">
          <div className="ctk-entries__bar">
            <span className="ctk-entries__name">{upload.label}</span>
            <span className="ppub-hint" data-testid="ctk-entries-total">
              {count(upload.entries.length, upload.kind === 'har' ? 'entry' : 'exchange')}
            </span>
            <span className="ctx-toolbar__spacer" />
            <span className="ctk-filter">
              <Filter className="ctk-filter__glyph" aria-hidden />
              <input
                className="ctk-filter__input"
                type="search"
                value={filter}
                placeholder="Filter by URL, method or status"
                aria-label="Filter entries"
                onChange={(event) => setFilter(event.target.value)}
                data-testid="ctk-entries-filter"
              />
            </span>
          </div>
          {shown.length === 0 ? (
            <p className="ctk-entries__none" data-testid="ctk-entries-none">
              No entry matches “{filter}”. Clear the filter to see all {upload.entries.length.toLocaleString('en-US')}.
            </p>
          ) : (
            <WindowedRows
              rows={shown}
              rowKey={(entry) => entry.index}
              columns={3}
              label={`Entries of ${upload.label}`}
              data-testid="ctk-entries-rows"
              header={
                <tr>
                  <th scope="col" className="ctk-rows__tick">
                    <input
                      type="checkbox"
                      checked={allShown}
                      aria-label={allShown ? 'Clear every entry shown' : 'Select every entry shown'}
                      onChange={toggleShown}
                      data-testid="ctk-entries-all"
                    />
                  </th>
                  <th scope="col">Call</th>
                  <th scope="col">Status</th>
                </tr>
              }
              renderRow={(entry) => (
                <tr data-row data-testid="ctk-entry">
                  <td className="ctk-rows__tick">
                    <input
                      type="checkbox"
                      checked={selected.has(entry.index)}
                      aria-label={`Select ${entry.method ?? ''} ${entry.target}`.replace(/\s+/g, ' ')}
                      onChange={() => toggle(entry)}
                    />
                  </td>
                  <td className="ctk-rows__call">
                    <MethodChip method={entry.method} />
                    <span className="ctk-mono ctk-rows__target" title={entry.target}>
                      {entry.target}
                    </span>
                  </td>
                  <td className="ctk-rows__num">{entry.status ?? '—'}</td>
                </tr>
              )}
            />
          )}
          <div className="ctk-entries__foot">
            <span className="ppub-hint" data-testid="ctk-entries-shown">
              {shown.length.toLocaleString('en-US')} of {upload.entries.length.toLocaleString('en-US')} shown
            </span>
            <span className="ctk-entries__check">
              {reason ? (
                <span className="ctk-why" id="ctk-entries-why" data-testid="ctk-entries-why">
                  {reason}
                </span>
              ) : null}
              <Button
                size="sm"
                variant="outline"
                disabled={reason !== null || busy}
                title={reason ?? undefined}
                aria-describedby={reason ? 'ctk-entries-why' : undefined}
                onClick={onCheck}
                data-testid="ctk-entries-check"
              >
                Check {selected.size.toLocaleString('en-US')} selected
              </Button>
            </span>
          </div>
        </div>
      ) : null}
    </div>
  );
}
