/**
 * The import wizard analyzes and imports what is on screen, once (RCU-54, #7858).
 *
 *   1. the intake rules — `importIntake` and the *starting* footer;
 *   2. the source — only the active tab's document is analyzed, an edited URL is no longer the
 *      tested one, and a late answer never lands under another tab;
 *   3. the plan — an import that follows a new comparison uses that comparison;
 *   4. the start — a failure is shown, a second press starts nothing, and closing undoes it;
 *   5. a closed dialog is not moved to Analysis by a hand-off that finishes late.
 */

import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { jest } from '@jest/globals';

const getImportStatus = jest.fn<(jobId: string) => Promise<Record<string, unknown>>>();
const startImport = jest.fn<(input: unknown) => Promise<{ jobId: string }>>();
const rollbackImport = jest.fn<(jobId: string) => Promise<unknown>>();
jest.mock('@lib/db/import-actions', () => ({
  __esModule: true,
  getImportStatus: (...args: [string]) => getImportStatus(...args),
  startImport: (...args: [unknown]) => startImport(...args),
  rollbackImport: (...args: [string]) => rollbackImport(...args),
  cancelImport: jest.fn(),
  commitImport: jest.fn(),
  retryImport: jest.fn(),
}));

const getLinkedAccountsForUser = jest.fn<(userId: string) => Promise<string>>();
jest.mock('@lib/db/helper-actions', () => ({
  __esModule: true,
  getLinkedAccountsForUser: (...args: [string]) => getLinkedAccountsForUser(...args),
}));

jest.mock('@monaco-editor/react', () => ({
  __esModule: true,
  default: ({ value, onChange }: { value?: string; onChange?: (value: string) => void }) => (
    <textarea aria-label="Clipboard editor" value={value} onChange={(e) => onChange?.(e.target.value)} />
  ),
}));
/** The clipboard panel loads its editor lazily; the stub above can be used directly. */
jest.mock('next/dynamic', () => ({
  __esModule: true,
  default: () => jest.requireMock<{ default: React.ComponentType }>('@monaco-editor/react').default,
}));

jest.mock('@/app/utils/project-quality-score-history', () => ({
  __esModule: true,
  appendProjectQualitySnapshot: jest.fn(),
  buildQualitySnapshotReportExtras: () => ({}),
}));

const fetchSpecificationFromUrl = jest.fn<(options: { url: string }) => Promise<unknown>>();
jest.mock('@/app/utils/url-import', () => ({
  __esModule: true,
  ...jest.requireActual<typeof import('@/app/utils/url-import')>('@/app/utils/url-import'),
  fetchSpecificationFromUrl: (...args: [{ url: string }]) => fetchSpecificationFromUrl(...args),
}));

const analyzeSpecification = jest.fn<(content: string, filename: string) => Promise<unknown>>();
jest.mock('@/app/utils/openapi-analyzer', () => ({
  __esModule: true,
  ...jest.requireActual<typeof import('@/app/utils/openapi-analyzer')>('@/app/utils/openapi-analyzer'),
  analyzeSpecification: (...args: [string, string]) => analyzeSpecification(...args),
}));

/** The real reading, unless a test holds its answer back. */
const extractFileMetadataInWorker = jest.fn<(content: string) => Promise<FileMetadataPreview>>();
jest.mock('@/app/utils/spec-analysis-client', () => ({
  __esModule: true,
  ...jest.requireActual<typeof import('@/app/utils/spec-analysis-client')>('@/app/utils/spec-analysis-client'),
  extractFileMetadataInWorker: (...args: [string]) => extractFileMetadataInWorker(...args),
}));

jest.mock('@/app/components/ade/dashboard/AnalysisPanel', () => ({
  __esModule: true,
  AnalysisPanel: () => <div data-testid="analysis-panel" />,
}));

/** Preview is reduced to naming the project; the options are what the wizard reads. */
jest.mock('@/app/components/ade/dashboard/PreviewPanel', () => ({
  __esModule: true,
  PreviewPanel: ({ onImportOptionsChange }: { onImportOptionsChange: (o: Record<string, unknown>) => void }) => (
    <div data-testid="preview-panel">
      {['taken', 'brand-new'].map((slug) => (
        <button
          key={slug}
          type="button"
          onClick={() => onImportOptionsChange({ projectName: slug, projectSlug: slug, selectedSchemas: ['Pet'] })}
        >
          {`Name it ${slug}`}
        </button>
      ))}
    </div>
  ),
}));

