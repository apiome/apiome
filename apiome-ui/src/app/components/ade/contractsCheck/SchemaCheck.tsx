'use client';

/**
 * **Check a payload → Against → A schema** (SCT-9.5, #7480), to
 * `docs/mockups/contract-testing/check.html` (Notes → Against: A schema).
 *
 * The payload test here is the Test bench's own: `useSchemaPayloadTest` and its parts
 * (`SchemaTargetPicker`, `BenchPayloadEditor`, `BenchGeneratedPanel`, `BenchFindingsList`) from
 * `dashboard/test-bench/`. This file only lays them into the Check page's cards and adds what the
 * page alone has:
 *
 * * {@link useSchemaFiles} — several payload files, each checked on its own with the same call;
 * * {@link SchemaPicker} and {@link SchemaDetail} — the picker in the **Against** card, with the
 *   picked schema's reference and a preview of it;
 * * {@link SchemaPayloadPanel} — the editor, **Upload files** and **Generate**;
 * * {@link SchemaResultCard} — the Result card: its states, the list of checked files, and the
 *   findings with **Ignore with a reason**.
 *
 * Payloads stay in this page: they go to the validate call and nowhere else.
 */

import * as React from 'react';
import { FileUp, ScanSearch } from 'lucide-react';
import { Badge, Button, EmptyState, ErrorBanner } from '@/app/components/ui';
import { VERDICT_TEXT, shownValue, type Finding, type IgnoreRule, type Verdict } from '@lib/contracts-check';
import { count, isObject, type Json } from '@lib/contracts-check-payload';
import { MAX_SCHEMA_FILES, answerVerdict, judgedEntry, type SchemaFile } from '@lib/contracts-check-schema';
import { TEST_BENCH_PAYLOAD_MAX_BYTES } from '@/app/utils/preview-budgets';
import type { BenchValidationPayload } from '@/app/utils/schema-test-bench';
import { BenchFindingsList } from '../dashboard/test-bench/BenchFindingsList';
import { BenchGeneratedPanel } from '../dashboard/test-bench/BenchGeneratedPanel';
import { BenchPayloadEditor, type BenchPayloadEditorHandle } from '../dashboard/test-bench/BenchPayloadEditor';
import { SchemaTargetPicker } from '../dashboard/test-bench/SchemaTargetPicker';
import { validatePayload, type PayloadTestPolicy, type SchemaPayloadTest } from '../dashboard/test-bench/useSchemaPayloadTest';
import { Tile } from './ResultCard';
import { WindowedRows } from './WindowedRows';

/** The classes of the Check page's fields, so the schema picker sits beside Project and Version. */
const FIELD_CLASSES = { field: 'ppub-field', label: 'ppub-field__label', select: 'ppub-select' };

// --- several files --------------------------------------------------------------------------------------

/** The payload files of a check, and what each one's check answered. */
export interface SchemaFiles {
  /** The files read into the page (`[]` when the payload is typed in the editor). */
  files: SchemaFile[];
  /** Each file's answer, by position; `null` before its check (or after its text changed). */
  answers: (BenchValidationPayload | null)[];
  /** The file the editor and the result show. */
  shown: number;
  /** Why the last files could not be used, or `null`. */
  problem: string | null;
  /** How many files a running check has left, or `null` when none is running. */
  checking: number | null;
  /** Read files into the page; the first one opens in the editor. */
  add: (list: FileList | null) => Promise<void>;
  /** Show one file, with its answer, in the editor and the result. */
  show: (index: number) => void;
  /** The editor's change, written back to the file shown. */
  edit: (text: string) => void;
  /** Forget the files; the editor keeps the payload it shows. */
  clear: () => void;
  /** Forget every answer (what the files are checked against changed). */
  forget: () => void;
  /**
   * Check every file, one call each, one after the other.
   *
   * @param policy - Strictness, reading and ignore rules.
   */
  check: (policy: PayloadTestPolicy) => Promise<void>;
}

