/**
 * A code editor that fails takes neither its page nor the text typed in it along — RCU-16 (#7820).
 * The boundary itself is `tests/error-boundaries.test.tsx`.
 */

import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';

/** Whether the stubbed editor fails when it is drawn. */
const mockEditor = { broken: false };

jest.mock('@monaco-editor/react', () => {
  function Editor({ value, onChange }: { value?: string; onChange?: (next: string) => void }) {
    if (mockEditor.broken) throw new Error('editor broke');
    return <textarea aria-label="code" value={value ?? ''} onChange={(e) => onChange?.(e.target.value)} />;
  }
  return { __esModule: true, default: Editor, DiffEditor: Editor };
});
jest.mock('@/app/utils/spec-analysis-client', () => ({
  extractFileMetadataInWorker: async () => ({ syntaxValid: false, parseError: 'not parsed here' }),
}));

import { BodyEditor } from '@/app/components/ade/contractsCheck/BodyEditor';
import { ClipboardImportPanel } from '@/app/components/ade/dashboard/ClipboardImportPanel';
import { ReadOnlyCodeViewer } from '@/app/components/ade/dashboard/export/ReadOnlyCodeViewer';
import { BenchPayloadEditor } from '@/app/components/ade/dashboard/test-bench/BenchPayloadEditor';
import { JsonDiffViewer } from '@/app/components/ui/code/JsonDiffViewer';
import { JsonViewer } from '@/app/components/ui/code/JsonViewer';

const realFetch = global.fetch;

beforeEach(() => {
  mockEditor.broken = false;
  global.fetch = jest.fn(async () => ({ ok: true, json: async () => ({ id: 'logged-id' }) })) as unknown as typeof fetch;
  // React logs every error a boundary catches.
  jest.spyOn(console, 'error').mockImplementation(() => undefined);
});
afterEach(() => {
  global.fetch = realFetch;
  jest.restoreAllMocks();
});

/** Holds the text the way the pages around these editors do. */
function Holder({ draw }: { draw: (value: string, onChange: (next: string) => void) => React.ReactNode }) {
  const [value, setValue] = React.useState('');
  return draw(value, setValue);
}

const NO_MARKERS: never[] = [];
const ignore = () => undefined;

describe('an editor that holds text', () => {
  it.each<[string, () => React.ReactElement]>([
    [
      'the body editor',
      () => (
        <Holder
          draw={(value, onChange) => (
            <BodyEditor
              labelId="label"
              label="Request body"
              value={value}
              onChange={onChange}
              language="json"
              lint={null}
              markers={NO_MARKERS}
            />
          )}
        />
      ),
    ],
    [
      'the payload editor',
      () => (
        <Holder
          draw={(value, onChange) => (
            <BenchPayloadEditor value={value} onChange={onChange} markers={NO_MARKERS} synthetic={false} />
          )}
        />
      ),
    ],
    ['the specification editor', () => <ClipboardImportPanel onSpecificationReady={ignore} />],
  ])('keeps it when %s fails, and shows it again on retry', async (what, page) => {
    render(page());
    const code = await screen.findByLabelText('code');

    // The edit draws the editor again, and this time it fails.
    mockEditor.broken = true;
    fireEvent.change(code, { target: { value: 'typed text' } });
    expect(await screen.findByTestId('panel-error')).toHaveTextContent(`Couldn't show ${what}`);

    mockEditor.broken = false;
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByLabelText('code')).toHaveValue('typed text');
    expect(screen.queryByTestId('panel-error')).toBeNull();
  });
});

describe('a read-only viewer', () => {
  it.each<[string, React.ReactElement]>([
    ['JsonViewer', <JsonViewer key="v" value="{}" />],
    ['JsonDiffViewer', <JsonDiffViewer key="d" original="{}" modified="[]" />],
    [
      'ReadOnlyCodeViewer',
      <ReadOnlyCodeViewer key="r" value="{}" language="json" ariaLabel="Code" editorTestId="e" fallbackTestId="f" />,
    ],
  ])('%s leaves the rest of the page when it fails', async (_name, viewer) => {
    mockEditor.broken = true;
    render(
      <>
        <p>the rest of the page</p>
        {viewer}
      </>,
    );
    expect(await screen.findByTestId('panel-error')).toBeInTheDocument();
    expect(screen.getByText('the rest of the page')).toBeInTheDocument();
  });
});
