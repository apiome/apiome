'use client';

/**
 * A body editor of **Check a payload** (SCT-6.2, #7404): the app's Monaco editor in JSON mode
 * (so JSON is linted as it is typed), with the marks a body finding leaves — `setModelMarkers`
 * under {@link CHECK_MARKER_OWNER}, which draws the squiggle and the gutter glyph — and one line
 * under it saying where the text stops being JSON, for a reader who cannot see a squiggle.
 *
 * A body that is not JSON (text, a form body) is edited as plain text and is not linted.
 */

import dynamic from 'next/dynamic';
import * as React from 'react';
import type { Monaco } from '@monaco-editor/react';
import type { editor } from 'monaco-editor';
import { PanelErrorBoundary } from '@/app/components/errors/PanelErrorBoundary';
import { CODE_EDITOR_FONT_SIZE } from '@/app/components/ui/code/editorTypography';
import type { BodyMarker } from '@lib/contracts-check';
import type { JsonProblem } from '@lib/contracts-check-payload';

const Editor = dynamic(() => import('@monaco-editor/react'), { ssr: false });

/** The owner of this page's markers, so they never clear another feature's. */
export const CHECK_MARKER_OWNER = 'contracts-check';

/** Monaco's `MarkerSeverity` values (the enum is not importable without loading the editor). */
const MARKER_SEVERITY = { error: 8, warning: 4, info: 2 } as const;

/** The editor's height, in pixels (Monaco takes a number, not a class). */
const EDITOR_HEIGHT = 200;

/** Props for {@link BodyEditor}. */
export interface BodyEditorProps {
  /** The visible label's id. */
  labelId: string;
  /** What a screen reader calls the editor, e.g. `Request body`. */
  label: string;
  /** The body as typed (controlled). */
  value: string;
  /** Called on every edit. */
  onChange: (value: string) => void;
  /** `json` lints; `plaintext` for a body whose Content-Type is not JSON. */
  language: 'json' | 'plaintext';
  /** Where the text stops being JSON, or `null`. */
  lint: JsonProblem | null;
  /** The marks of the last check's body findings (empty clears them). */
  markers: readonly BodyMarker[];
  'data-testid'?: string;
}

/**
 * One body editor.
 *
 * @param props - The body, its language, its lint and its marks.
 * @returns The editor with its lint line and the count of marked findings.
 */
export function BodyEditor({ labelId, label, value, onChange, language, lint, markers, 'data-testid': testId }: BodyEditorProps) {
  const editorRef = React.useRef<editor.IStandaloneCodeEditor | null>(null);
  const monacoRef = React.useRef<Monaco | null>(null);

  const apply = React.useCallback((next: readonly BodyMarker[]) => {
    const model = editorRef.current?.getModel();
    if (!monacoRef.current || !model) return;
    monacoRef.current.editor.setModelMarkers(
      model,
      CHECK_MARKER_OWNER,
      next.map((marker) => ({
        severity: MARKER_SEVERITY[marker.severity],
        message: marker.message,
        startLineNumber: marker.startLine,
        startColumn: marker.startColumn,
        endLineNumber: marker.endLine,
        endColumn: marker.endColumn,
      })),
    );
  }, []);

  React.useEffect(() => apply(markers), [markers, apply]);
  // The model can outlive this mount; leave none of this page's marks on it.
  React.useEffect(() => () => apply([]), [apply]);

  return (
    <div className="ctk-editor" data-testid={testId}>
      <div className="ctk-editor__frame" role="group" aria-labelledby={labelId}>
        <PanelErrorBoundary what="the body editor">
          <Editor
            height={EDITOR_HEIGHT}
            language={language}
            value={value}
            onChange={(next) => onChange(next ?? '')}
            onMount={(mounted, monaco) => {
              editorRef.current = mounted;
              monacoRef.current = monaco;
              apply(markers);
            }}
            options={{
              minimap: { enabled: false },
              scrollBeyondLastLine: false,
              fontSize: CODE_EDITOR_FONT_SIZE,
              tabSize: 2,
              wordWrap: 'on',
              glyphMargin: true,
              ariaLabel: label,
            }}
          />
        </PanelErrorBoundary>
      </div>
      {lint ? (
        <p className="ctk-editor__lint" role="status" data-testid={testId ? `${testId}-lint` : undefined}>
          Not JSON yet: {lint.message} (line {lint.line}, column {lint.column}).
        </p>
      ) : markers.length > 0 ? (
        <p className="ctk-editor__marks" data-testid={testId ? `${testId}-marks` : undefined}>
          {markers.length === 1 ? '1 finding is' : `${markers.length} findings are`} marked in this body, on{' '}
          {markers.length === 1 ? 'line' : 'lines'} {[...new Set(markers.map((marker) => marker.startLine))].join(', ')}.
        </p>
      ) : null}
    </div>
  );
}

export default BodyEditor;