/**
 * Hold several payload files for the payload test.
 *
 * @param test - The payload test; its editor shows one file at a time.
 * @returns The files and what to do with them.
 */
export function useSchemaFiles(test: SchemaPayloadTest): SchemaFiles {
  const [files, setFiles] = React.useState<SchemaFile[]>([]);
  const [answers, setAnswers] = React.useState<(BenchValidationPayload | null)[]>([]);
  const [shown, setShown] = React.useState(0);
  const [problem, setProblem] = React.useState<string | null>(null);
  const [checking, setChecking] = React.useState<number | null>(null);
  const run = React.useRef(0);
  const { show: showInEditor, edit: editInEditor, forget: forgetResult, selection, mediaType } = test;

  const forget = React.useCallback(() => {
    run.current += 1;
    setChecking(null);
    setAnswers((before) => before.map(() => null));
  }, []);

  const add = React.useCallback(
    async (list: FileList | null) => {
      if (!list || list.length === 0) return;
      const picked = [...list];
      if (picked.length > MAX_SCHEMA_FILES) {
        setProblem(`A check takes at most ${count(MAX_SCHEMA_FILES, 'file')}; ${picked.length.toLocaleString('en-US')} were chosen.`);
        return;
      }
      // Sizes are known before anything is read: a file too large to check is never loaded.
      const large = picked.find((file) => file.size > TEST_BENCH_PAYLOAD_MAX_BYTES);
      if (large) {
        setProblem(`${large.name} is larger than ${Math.round(TEST_BENCH_PAYLOAD_MAX_BYTES / 1024).toLocaleString('en-US')} KiB, the most one payload can be.`);
        return;
      }
      const read = await Promise.all(picked.map(async (file) => ({ name: file.name, text: await file.text() })));
      run.current += 1;
      setChecking(null);
      setProblem(null);
      setFiles(read);
      setAnswers(read.map(() => null));
      setShown(0);
      showInEditor(read[0].text);
    },
    [showInEditor],
  );

  const show = React.useCallback(
    (index: number) => {
      const file = files[index];
      if (!file) return;
      setShown(index);
      showInEditor(file.text, { validation: answers[index] ?? null });
    },
    [files, answers, showInEditor],
  );

  const edit = React.useCallback(
    (text: string) => {
      editInEditor(text);
      if (files.length === 0) return;
      // An edited file is no longer the file that was checked.
      setFiles((before) => before.map((file, index) => (index === shown ? { ...file, text } : file)));
      setAnswers((before) => before.map((answer, index) => (index === shown ? null : answer)));
    },
    [editInEditor, files.length, shown],
  );

  const clear = React.useCallback(() => {
    run.current += 1;
    setChecking(null);
    setFiles([]);
    setAnswers([]);
    setShown(0);
    setProblem(null);
    forgetResult();
  }, [forgetResult]);

  const check = React.useCallback(
    async (policy: PayloadTestPolicy) => {
      if (!selection || files.length === 0) return;
      const mine = (run.current += 1);
      const next: (BenchValidationPayload | null)[] = files.map(() => null);
      setAnswers(next);
      forgetResult();
      for (let index = 0; index < files.length; index += 1) {
        setChecking(files.length - index);
        // One after the other, so a large batch never floods apiome-rest with calls at once.
        const answer = await validatePayload(selection.ref, files[index].text, mediaType, policy);
        if (mine !== run.current) return;
        next[index] = answer;
        setAnswers([...next]);
      }
      setChecking(null);
      // Open on the first file that failed, else the first that could not be checked, else the first.
      const verdicts = next.map((answer) => (answer ? answerVerdict(answer) : 'unchecked'));
      const first = Math.max(0, verdicts.indexOf('failed') >= 0 ? verdicts.indexOf('failed') : verdicts.indexOf('unchecked'));
      setShown(first);
      showInEditor(files[first].text, { validation: next[first] });
    },
    [selection, files, mediaType, forgetResult, showInEditor],
  );

  return { files, answers, shown, problem, checking, add, show, edit, clear, forget, check };
}