import ImportDialog from '@/app/components/ade/dashboard/ImportDialog';
import { GitImportPanel } from '@/app/components/ade/dashboard/GitImportPanel';
import { PostmanImportPanel } from '@/app/components/ade/dashboard/PostmanImportPanel';
import { SwaggerHubImportPanel } from '@/app/components/ade/dashboard/SwaggerHubImportPanel';
import {
  canRestoreIntake,
  fileIntake,
  IMPORT_START_FAILED,
  importFooterFor,
  importStartErrorMessage,
  isIntakeReady,
  textIntake,
  type ProjectsImportHandoff,
} from '@/app/components/ade/import';
import { extractFileMetadata, type FileMetadataPreview } from '@/app/utils/openapi-analyzer';

/* -------------------------------------------------------------------------
   Fixtures
   ------------------------------------------------------------------------- */

const spec = (title: string) => `openapi: 3.1.0\ninfo:\n  title: ${title}\n  version: 1.0.0\npaths: {}\n`;
const URL_A = 'https://specs.example.com/a.yaml';
const URL_B = 'https://specs.example.com/b.yaml';

const ANALYSIS = {
  isValid: true,
  formatSupported: true,
  format: 'openapi',
  formatDisplayName: 'OpenAPI 3.1',
  qualityScore: { overall: 90, grade: 'A', categories: {}, issues: [] },
  errors: [],
  warnings: [],
  document: { info: { title: 'Pets', version: '1.0.0' } },
};

/** The comparison for a project that already has version 1.0.0. */
const TAKEN = {
  project_id: 'p-1',
  project_slug: 'taken',
  project_name: 'Taken',
  base_revision_id: 'r-1',
  base_version_label: '1.0.0',
  overall: 'safe',
  counts: { added: 0, changed: 0, removed: 0, breaking: 0, total: 0 },
  changes: [],
  truncated: false,
  base_document: {},
  incoming_document: {},
  existing_version_labels: ['1.0.0'],
};

const HANDOFF: ProjectsImportHandoff = {
  text: spec('Pets'),
  filename: 'pets.yaml',
  method: 'file',
  url: null,
  format: 'openapi-3.1',
};

function deferred<T>() {
  let resolve: (value: T) => void = () => {};
  let reject: (error: unknown) => void = () => {};
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const fetchMock = jest.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<unknown>>();
global.fetch = fetchMock as unknown as typeof fetch;

const button = (name: string | RegExp) => screen.getByRole('button', { name });
const press = (name: string | RegExp) => fireEvent.click(button(name));
/** The wizard's own tab strip; the URL panel draws a second one. */
const openTab = (name: RegExp) =>
  fireEvent.click(within(screen.getAllByRole('tablist', { name: 'Import source' })[0]).getByRole('tab', { name }));
const urlField = () => screen.getByPlaceholderText('https://api.example.com/openapi.yaml');
const pickFile = (file: File) =>
  fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, { target: { files: [file] } });

type DialogProps = Partial<React.ComponentProps<typeof ImportDialog>>;
const wizard = (props: DialogProps = {}) => (
  <ImportDialog open onClose={jest.fn()} tenantId="tenant-1" userId="user-1" {...props} />
);

async function testUrl(url: string) {
  fireEvent.change(urlField(), { target: { value: url } });
  press('Test URL');
  await screen.findByRole('button', { name: 'URL tested ✓' });
}

async function reachPreview(props: DialogProps = {}) {
  const view = render(wizard({ initialHandoff: HANDOFF, ...props }));
  await screen.findByTestId('analysis-panel');
  press('Continue');
  await screen.findByTestId('preview-panel');
  return view;
}

const startedWith = () =>
  startImport.mock.calls[0][0] as {
    project: { slug: string };
    version: { versionId: string };
    options: Record<string, unknown>;
  };

beforeEach(() => {
  jest.resetAllMocks();
  analyzeSpecification.mockResolvedValue(ANALYSIS);
  extractFileMetadataInWorker.mockImplementation(async (content) => extractFileMetadata(content));
  getImportStatus.mockResolvedValue({ state: 'running', percent: 10, events: [] });
  startImport.mockResolvedValue({ jobId: 'job-1' });
  rollbackImport.mockResolvedValue({ success: true });
  fetchSpecificationFromUrl.mockImplementation(async ({ url }) => ({
    success: true,
    content: spec(url),
    filename: url.split('/').pop(),
  }));
  fetchMock.mockImplementation(async (input, init) => {
    if (String(input).includes('/api/import/project-delta')) {
      const { project_slug } = JSON.parse(String(init?.body));
      return { ok: true, json: async () => ({ success: true, delta: project_slug === 'taken' ? TAKEN : null }) };
    }
    return { ok: true, json: async () => ({ success: true, sources: [] }) };
  });
});

/* -------------------------------------------------------------------------
   1. The rules
   ------------------------------------------------------------------------- */

describe('the intake rules', () => {
  const metadata = (formatSupported: boolean) => ({ formatSupported }) as FileMetadataPreview;

  it('offers Analyze only for the active source, with a document of a supported format', () => {
    expect(isIntakeReady(null, 'url')).toBe(false);
    expect(isIntakeReady(textIntake('url', 'x', 'a.yaml'), 'url')).toBe(true);
    expect(isIntakeReady(textIntake('url', 'x', 'a.yaml'), 'file')).toBe(false);
    expect(isIntakeReady(textIntake('git', '', 'a.yaml'), 'git')).toBe(false);
    expect(isIntakeReady(textIntake('git', 'x', 'a.yaml', { metadata: metadata(false) }), 'git')).toBe(false);
    expect(isIntakeReady(textIntake('clipboard', 'x', 'a.yaml', { metadata: metadata(false) }), 'clipboard')).toBe(true);
    const file = new File(['x'], 'a.yaml');
    expect(isIntakeReady(fileIntake(file), 'file')).toBe(true);
    expect(isIntakeReady(fileIntake(file, metadata(false)), 'file')).toBe(false);
  });

  it('keeps on Back only what the panel can show again', () => {
    const from = (authenticated: boolean) => ({ urlSource: { url: URL_A, authenticated } });
    expect(canRestoreIntake(fileIntake(new File(['x'], 'a.yaml')))).toBe(true);
    expect(canRestoreIntake(textIntake('clipboard', 'x', ''))).toBe(true);
    expect(canRestoreIntake(textIntake('url', 'x', '', from(false)))).toBe(true);
    expect(canRestoreIntake(textIntake('url', 'x', '', from(true)))).toBe(false);
    expect(canRestoreIntake(textIntake('git', 'x', ''))).toBe(false);
  });

  it('gives a reason when the server did, and advice when it did not', () => {
    expect(importStartErrorMessage(new Error('Project not found'))).toBe(
      'The import could not be started: Project not found',
    );
    for (const error of [
      new Error('An unexpected response was received from the server.'),
      new Error('The specific message is omitted in production builds to avoid leaking sensitive details.'),
      new Error(''),
      'boom',
    ]) {
      expect(importStartErrorMessage(error)).toBe(IMPORT_START_FAILED);
    }
  });

  it.each(['preview', 'changes'] as const)('disables the whole footer while an import starts from %s', (step) => {
    const footer = importFooterFor({
      step,
      source: 'file',
      importComplete: false,
      importSucceeded: false,
      hasSelection: true,
      starting: true,
    });
    expect(footer.primary).toEqual({ label: 'Starting import…', disabled: true });
    expect(footer.back?.disabled).toBe(true);
    expect(footer.cancel.disabled).toBe(true);
  });
});

/* -------------------------------------------------------------------------
   2. The source
   ------------------------------------------------------------------------- */