// --- Against: the schema ---------------------------------------------------------------------------------

/**
 * The schema picker of the **Against** card: the Test bench's own, in the page's field classes.
 *
 * @param props - The payload test, what to do with a pick, and why nothing can be picked yet.
 * @returns The field.
 */
export function SchemaPicker({
  test,
  onSelect,
  waitingFor,
}: {
  test: SchemaPayloadTest;
  onSelect: SchemaPayloadTest['select'];
  /** Why there is nothing to pick from yet (no project or version), or `null`. */
  waitingFor: string | null;
}) {
  return (
    <SchemaTargetPicker
      refForType={test.refForType}
      operationBodies={test.targets?.operation_bodies ?? []}
      types={test.targets?.types ?? []}
      registryTypes={test.registryTypes}
      xmlDocumentRef={test.targets?.xml_document ? test.revisionRef : null}
      selectedRef={test.selection?.ref ?? ''}
      selectedLabel={test.selection?.label}
      onSelect={onSelect}
      disabled={waitingFor !== null || test.targetsLoading}
      disabledReason={waitingFor ?? 'Wait for the schemas to load.'}
      classNames={FIELD_CLASSES}
    />
  );
}

/**
 * A named schema as the version's document writes it.
 *
 * @param document - The version's parsed OpenAPI document, or `null`.
 * @param name - The schema's name.
 * @returns The schema as text (shortened), or `null` when the document does not hold it.
 */
export function schemaPreview(document: Json | null, name: string | undefined): string | null {
  if (!document || !name || !isObject(document)) return null;
  const components = isObject(document.components) && isObject(document.components.schemas) ? document.components.schemas : null;
  const definitions = isObject(document.definitions) ? document.definitions : null;
  const node = components?.[name] ?? definitions?.[name];
  return node === undefined ? null : shownValue(node);
}

/**
 * What the **Against** card says under the pickers for the schema side: a failed read of the
 * version's schemas, the picked schema's reference, and a preview of it.
 *
 * @param props - The payload test and the version's document.
 * @returns The lines, or nothing.
 */
export function SchemaDetail({ test, document }: { test: SchemaPayloadTest; document: Json | null }) {
  const preview = schemaPreview(document, test.selection?.name);
  return (
    <>
      {test.targetsError ? (
        <ErrorBanner
          title="Could not list this version’s schemas."
          description={test.targetsError}
          onRetry={test.retryTargets}
          retryLabel="Try again"
          data-testid="ctk-schema-targets-error"
        />
      ) : null}
      {test.selection ? (
        <p className="ppub-hint ctk-mono" data-testid="ctk-schema-ref">
          {test.selection.ref}
        </p>
      ) : null}
      {test.selection && preview !== null ? (
        <details className="ctk-preview" data-testid="ctk-schema-preview">
          <summary className="ppub-hint">Preview of {test.selection.name}</summary>
          <pre className="ctk-pre ctk-pre--spec">{preview}</pre>
        </details>
      ) : null}
    </>
  );
}

// --- Your payload ----------------------------------------------------------------------------------------

/** The height of the payload editor on the Check page, in pixels. */
const EDITOR_HEIGHT = 240;

/**
 * **Your payload** for a schema: the Test bench's editor, **Upload files** and **Generate**.
 *
 * @param props - The payload test, the uploaded files and the editor's ref.
 * @returns The panel.
 */
export function SchemaPayloadPanel({
  test,
  files,
  editorRef,
}: {
  test: SchemaPayloadTest;
  files: SchemaFiles;
  /** The page's ref to the editor: the one it gave the payload test, so a finding can be shown. */
  editorRef: React.RefObject<BenchPayloadEditorHandle | null>;
}) {
  const input = React.useRef<HTMLInputElement | null>(null);
  const shownFile = files.files[files.shown] ?? null;
  const busy = files.checking !== null || test.validating;
  return (
    <div className="ctk-schema" data-testid="ctk-schema-payload">
      <div className="ppub-field">
        <span className="ppub-field__label">{shownFile ? `Payload · ${shownFile.name}` : 'Payload'}</span>
        <BenchPayloadEditor
          ref={editorRef}
          value={test.payloadText}
          onChange={files.edit}
          markers={test.markers}
          synthetic={test.synthetic}
          language={test.mediaType === 'application/xml' ? 'xml' : 'json'}
          height={EDITOR_HEIGHT}
        />
      </div>

      <div className="ctk-schema__row">
        <Button variant="outline" size="sm" disabled={busy} title={busy ? 'Wait for the check to finish.' : undefined} onClick={() => input.current?.click()} data-testid="ctk-schema-upload">
          <FileUp aria-hidden />
          Upload files
        </Button>
        <input
          ref={input}
          className="sr-only"
          type="file"
          multiple
          tabIndex={-1}
          accept=".json,.xml,application/json,application/xml,text/xml"
          aria-label="Payload files"
          onChange={(event) => {
            void files.add(event.target.files).then(() => {
              if (input.current) input.current.value = '';
            });
          }}
          data-testid="ctk-schema-file"
        />
        <span className="ppub-hint">
          Several files are checked one by one, up to {MAX_SCHEMA_FILES}. Read in this page: nothing is sent until you check.
        </span>
      </div>
      {files.problem ? (
        <p className="ppub-hint ppub-hint--danger" role="alert" data-testid="ctk-schema-upload-problem">
          {files.problem}
        </p>
      ) : null}
      {files.files.length > 0 ? (
        <div className="ctk-schema__row" data-testid="ctk-schema-files">
          <ul className="ctk-schema__files" aria-label="Payload files">
            {files.files.map((file, index) => (
              <li key={`${index}:${file.name}`}>
                <Button
                  size="sm"
                  variant={index === files.shown ? 'soft' : 'ghost'}
                  aria-pressed={index === files.shown}
                  onClick={() => files.show(index)}
                  data-testid="ctk-schema-file-chip"
                >
                  {file.name}
                </Button>
              </li>
            ))}
          </ul>
          <Button size="sm" variant="outline" disabled={busy} title={busy ? 'Wait for the check to finish.' : undefined} onClick={files.clear} data-testid="ctk-schema-files-clear">
            Remove the files
          </Button>
        </div>
      ) : null}

      <BenchGeneratedPanel
        result={test.synthesis}
        generating={test.generating}
        enabled={Boolean(test.selection) && test.mediaType === 'application/json' && files.files.length === 0}
        disabledReason={
          !test.selection
            ? 'Choose a schema first.'
            : files.files.length > 0
              ? 'Remove the files to generate a payload.'
              : 'Payloads are generated for JSON schemas only.'
        }
        onGenerate={() => void test.generate()}
        onLoadInstance={test.loadInstance}
      />
    </div>
  );
}

// --- Result ----------------------------------------------------------------------------------------------

/** Props for {@link SchemaResultCard}. */
export interface SchemaResultCardProps {
  test: SchemaPayloadTest;
  files: SchemaFiles;
  /** This check's ignore rules (a finding's `ignored.rule` indexes them). */
  ignore: readonly IgnoreRule[];
  onIgnore: (finding: Finding) => void;
  onStopIgnoring: (rule: number) => void;
  onRetry: () => void;
}

/** What a file's row says before its check. */
const NOT_CHECKED = { label: 'Not checked', status: 'warn' };