describe('the document that is analyzed', () => {
  it('is the picked file, not the URL fetched on another tab', async () => {
    render(wizard({ initialSource: 'url' }));
    await testUrl(URL_A);

    openTab(/File Upload/);
    expect(button('Analyze →')).toBeDisabled();
    // jsdom's File has no text().
    pickFile(Object.assign(new File([], 'picked.yaml'), { text: async () => spec('Picked') }));
    await waitFor(() => expect(button('Analyze →')).toBeEnabled());
    press('Analyze →');

    await screen.findByTestId('analysis-panel');
    expect(analyzeSpecification).toHaveBeenCalledTimes(1);
    expect(analyzeSpecification).toHaveBeenCalledWith(spec('Picked'), 'picked.yaml');
  });

  it('is not the tested URL once the field names another one', async () => {
    render(wizard({ initialSource: 'url' }));
    await testUrl(URL_A);
    expect(button('Continue')).toBeEnabled();

    fireEvent.change(urlField(), { target: { value: URL_B } });
    await waitFor(() => expect(button('Continue')).toBeDisabled());

    await testUrl(URL_B);
    press('Continue');
    await screen.findByTestId('analysis-panel');
    expect(analyzeSpecification).toHaveBeenCalledWith(spec(URL_B), 'b.yaml');
  });

  it('is not the tested URL after a new test of it fails', async () => {
    render(wizard({ initialSource: 'url' }));
    await testUrl(URL_A);
    fetchSpecificationFromUrl.mockResolvedValue({ success: false, error: 'Gone' });
    press('URL tested ✓');
    expect(await screen.findByText('Gone')).toBeInTheDocument();
    expect(button('Continue')).toBeDisabled();
  });

  it('is never a fetch that answers after the field or the tab changed', async () => {
    const late = deferred<unknown>();
    fetchSpecificationFromUrl.mockReturnValue(late.promise);
    render(wizard({ initialSource: 'url' }));
    fireEvent.change(urlField(), { target: { value: URL_A } });
    press('Test URL');
    openTab(/File Upload/);
    openTab(/URL Import/);
    await act(async () => late.resolve({ success: true, content: spec('late'), filename: 'late.yaml' }));
    expect(button('Continue')).toBeDisabled();

    const second = deferred<unknown>();
    fetchSpecificationFromUrl.mockReturnValue(second.promise);
    fireEvent.change(urlField(), { target: { value: URL_A } });
    press('Test URL');
    fireEvent.change(urlField(), { target: { value: URL_B } });
    await act(async () => second.resolve({ success: true, content: spec('late'), filename: 'late.yaml' }));
    expect(button('Continue')).toBeDisabled();
    expect(button('Test URL')).toBeEnabled();
  });

  it('is not the pasted text from before an edit', async () => {
    render(wizard({ initialSource: 'clipboard' }));
    const editor = () => screen.getByLabelText('Clipboard editor');
    fireEvent.change(editor(), { target: { value: spec('One') } });
    await waitFor(() => expect(button('Analyze →')).toBeEnabled());
    fireEvent.change(editor(), { target: { value: spec('Two') } });
    expect(button('Analyze →')).toBeDisabled();
    await waitFor(() => expect(button('Analyze →')).toBeEnabled());
    press('Analyze →');
    await screen.findByTestId('analysis-panel');
    expect(analyzeSpecification).toHaveBeenCalledWith(spec('Two'), 'pasted-spec.yaml');
  });

  it('is never one whose preview is read after the field or the text changed', async () => {
    const urlPreview = deferred<FileMetadataPreview>();
    extractFileMetadataInWorker.mockReturnValueOnce(urlPreview.promise);
    render(wizard({ initialSource: 'url' }));
    fireEvent.change(urlField(), { target: { value: URL_A } });
    press('Test URL');
    await waitFor(() => expect(extractFileMetadataInWorker).toHaveBeenCalledTimes(1));
    fireEvent.change(urlField(), { target: { value: URL_B } });
    await act(async () => urlPreview.resolve(extractFileMetadata(spec('late'))));
    expect(button('Continue')).toBeDisabled();

    openTab(/Clipboard/);
    const textPreview = deferred<FileMetadataPreview>();
    extractFileMetadataInWorker.mockReturnValueOnce(textPreview.promise);
    const editor = screen.getByLabelText('Clipboard editor');
    fireEvent.change(editor, { target: { value: spec('One') } });
    await waitFor(() => expect(extractFileMetadataInWorker).toHaveBeenCalledTimes(2));
    fireEvent.change(editor, { target: { value: spec('Two') } });
    // Within the debounce, so nothing newer has been asked yet.
    await act(async () => textPreview.resolve(extractFileMetadata(spec('One'))));
    expect(button('Analyze →')).toBeDisabled();
    await waitFor(() => expect(button('Analyze →')).toBeEnabled());
  });

  it('is still shown, and still in hand, after Back from Analyze', async () => {
    render(wizard({ initialSource: 'url' }));
    await testUrl(URL_A);
    press('Continue');
    await screen.findByTestId('analysis-panel');
    press('← Back');
    expect(urlField()).toHaveValue(URL_A);
    expect(button('Continue')).toBeEnabled();
    expect(button('URL tested ✓')).toBeInTheDocument();
  });

  it('is dropped when the source is switched while it is being analyzed', async () => {
    const analysis = deferred<unknown>();
    analyzeSpecification.mockReturnValue(analysis.promise);
    render(wizard({ initialSource: 'url' }));
    await testUrl(URL_A);
    press('Continue');
    openTab(/File Upload/);
    await act(async () => analysis.resolve(ANALYSIS));
    expect(screen.queryByTestId('analysis-panel')).not.toBeInTheDocument();
    expect(button('Analyze →')).toBeDisabled();
  });
});