/**
 * The Result card of a schema check.
 *
 * Before the first check, an empty state; while checking, skeleton tiles (and for files, how many
 * are left); a check that could not run is one banner with apiome-rest's sentence and **Try
 * again**; several files are listed with each verdict, and the one picked is shown; a payload reads
 * as the Test bench reads it.
 *
 * @param props - The payload test, the files, and what a finding can do.
 * @returns The card.
 */
export function SchemaResultCard({ test, files, ignore, onIgnore, onStopIgnoring, onRetry }: SchemaResultCardProps) {
  const { validation } = test;
  const checking = test.validating || files.checking !== null;
  const batch = files.files.length > 1;
  const verdicts = files.answers.map((answer) => (answer ? answerVerdict(answer) : null));
  const counted = (verdict: Verdict) => verdicts.filter((item) => item === verdict).length;
  const checked = verdicts.some((item) => item !== null);
  // A refusal has no report to read: it is the check that failed, not the payload.
  const failure =
    !checking && validation && validation.ok === false && !judgedEntry(validation)
      ? ((typeof validation.error === 'string' ? validation.error : validation.error?.message) ?? 'The payload could not be checked.')
      : null;
  return (
    <section className="ppub-card" aria-labelledby="ctk-result-h" aria-live="polite" data-testid="ctk-result">
      <div className="ppub-card__head">
        <div className="ctk-result-title">
          <h2 className="ppub-card__title" id="ctk-result-h">
            Result
          </h2>
        </div>
        {batch && checked && !checking ? (
          <span className="ppub-hint" data-testid="ctk-batch-summary">
            {count(files.files.length, 'file')}: {counted('passed')} passed · {counted('failed')} failed · {counted('unchecked')} unchecked
          </span>
        ) : null}
      </div>

      {!checking && !validation && !(batch && checked) ? (
        <EmptyState
          variant="compact"
          titleAs="h3"
          icon={<ScanSearch aria-hidden />}
          title="Nothing checked yet"
          description="Pick a schema, add a payload, then Check."
          data-testid="ctk-result-empty"
        />
      ) : null}

      {checking ? (
        <div data-testid="ctk-result-checking">
          <p className="ppub-hint" role="status">
            {files.checking !== null && batch ? `Checking ${count(files.files.length, 'file')}: ${files.checking} left…` : 'Checking…'}
          </p>
          <div className="ctk-tiles">
            <Tile label="Errors" value={null} />
            <Tile label="Warnings" value={null} />
            <Tile label="Unchecked" value={null} />
            <Tile label="Ignored" value={null} />
          </div>
        </div>
      ) : null}

      {batch && checked && !checking ? (
        <WindowedRows
          rows={files.files.map((file, index) => ({ file, index }))}
          rowKey={(row) => row.index}
          columns={2}
          label="Checked files"
          data-testid="ctk-batch"
          header={
            <tr>
              <th scope="col">Verdict</th>
              <th scope="col">File</th>
            </tr>
          }
          renderRow={(row) => {
            const verdict = verdicts[row.index];
            const words = verdict ? VERDICT_TEXT[verdict] : NOT_CHECKED;
            return (
              <tr data-row data-testid="ctk-batch-row" aria-current={files.shown === row.index ? 'true' : undefined}>
                <td>
                  <button type="button" className="ctk-rows__open" onClick={() => files.show(row.index)}>
                    <Badge status={words.status} dot>
                      {words.label}
                    </Badge>
                    <span className="sr-only"> — show the findings of {row.file.name}</span>
                  </button>
                </td>
                <td className="ctk-mono">{row.file.name}</td>
              </tr>
            );
          }}
        />
      ) : null}

      {failure ? (
        <ErrorBanner title="The check could not run." description={failure} onRetry={onRetry} retryLabel="Try again" data-testid="ctk-result-error" />
      ) : null}

      {!checking && validation && !failure ? (
        <BenchFindingsList result={validation} onSelectFinding={test.reveal} ignore={ignore} onIgnore={onIgnore} onStopIgnoring={onStopIgnoring} />
      ) : null}
    </section>
  );
}