describe('the other panels report invalidation', () => {
  it('SwaggerHub: when a field changes', () => {
    const onInvalidated = jest.fn();
    render(<SwaggerHubImportPanel onSpecificationFetched={jest.fn()} onSpecificationInvalidated={onInvalidated} />);
    onInvalidated.mockClear();
    fireEvent.change(screen.getByPlaceholderText('e.g., petstore'), { target: { value: 'other' } });
    expect(onInvalidated).toHaveBeenCalledTimes(1);
  });

  it('Git: when another path is typed, and drops a file that answers after that', async () => {
    getLinkedAccountsForUser.mockResolvedValue(
      JSON.stringify([{ id: 'acc-1', provider: 'github', provider_username: 'octo' }]),
    );
    let content: Promise<unknown> = Promise.resolve({ content: spec('First') });
    fetchMock.mockImplementation(async (input) => {
      const path = String(input);
      const body = path.includes('/content')
        ? content
        : path.includes('/repos')
          ? { repositories: [{ name: 'apis', full_name: 'octo/apis', default_branch: 'main' }] }
          : path.includes('/files')
            ? { files: [{ name: 'first.yaml', path: 'first.yaml', type: 'file' }] }
            : { branches: ['main', 'next'], tags: [] };
      return { ok: true, json: async () => body };
    });
    const onFetched = jest.fn();
    const onInvalidated = jest.fn();
    render(
      <GitImportPanel userId="user-1" onSpecificationFetched={onFetched} onSpecificationInvalidated={onInvalidated} />,
    );
    fireEvent.click(await screen.findByText('octo'));
    fireEvent.click(await screen.findByText('apis'));
    fireEvent.click(await screen.findByText('first.yaml'));
    await waitFor(() => expect(onFetched).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/File Preview: first\.yaml/)).toBeInTheDocument();

    onInvalidated.mockClear();
    fireEvent.change(screen.getByLabelText('Spec path'), { target: { value: 'second.yaml' } });
    expect(onInvalidated).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/File Preview/)).not.toBeInTheDocument();

    const late = deferred<unknown>();
    content = late.promise;
    press('Open file');
    fireEvent.change(screen.getByLabelText('Spec path'), { target: { value: 'third.yaml' } });
    await act(async () => late.resolve({ content: spec('Second') }));
    expect(onFetched).toHaveBeenCalledTimes(1);
  });

  it('Postman: when the collection or the base URL changes', () => {
    const onInvalidated = jest.fn();
    render(<PostmanImportPanel onSpecificationFetched={jest.fn()} onSpecificationInvalidated={onInvalidated} />);
    fireEvent.change(screen.getByPlaceholderText(/Paste Postman Collection/), { target: { value: '{}' } });
    expect(onInvalidated).toHaveBeenCalledTimes(1);
    fireEvent.change(screen.getByPlaceholderText('e.g. https://api.example.com'), { target: { value: URL_A } });
    expect(onInvalidated).toHaveBeenCalledTimes(2);
  });
});

/* -------------------------------------------------------------------------
   3. The plan
   ------------------------------------------------------------------------- */

describe('the import plan', () => {
  it('is not carried from an existing project to a new one named after Back', async () => {
    await reachPreview();
    press('Name it taken');
    press('Import →');
    await screen.findByTestId('import-changes-version-taken');
    fireEvent.click(screen.getByTestId('import-changes-merge-additive'));

    press('← Back');
    await screen.findByTestId('preview-panel');
    press('Name it brand-new');
    press('Import →');

    await waitFor(() => expect(startImport).toHaveBeenCalledTimes(1));
    const input = startedWith();
    expect(input.project.slug).toBe('brand-new');
    expect(input.version.versionId).toBe('1.0.0');
    expect(input.options.onVersionConflict).toBeUndefined();
    expect(input.options.mergeStrategy).toBeUndefined();
  });

  it('drops a comparison when the project is renamed before it answers', async () => {
    const delta = deferred<unknown>();
    await reachPreview();
    press('Name it taken');
    fetchMock.mockReturnValueOnce(delta.promise);
    press('Import →');
    press('Name it brand-new');
    await act(async () => delta.resolve({ ok: true, json: async () => ({ success: true, delta: TAKEN }) }));
    expect(screen.getByTestId('preview-panel')).toBeInTheDocument();
    expect(button('Import →')).toBeEnabled();
    expect(startImport).not.toHaveBeenCalled();
  });
});

/* -------------------------------------------------------------------------
   4. The start
   ------------------------------------------------------------------------- */

describe('starting the import', () => {
  async function reachChanges(props: DialogProps = {}) {
    const view = await reachPreview(props);
    press('Name it taken');
    press('Import →');
    await screen.findByTestId('import-changes');
    return view;
  }

  it('says why it failed, and can be tried again', async () => {
    startImport.mockRejectedValueOnce(new Error('You cannot import into this workspace'));
    await reachChanges();
    press('Continue to import');
    expect(
      await screen.findByText('The import could not be started: You cannot import into this workspace'),
    ).toBeInTheDocument();
    expect(button('Continue to import')).toBeEnabled();

    press('Continue to import');
    await waitFor(() => expect(startImport).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByText(/could not be started/)).not.toBeInTheDocument());
  });

  it('starts one job however often the button is pressed', async () => {
    const job = deferred<{ jobId: string }>();
    startImport.mockReturnValue(job.promise);
    await reachChanges();
    const primary = button('Continue to import');
    act(() => {
      primary.click();
      primary.click();
    });
    expect(button('Starting import…')).toBeDisabled();
    expect(button('← Back')).toBeDisabled();
    expect(button('Cancel')).toBeDisabled();
    fireEvent.click(button('Starting import…'));
    await act(async () => job.resolve({ jobId: 'job-1' }));
    expect(startImport).toHaveBeenCalledTimes(1);
  });

  it('undoes a job whose wizard was closed before it answered', async () => {
    const job = deferred<{ jobId: string }>();
    startImport.mockReturnValue(job.promise);
    const onClose = jest.fn();
    await reachChanges({ onClose });
    press('Continue to import');
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    await act(async () => job.resolve({ jobId: 'job-late' }));
    await waitFor(() => expect(rollbackImport).toHaveBeenCalledWith('job-late'));
    expect(screen.queryByText('Starting import…')).not.toBeInTheDocument();
  });
});

/* -------------------------------------------------------------------------
   5. A closed dialog
   ------------------------------------------------------------------------- */

describe('a hand-off that is still being analyzed when the dialog closes', () => {
  it.each([
    ['a source from Import to API Library', { initialHandoff: HANDOFF }],
    ['an AI-generated spec', { initialLLMSpec: '{}' }],
  ] as const)('does not move the wizard: %s', async (_name, handoff) => {
    const analysis = deferred<unknown>();
    analyzeSpecification.mockReturnValue(analysis.promise);
    const onClose = jest.fn();
    const { rerender } = render(wizard({ ...handoff, onClose }));
    await waitFor(() => expect(analyzeSpecification).toHaveBeenCalledTimes(1));

    press('Cancel');
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    rerender(wizard({ open: false, onClose }));
    await act(async () => analysis.resolve(ANALYSIS));

    rerender(wizard({ onClose }));
    expect(screen.queryByTestId('analysis-panel')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /File Upload/ })).toBeInTheDocument();
  });
});
